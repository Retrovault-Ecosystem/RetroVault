"""Terminal evidence and shutdown checks with mocked guest interfaces."""

from contextlib import nullcontext
from dataclasses import dataclass
import json
from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.libretro_runtime.managed_cgroup import CgroupEvidenceError
from services.libretro_runtime.workload_credentials import ReleasePeer


PACKAGE = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-deployment'
BOOT = 'a' * 32
BOOT_UUID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
INVOCATION = 'b' * 32
SLICE_INVOCATION = 'c' * 32
WATCH_INVOCATION = 'd' * 32
PAYLOAD = 'e' * 64
FREEZE = {'run': 'f' * 32, 'manifest_sha256': PAYLOAD}


@pytest.fixture
def runner():
    module = runpy.run_path(str(PACKAGE / 'managed_run.py'))
    return SimpleNamespace(**module), module['run'].__globals__


def journal_row(api, **overrides):
    return {'UNIT': api.WORKLOAD, 'INVOCATION_ID': INVOCATION, '_BOOT_ID': BOOT,
            'MESSAGE_ID': api.MANAGER_EXIT, 'COMMAND': 'ExecStart', '_PID': '1',
            'EXIT_CODE': 'exited', 'EXIT_STATUS': '0', '__MONOTONIC_TIMESTAMP': '150',
            **overrides}


@pytest.fixture
def journal(runner, monkeypatch):
    api, state = runner
    command = Mock()
    monkeypatch.setitem(state, 'subprocess', SimpleNamespace(run=command, DEVNULL=-1))
    monkeypatch.setitem(state, 'monotonic', lambda: 0)
    monkeypatch.setitem(state, 'time', SimpleNamespace(monotonic_ns=lambda: 200_000, sleep=Mock()))
    return api, state, command


def reply(*rows, stderr=b''):
    return SimpleNamespace(stdout='\n'.join(map(json.dumps, rows)).encode('ascii'), stderr=stderr)


def test_pid1_exit_matches_exact_boot_invocation_and_main_command(journal):
    api, _, command = journal
    expected = journal_row(api)
    command.return_value = reply(expected)

    assert api.manager_exit_record(api.WORKLOAD, INVOCATION, BOOT, 100_000, 1) == expected

    args = command.call_args.args[0]
    assert {'--boot=' + BOOT, '_PID=1', 'COMMAND=ExecStart', 'UNIT=' + api.WORKLOAD,
            'INVOCATION_ID=' + INVOCATION, 'MESSAGE_ID=' + api.MANAGER_EXIT} <= set(args)


@pytest.mark.parametrize('wrong', [
    {'_PID': '1000'}, {'UNIT': 'foreign.service'}, {'INVOCATION_ID': ''},
    {'INVOCATION_ID': '1' * 32}, {'_BOOT_ID': '2' * 32}, {'COMMAND': 'ExecStop'},
    {'MESSAGE_ID': '0' * 32}, {'__MONOTONIC_TIMESTAMP': '99'},
    {'__MONOTONIC_TIMESTAMP': '201'}, {'EXIT_STATUS': ['0', '1']},
    {'EXIT_STATUS': '256'}, {'EXIT_CODE': 'unknown'},
])
def test_unbound_or_invalid_pid1_record_rejected(journal, wrong):
    api, _, command = journal
    command.return_value = reply(journal_row(api, **wrong))

    with pytest.raises(ValueError, match='main-process exit'):
        api.manager_exit_record(api.WORKLOAD, INVOCATION, BOOT, 100_000, 1)


def test_duplicate_pid1_exit_records_rejected(journal):
    api, _, command = journal
    record = journal_row(api)
    command.return_value = reply(record, record)
    with pytest.raises(ValueError, match='Ambiguous'):
        api.manager_exit_record(api.WORKLOAD, INVOCATION, BOOT, 100_000, 1)


def test_journal_delivery_has_bounded_settling(journal, monkeypatch):
    api, state, command = journal
    expected = journal_row(api)
    command.side_effect = [reply(), reply(expected)]
    assert api.manager_exit_record(api.WORKLOAD, INVOCATION, BOOT, 100_000, 1) == expected
    assert command.call_count == 2
    state['time'].sleep.assert_called_once_with(.02)

    command.side_effect = None
    command.return_value = reply()
    command.reset_mock()
    monkeypatch.setitem(state, 'monotonic', Mock(side_effect=[0, 0, 1, 1]))
    with pytest.raises(ValueError, match='No independently bound'):
        api.manager_exit_record(api.WORKLOAD, INVOCATION, BOOT, 100_000, 1)
    command.assert_called_once()


