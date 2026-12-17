"""Static and mocked admission checks for the disposable system-manager package."""

import json
from pathlib import Path
import runpy
import socket
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.libretro_runtime.managed_cgroup import CgroupSampleChanged
from services.libretro_runtime.workload_credentials import ReleasePeer


PACKAGE = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-deployment'
FREEZE = {'run': 'a' * 32, 'manifest_sha256': 'b' * 64}
INVOCATION = 'c' * 32


@pytest.fixture
def runner():
    module = runpy.run_path(str(PACKAGE / 'managed_run.py'))
    return SimpleNamespace(**module), module['run'].__globals__


@pytest.mark.parametrize('wrong_field', ['run', 'manifest_sha256', 'invocation', 'kind', 'sequence'])
def test_heartbeat_binding_rejects_substitution(runner, wrong_field):
    api, _ = runner
    packet = api.frozen_packet('HEARTBEAT', FREEZE, INVOCATION, sequence=1)
    packet[wrong_field] = True
    with pytest.raises(ValueError, match='frozen run'):
        api.match_packet(packet, 'HEARTBEAT', FREEZE, INVOCATION, sequence=1)


@pytest.mark.parametrize('payload, flags', [
    (b'{"sequence":1,"sequence":2}', 0),
    (b'{"sequence":1}', socket.MSG_TRUNC),
    (b'{"sequence":1}', socket.MSG_CTRUNC),
    (b'[]', 0),
])
def test_channel_rejects_ambiguous_records(runner, monkeypatch, payload, flags):
    api, state = runner
    monkeypatch.setitem(state, 'readable', Mock())
    peer = Mock()
    peer.recvmsg.return_value = payload, (), flags, None
    with pytest.raises(ValueError):
        api.receive(peer, 1)


@pytest.mark.parametrize('pid, uid, gid', [(11, 0, 0), (10, 60321, 0), (10, 0, 60321)])
def test_exact_root_peer_required(runner, monkeypatch, pid, uid, gid):
    api, state = runner
    monkeypatch.setitem(state, 'observe_release_peer', lambda _: ReleasePeer(pid, uid, gid))
    with pytest.raises(ValueError, match='pinned role'):
        api.check_peer(object(), 10, 0, 0)


def test_stop_rejects_wrong_invocation_and_scope(runner, monkeypatch):
    api, state = runner
    with pytest.raises(ValueError, match='allowlist'):
        api.manager('stop', 'retroarch.service', 1)
    manager = Mock(return_value={'InvocationID': 'f'*32, 'ControlGroup': api.GROUP})
    monkeypatch.setitem(state, 'manager', manager)
    with pytest.raises(ValueError, match='different manager invocation'):
        api.checked_stop(INVOCATION, 1)
    assert [call.args[0] for call in manager.call_args_list] == ['show']


def test_stop_is_scoped_to_exact_unit(runner, monkeypatch):
    api, state = runner
    manager = Mock(return_value={'InvocationID': INVOCATION, 'ControlGroup': api.GROUP})
    monkeypatch.setitem(state, 'manager', manager)
    api.checked_stop(INVOCATION, 1)
    assert [call.args[:2] for call in manager.call_args_list] == [
        ('show', api.WORKLOAD), ('stop', api.WORKLOAD),
    ]


@pytest.mark.parametrize('overrides', [
    {'_PID': '1000'},
    {'UNIT': 'other.service'},
    {'INVOCATION_ID': 'd' * 32},
    {'__MONOTONIC_TIMESTAMP': '1'},
    None,
])
def test_watchdog_loss_needs_a_same_invocation_manager_stop(runner, monkeypatch, overrides):
    api, state = runner
    record = {'_PID': '1', 'UNIT': api.WORKLOAD, 'INVOCATION_ID': INVOCATION,
              'MESSAGE_ID': 'de5b426a63be47a7b6ac3eaac82e2f6f', '__MONOTONIC_TIMESTAMP': '12'}
    if overrides:
        record.update(overrides)
    command = Mock(return_value=SimpleNamespace(stdout=json.dumps(record).encode(), stderr=b''))
    monkeypatch.setitem(state, 'subprocess', SimpleNamespace(run=command, DEVNULL=-1))
    monkeypatch.setitem(state, 'remaining', lambda deadline, maximum: 1)
    if overrides:
        with pytest.raises(ValueError, match='manager stopping'):
            api.manager_stop_record(INVOCATION, 10000, 1)
    else:
        assert api.manager_stop_record(INVOCATION, 10000, 1) == record


def test_retry_only_bracketed_membership_motion(runner, monkeypatch):
    api, state = runner
    monkeypatch.setitem(state, 'remaining', lambda deadline, maximum: 0)
    group = Mock()
    group.observe.side_effect = [CgroupSampleChanged(), 'fresh']
    assert api.cgroup_sample(group, 1) == 'fresh'
    group.observe.side_effect = FileNotFoundError()
    with pytest.raises(FileNotFoundError):
        api.cgroup_sample(group, 1)


def test_fixture_claim_needs_independent_counter_movement(runner):
    api, _ = runner
    before = SimpleNamespace(pids_events=(('max', 0),), tasks=1)
    after = SimpleNamespace(pids_events=(('max', 1),), tasks=32)
    raw = b'READY T\nTASKS 31 11\nDONE T\n'
    with pytest.raises(ValueError, match='max'):
        api.verify_telemetry('tasks', raw, [before, before])
    api.verify_telemetry('tasks', raw, [before, after])


def test_arming_record_honors_mode_under_private_umask(runner, tmp_path):
    api, _ = runner
    target = tmp_path / 'freeze'
    api.write_new(target, FREEZE, 0o444)
    assert target.stat().st_mode & 0o777 == 0o444
    with pytest.raises(FileExistsError):
        api.write_new(target, {})


def test_runtime_commands_are_fixed_in_managed_units(runner):
    api, _ = runner
    workload = (PACKAGE / api.WORKLOAD).read_text()
    workload_lines = workload.splitlines()
    watchdog = (PACKAGE / api.WATCHDOG).read_text()
    workload_slice = (PACKAGE / api.SLICE).read_text()
    assert f'BindsTo={api.WATCHDOG}\n' in workload
    for line in (f'RootDirectory={api.ROOT}', 'PrivatePIDs=yes',
                 'PrivateNetwork=yes', f'Slice={api.SLICE}', 'TasksMax=infinity',
                 'LogLevelMax=debug', 'KillMode=control-group',
                 'NoNewPrivileges=yes', 'User=rvd1q-workload', 'Group=rvd1q-workload',
                 'SupplementaryGroups='):
        assert line in workload_lines
    assert {'StopWhenUnneeded=no', 'TasksMax=32', 'MemoryMax=536870912',
            'MemorySwapMax=0', 'CPUQuota=100%', 'CPUQuotaPeriodSec=100ms'} <= set(workload_slice.splitlines())
    assert 'Slice=system.slice' in watchdog.splitlines()
    assert [line for line in workload_lines if line.startswith('ExecStart')] == [
        'ExecStart=/launch-gate',
    ]
    capability_directives = ('CapabilityBoundingSet=', 'AmbientCapabilities=')
    assert [line for line in workload_lines if line.startswith(capability_directives)] == [
        'CapabilityBoundingSet=CAP_SETGID CAP_SETPCAP',
        'AmbientCapabilities=CAP_SETGID CAP_SETPCAP',
    ]
    for unit in (workload, watchdog):
        assert f'ConditionPathExists={api.CONTROL}' in unit.splitlines()
        assert '[Install]' not in unit
        assert 'Restart=no' in unit.splitlines()