def test_completed_watchdog_waits_for_controller_end(runner, monkeypatch):
    api, state = runner
    heart, stop = object(), object()
    monkeypatch.setitem(state, 'select', SimpleNamespace(
        select=Mock(side_effect=[([heart], [], []), ([stop], [], []),
                                 ([heart], [], []), ([heart], [], [])])
    ))
    monkeypatch.setitem(state, 'time', SimpleNamespace(monotonic_ns=Mock(side_effect=[1, 2, 3, 4])))
    monkeypatch.setitem(state, 'monotonic', lambda: 0)
    receive = Mock(side_effect=[
        api.frozen_packet('HEARTBEAT', FREEZE, INVOCATION, sequence=0),
        api.frozen_packet('COMPLETE', FREEZE, INVOCATION),
        api.frozen_packet('HEARTBEAT', FREEZE, INVOCATION, sequence=1),
        api.frozen_packet('CONTROLLER_END', FREEZE, INVOCATION),
    ])
    send = Mock()
    monkeypatch.setitem(state, 'receive', receive)
    monkeypatch.setitem(state, 'send', send)
    policy = api.Watchdog(api.WORKLOAD, 0, 60, 15)
    api.watchdog_session(heart, stop, FREEZE, INVOCATION, policy)
    send.assert_called_once_with(stop, api.frozen_packet('COMPLETE_ACK', FREEZE, INVOCATION))
    assert [call.args[0] for call in receive.call_args_list] == [heart, stop, heart, heart]
    assert policy.last_sequence == 1
    assert not policy.stopping


def test_completion_does_not_override_watchdog_expiry(runner, monkeypatch):
    api, state = runner
    heart, stop = object(), object()
    monkeypatch.setitem(state, 'select', SimpleNamespace(select=Mock(return_value=([stop], [], []))))
    monkeypatch.setitem(state, 'time', SimpleNamespace(monotonic_ns=lambda: 60))
    monkeypatch.setitem(state, 'monotonic', lambda: 0)
    monkeypatch.setitem(state, 'receive', Mock(side_effect=EOFError))
    send = Mock()
    monkeypatch.setitem(state, 'send', send)
    policy = api.Watchdog(api.WORKLOAD, 0, 60, 15)

    with pytest.raises(EOFError):
        api.watchdog_session(heart, stop, FREEZE, INVOCATION, policy)
    send.assert_called_once_with(stop, api.frozen_packet(
        'STOP', FREEZE, INVOCATION, cause='heartbeat-expiry', last_sequence=-1
    ))
    assert policy.stopping


def test_expired_watchdog_requires_frozen_terminal_settlement(runner, monkeypatch):
    api, state = runner
    heart, stop = object(), object()
    monkeypatch.setitem(state, 'select', SimpleNamespace(select=Mock(
        side_effect=[([stop], [], []), ([stop], [], [])]
    )))
    monkeypatch.setitem(state, 'time', SimpleNamespace(monotonic_ns=lambda: 60))
    monkeypatch.setitem(state, 'monotonic', lambda: 0)
    monkeypatch.setitem(state, 'receive', Mock(side_effect=[
        api.frozen_packet('STOP_REQUESTED', FREEZE, INVOCATION),
        api.frozen_packet('STOP_SETTLED', FREEZE, INVOCATION),
    ]))
    send = Mock()
    monkeypatch.setitem(state, 'send', send)
    policy = api.Watchdog(api.WORKLOAD, 0, 60, 15)

    api.watchdog_session(heart, stop, FREEZE, INVOCATION, policy)

    assert [call.args[1] for call in send.call_args_list] == [
        api.frozen_packet('STOP', FREEZE, INVOCATION,
                          cause='heartbeat-expiry', last_sequence=-1),
        api.frozen_packet('STOP_SETTLED_ACK', FREEZE, INVOCATION),
    ]


def test_expired_watchdog_rejects_disconnect_before_terminal_settlement(runner, monkeypatch):
    api, state = runner
    heart, stop = object(), object()
    monkeypatch.setitem(state, 'select', SimpleNamespace(select=Mock(
        side_effect=[([stop], [], []), ([stop], [], [])]
    )))
    monkeypatch.setitem(state, 'time', SimpleNamespace(monotonic_ns=lambda: 60))
    monkeypatch.setitem(state, 'monotonic', lambda: 0)
    monkeypatch.setitem(state, 'receive', Mock(side_effect=[
        api.frozen_packet('STOP_REQUESTED', FREEZE, INVOCATION), EOFError('peer closed')
    ]))
    send = Mock()
    monkeypatch.setitem(state, 'send', send)
    policy = api.Watchdog(api.WORKLOAD, 0, 60, 15)

    with pytest.raises(EOFError, match='peer closed'):
        api.watchdog_session(heart, stop, FREEZE, INVOCATION, policy)
    assert send.call_count == 1


@pytest.mark.parametrize('heartbeat_kind, expected_cause', [
    ('disconnect', 'controller-loss'),
    ('wrong-invocation', 'invalid-heartbeat'),
])
def test_watchdog_attributes_controller_loss_and_invalid_heartbeat(
        runner, monkeypatch, heartbeat_kind, expected_cause):
    api, state = runner
    heart, stop = object(), object()
    if heartbeat_kind == 'wrong-invocation':
        heartbeat_input = api.frozen_packet(
            'HEARTBEAT', FREEZE, '0' * 32, sequence=0
        )
    else:
        heartbeat_input = EOFError('controller disconnected')
    monkeypatch.setitem(state, 'select', SimpleNamespace(select=Mock(
        side_effect=[([heart], [], []), ([stop], [], [])]
    )))
    monkeypatch.setitem(state, 'time', SimpleNamespace(monotonic_ns=lambda: 60))
    monkeypatch.setitem(state, 'monotonic', lambda: 0)
    monkeypatch.setitem(state, 'receive', Mock(side_effect=[
        heartbeat_input,
        api.frozen_packet('STOP_REQUESTED', FREEZE, INVOCATION),
        api.frozen_packet('STOP_SETTLED', FREEZE, INVOCATION),
    ]))
    send = Mock()
    monkeypatch.setitem(state, 'send', send)
    policy = api.Watchdog(api.WORKLOAD, 0, 60, 15)

    api.watchdog_session(heart, stop, FREEZE, INVOCATION, policy)

    assert send.call_args_list[0].args == (
        stop,
        api.frozen_packet('STOP', FREEZE, INVOCATION,
                          cause=expected_cause, last_sequence=-1),
    )
    assert send.call_args_list[-1].args == (
        stop, api.frozen_packet('STOP_SETTLED_ACK', FREEZE, INVOCATION)
    )


def test_replayed_heartbeat_does_not_refresh_expiry(runner, monkeypatch):
    api, state = runner
    heart, stop = object(), object()
    monkeypatch.setitem(state, 'select', SimpleNamespace(select=Mock(
        side_effect=[([heart], [], []), ([heart], [], []), ([stop], [], [])]
    )))
    times = iter((1, 16))
    monkeypatch.setitem(state, 'time', SimpleNamespace(monotonic_ns=lambda: next(times)))
    monkeypatch.setitem(state, 'monotonic', lambda: 0)
    heartbeat = api.frozen_packet('HEARTBEAT', FREEZE, INVOCATION, sequence=0)
    monkeypatch.setitem(state, 'receive', Mock(side_effect=[
        heartbeat, heartbeat,
        api.frozen_packet('STOP_REQUESTED', FREEZE, INVOCATION),
        api.frozen_packet('STOP_SETTLED', FREEZE, INVOCATION),
    ]))
    send = Mock()
    monkeypatch.setitem(state, 'send', send)
    policy = api.Watchdog(api.WORKLOAD, 0, 60, 15)

    api.watchdog_session(heart, stop, FREEZE, INVOCATION, policy)

    assert policy.last_sequence == 0
    assert send.call_args_list[0].args == (
        stop,
        api.frozen_packet('STOP', FREEZE, INVOCATION,
                          cause='heartbeat-expiry', last_sequence=0),
    )
    assert send.call_args_list[-1].args == (
        stop, api.frozen_packet('STOP_SETTLED_ACK', FREEZE, INVOCATION)
    )


def test_observer_requires_invocation_bound_watchdog_ack(runner, monkeypatch):
    api, state = runner
    watch, parent = object(), object()
    monkeypatch.setitem(state, 'receive', Mock(return_value=api.frozen_packet(
        'COMPLETE_ACK', FREEZE, '0' * 32
    )))
    send = Mock()
    monkeypatch.setitem(state, 'send', send)

    with pytest.raises(ValueError, match='frozen run'):
        api.complete_watchdog(watch, parent, FREEZE, INVOCATION, 1)
    send.assert_called_once_with(watch, api.frozen_packet('COMPLETE', FREEZE, INVOCATION))


def test_observer_requires_invocation_bound_stop_settlement_ack(runner, monkeypatch):
    api, state = runner
    watch = object()
    monkeypatch.setitem(state, 'receive', Mock(return_value=api.frozen_packet(
        'STOP_SETTLED_ACK', FREEZE, '0' * 32
    )))
    send = Mock()
    monkeypatch.setitem(state, 'send', send)

    with pytest.raises(ValueError, match='frozen run'):
        api.settle_stopped_watchdog(watch, FREEZE, INVOCATION, 1)
    send.assert_called_once_with(watch, api.frozen_packet('STOP_SETTLED', FREEZE, INVOCATION))


def test_retired_manager_invocation_does_not_authorize_stop(runner, monkeypatch):
    api, state = runner
    manager = Mock(return_value={'InvocationID': '', 'ControlGroup': ''})
    monkeypatch.setitem(state, 'manager', manager)
    with pytest.raises(ValueError, match='invocation is unavailable'):
        api.checked_stop(INVOCATION, 1)
    assert [call.args[0] for call in manager.call_args_list] == ['show']


@dataclass
class Sample:
    processes: tuple[int, ...]
    members: tuple
    empty: bool = False
    kernel_mount: bool = True
    limits_match: bool = True
    cpu_period: int = 100_000


@pytest.mark.parametrize('condition, disposition', [
    ('retained slice survives service pruning', 'OBSERVED'),
    ('slice missing before empty sample', 'INCOMPLETE'),
    ('terminal journal missing', 'INCOMPLETE'),
    ('wrong main process exit', 'FAIL'),
    ('foreign pre-release membership', 'INCOMPLETE'),
    ('terminal retention error', 'INCOMPLETE'),
    ('watchdog acknowledgment missing', 'INCOMPLETE'),
    ('heartbeat expiry settled', 'OBSERVED'),
    ('watchdog exit failed after settlement', 'FAIL'),
    ('watchdog stop evidence missing', 'INCOMPLETE'),
    ('heartbeat stop evidence retention failure', 'INCOMPLETE'),
])
def test_admission_orders_terminal_evidence_before_watchdog_completion(runner, monkeypatch, tmp_path,
                                                             condition, disposition):
    api, state = runner
    parent, child, watch = Mock(), Mock(), Mock()
    calls, saved = [], {}
    freeze = {'run': 'ab' * 16, 'observer_pid': 101, 'controller_pid': 102,
              'manifest_sha256': PAYLOAD, 'startup': 15.0}

    def write_new(path, value, *_):
        calls.append(('record', path.name))
        if (condition == 'terminal retention error' and path.name == 'run.terminal.json'
                or condition == 'heartbeat stop evidence retention failure'
                and path.name == 'run.stop-evidence.json'):
            raise OSError('Synthetic retention failure')
        saved[path.name] = value

    def send(peer, packet):
        calls.append(('send', peer, packet['kind']))

    def check_peer(*_):
        return ReleasePeer(102, 0, 0)

    def manager(verb, unit, _deadline, *, properties=()):
        if verb == 'start':
            assert unit == api.WORKLOAD
            return
        if unit == api.SLICE:
            return {'InvocationID': SLICE_INVOCATION, 'ControlGroup': api.SLICE_GROUP,
                    'ActiveState': 'active'}
        if unit == api.WORKLOAD:
            return {'MainPID': '103', 'InvocationID': INVOCATION, 'ControlGroup': api.GROUP}
        assert unit == api.WATCHDOG
        return {'MainPID': '104', 'InvocationID': WATCH_INVOCATION,
                'ControlGroup': api.SERVICE_GROUPS[api.WATCHDOG]}

    def manager_exit_record(unit, invocation, boot_id, *_):
        assert boot_id == BOOT
        calls.append(('journal', unit, invocation))
        if unit == api.WORKLOAD and condition == 'terminal journal missing':
            raise ValueError('No independently bound main-process exit')
        status = ('1' if unit == api.WORKLOAD and condition == 'wrong main process exit'
                  or unit == api.WATCHDOG and condition == 'watchdog exit failed after settlement'
                  else '0')
        return {'EXIT_CODE': 'exited', 'EXIT_STATUS': status}

    def manager_stop_record(invocation, _after_ns, _deadline):
        calls.append(('stop-journal', invocation))
        if condition == 'watchdog stop evidence missing':
            raise ValueError('No independently bound system-manager stopping observation')
        return {'UNIT': api.WORKLOAD, 'INVOCATION_ID': invocation, '_PID': '1',
                'MESSAGE_ID': 'de5b426a63be47a7b6ac3eaac82e2f6f',
                '__MONOTONIC_TIMESTAMP': '150'}

    telemetry_reads = 0
    def file_bytes(path, _):
        if path.name == 'cgroup':
            return f'0::{api.GROUP}\n'.encode('ascii')
        nonlocal telemetry_reads
        telemetry_reads += 1
        if condition in ('heartbeat expiry settled', 'watchdog exit failed after settlement') and telemetry_reads <= 1:
            return b'CHILD_READY\n'
        if condition in ('heartbeat expiry settled', 'watchdog exit failed after settlement',
                         'watchdog stop evidence missing', 'heartbeat stop evidence retention failure'):
            return b'READY W\nCHILD_REAPED\nDONE W\n'
        return b'READY N\nCHILD_REAPED\nDONE N\n'

    group = Mock(binding={'control_group': api.SLICE_GROUP, 'device': 16, 'inode': 17, 'mount_id': 18})
    group.pin_service_leaf.return_value = {'control_group': api.GROUP, 'device': 16, 'inode': 19, 'mount_id': 18}
    first_leaf = 'foreign.service' if condition == 'foreign pre-release membership' else api.WORKLOAD
    samples = [Sample((103,), (('.', ()), (first_leaf, (103,)))),
               Sample((103, 105), (('.', ()), (api.WORKLOAD, (103, 105)))),
               Sample((), (('.', ()),), empty=True)]
    if condition == 'slice missing before empty sample':
        samples[-1] = CgroupEvidenceError('Pinned slice unavailable')
    scenario = ('heartbeat-expiry' if condition in (
        'heartbeat expiry settled', 'watchdog exit failed after settlement',
        'watchdog stop evidence missing', 'heartbeat stop evidence retention failure') else 'admission')
    response = [{'kind': 'LISTENING'}, {'kind': 'GATED', 'gate_pid': 103, 'watchdog_pid': 104},
                api.frozen_packet('RELEASED', freeze, INVOCATION),
                api.frozen_packet('ARMED', freeze, INVOCATION)]
    if condition in ('heartbeat expiry settled', 'watchdog exit failed after settlement'):
        response.extend([
            api.frozen_packet('STOP', freeze, INVOCATION,
                              cause='heartbeat-expiry', last_sequence=1),
            api.frozen_packet('STOP_SETTLED_ACK', freeze, INVOCATION),
        ])
    elif condition == 'watchdog stop evidence missing':
        response.append(api.frozen_packet('STOP', freeze, INVOCATION,
                                          cause='heartbeat-expiry', last_sequence=1))
    elif condition == 'heartbeat stop evidence retention failure':
        response.append(api.frozen_packet('STOP', freeze, INVOCATION,
                                          cause='heartbeat-expiry', last_sequence=1))
    else:
        response.append(OSError('Synthetic lost ACK') if condition == 'watchdog acknowledgment missing'
                        else api.frozen_packet('COMPLETE_ACK', freeze, INVOCATION))
    select_mock = Mock(return_value=([], [], []))
    if scenario == 'heartbeat-expiry':
        def select_side_effect(readers, writers, errors, timeout=None):
            return ([watch], [], []) if readers == [watch] else ([], [], [])
        select_mock.side_effect = select_side_effect
    patches = {
        'os': SimpleNamespace(getuid=lambda: 0, geteuid=lambda: 0, getegid=lambda: 0,
                              getpid=lambda: 101, urandom=lambda _: bytes.fromhex('ab' * 16),
                              fork=lambda: 102,
                              statvfs=lambda _: SimpleNamespace(f_bavail=32, f_frsize=4096, f_favail=16),
                              close=Mock()),
        'socket': SimpleNamespace(socketpair=Mock(return_value=(parent, child)),
                                  AF_UNIX=0, SOCK_SEQPACKET=1, SOCK_CLOEXEC=2),
        'select': SimpleNamespace(select=select_mock),
        'monotonic': lambda: 0.0,
        'slice_activation': Mock(return_value={'boot_id': BOOT_UUID, 'invocation': SLICE_INVOCATION,
                                               'control_group': api.SLICE_GROUP, 'device': 16, 'inode': 17}),
        'listener': Mock(return_value=nullcontext(Mock())),
        'connect': Mock(return_value=nullcontext(Mock())),
        'accept_channel': Mock(return_value=watch),
        'check_peer': check_peer,
        'receive': Mock(side_effect=response),
        'send': send,
        'write_new': write_new,
        'manager': manager,
        'manager_exit_record': manager_exit_record,
        'manager_stop_record': manager_stop_record,
        'open_pidfd': lambda pid: pid + 100,
        'open_managed_workload_slice': Mock(return_value=nullcontext(group)),
        'cgroup_sample': Mock(side_effect=samples),
        'file_bytes': file_bytes,
        'verify_host_capacity': Mock(return_value={}),
        'gate_observation': Mock(return_value={'credentials': 'fixture'}),
        'readable': Mock(),
        'reap_controller': Mock(return_value=0),
        'checked_stop': Mock(),
    }
    for name, replacement in patches.items():
        monkeypatch.setitem(state, name, replacement)

    status = api.run(scenario, tmp_path / 'run.json', PAYLOAD)
    report = saved['run.json']
    assert report['execution_disposition'] == disposition, report
    assert status == (0 if disposition == 'OBSERVED' else 1)
    primary = {
        'slice missing before empty sample': 'Pinned slice unavailable',
        'terminal journal missing': 'No independently bound',
        'wrong main process exit': 'normal workload main-process exit',
        'foreign pre-release membership': 'pre-release membership disagree',
        'terminal retention error': 'Synthetic retention failure',
        'watchdog acknowledgment missing': 'Synthetic lost ACK',
        'watchdog exit failed after settlement': 'Watchdog exited unsuccessfully after terminal settlement',
        'watchdog stop evidence missing': 'No independently bound system-manager stopping observation',
        'heartbeat stop evidence retention failure': 'Synthetic retention failure',
    }
    if condition in primary:
        assert primary[condition] in report['primary'], report
    if condition in ('heartbeat expiry settled', 'watchdog exit failed after settlement'):
        assert saved['run.json']['watchdog_stop_settlement_acknowledged']
        assert saved['run.json']['manager_stopping']['INVOCATION_ID'] == INVOCATION
        assert saved['run.stop-evidence.json']['sample']['empty']
        assert 'run.terminal.json' not in saved
        assert (calls.index(('stop-journal', INVOCATION))
                < calls.index(('send', watch, 'STOP_REQUESTED'))
                < calls.index(('record', 'run.stop-evidence.json'))
                < calls.index(('send', watch, 'STOP_SETTLED'))
                < calls.index(('journal', api.WATCHDOG, WATCH_INVOCATION)))
        assert ('send', watch, 'COMPLETE') not in calls
        assert ('send', parent, 'COMPLETE') not in calls
        if condition == 'heartbeat expiry settled':
            assert saved['run.json']['watchdog_stop_settled_observed']
        else:
            assert saved['run.json']['watchdog_terminal']['EXIT_STATUS'] == '1'
            assert not saved['run.json'].get('watchdog_stop_settled_observed')
    elif disposition == 'OBSERVED':
        assert saved['run.json']['watchdog_completion_observed']
        assert saved['run.terminal.json']['sample']['empty']
        assert (calls.index(('journal', api.WORKLOAD, INVOCATION))
                < calls.index(('record', 'run.terminal.json'))
                < calls.index(('send', watch, 'COMPLETE'))
                < calls.index(('send', parent, 'COMPLETE'))
                < calls.index(('journal', api.WATCHDOG, WATCH_INVOCATION)))
    elif condition == 'watchdog acknowledgment missing':
        assert ('send', watch, 'COMPLETE') in calls
        assert ('send', parent, 'COMPLETE') not in calls
    elif condition == 'heartbeat stop evidence retention failure':
        assert ('record', 'run.stop-evidence.json') in calls
        assert ('send', watch, 'STOP_SETTLED') not in calls
    else:
        assert ('send', watch, 'COMPLETE') not in calls
    if condition == 'foreign pre-release membership':
        assert ('send', parent, 'RELEASE') not in calls
