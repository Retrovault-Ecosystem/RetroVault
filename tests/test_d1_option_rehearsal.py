"""In-memory checks for the synthetic full-map worker and its inert boundary."""

from collections import deque
from dataclasses import asdict
import builtins
from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.libretro_runtime import worker as sdk_worker
from services.libretro_runtime.protocol import Decoder, encode


SOURCE = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-worker/managed_worker.py'
RUN = 'options-rehearsal'
MANIFEST = 'a' * 64


def message(kind, sequence, payload):
    return {'version': 1, 'run_id': RUN, 'type': kind, 'sequence': sequence, 'payload': payload}


def test_inert_session_emits_full_ready_over_the_worker_protocol(monkeypatch):
    api = runpy.run_path(str(SOURCE))
    request = api['request_for'](RUN, MANIFEST)
    configured = dict(asdict(request), absent_options=[])
    pending = deque([message('CONFIGURE', 1, {'request': configured})])
    sent = []

    def receive():
        return pending.popleft() if pending else None

    def send(record):
        raw = encode(record)
        assert len(raw) <= api['CAP'] and Decoder().feed(raw) == [record]
        sent.append(record)
        if record['type'] == 'READY':
            pending.append(message('START', 2, {}))
        elif record['type'] == 'STARTED':
            pending.append(message('STOP', 3, {}))

    original_import = builtins.__import__

    def refuse_native_imports(name, *args, **kwargs):
        assert name.split('.')[0] not in {'ctypes', '_ctypes', 'PyQt6'}
        assert name.split('.')[-1] not in {'core', 'CoreSession'}
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', refuse_native_imports)
    monkeypatch.setattr(sdk_worker, 'time', SimpleNamespace(monotonic=lambda: 0, sleep=Mock()))
    code = api['run_fceumm_option_fixture'](SimpleNamespace(receive=receive, send=send), request)

    assert code == 0
    assert [row['type'] for row in sent] == ['READY', 'STARTED', 'TERMINAL']
    assert sent[0]['payload'] == {'options': dict(api['FCEUMM_READY_OPTIONS']), 'fps': 60.0,
                                  'sample_rate': 48000, 'width': 1, 'height': 1}
    assert len(sent[0]['payload']['options']) == 43
    assert sent[1]['payload'] == {'frames': 1}
    assert sent[2]['payload'] == {'primary': 'STOPPED', 'cleanup': [], 'frames': 1}


def test_rehearsal_session_refuses_a_different_configure_request(monkeypatch):
    api = runpy.run_path(str(SOURCE))
    request = api['request_for'](RUN, MANIFEST)
    configured = dict(asdict(request), absent_options=[], core_sha256=api['FCEUMM_CORE_SHA256'])
    channel = SimpleNamespace(receive=Mock(side_effect=[
        message('CONFIGURE', 1, {'request': configured}), None,
    ]), send=Mock())
    monkeypatch.setattr(sdk_worker, 'time', SimpleNamespace(monotonic=lambda: 0, sleep=Mock()))

    assert api['run_fceumm_option_fixture'](channel, request) == 1
    replies = [call.args[0] for call in channel.send.call_args_list]
    assert [row['type'] for row in replies] == ['FAILURE', 'TERMINAL']
    assert 'observed fixture' in replies[0]['payload']['error']
    assert replies[1]['payload'] == {'primary': 'FAILED', 'cleanup': [], 'frames': 0}


@pytest.mark.parametrize('modified', ['core', 'content'])
def test_managed_rehearsal_checks_inert_bytes_before_socket(monkeypatch, tmp_path, modified):
    api = runpy.run_path(str(SOURCE))
    entry = api['worker']
    state = entry.__globals__
    fixtures = {}
    for role, (_, data) in api['FIXTURES'].items():
        path = tmp_path / role
        path.write_bytes(data + b'!' if role == modified else data)
        fixtures[role] = str(path), data
    monkeypatch.setitem(state, 'FIXTURES', fixtures)
    monkeypatch.setitem(state, 'os', SimpleNamespace(
        getpid=lambda: 1, getuid=lambda: 60321, geteuid=lambda: 60321,
        getgid=lambda: 60321, getegid=lambda: 60321, getgroups=lambda: [],
    ))
    monkeypatch.setitem(state, 'sys', SimpleNamespace(
        flags=SimpleNamespace(isolated=True, no_site=True),
        dont_write_bytecode=True, addaudithook=Mock(),
    ))
    open_socket = Mock()
    monkeypatch.setitem(state, 'socket', SimpleNamespace(socket=open_socket))

    with pytest.raises(ValueError, match='non-fixture bytes'):
        entry(rehearse_fceumm_options=True)

    open_socket.assert_not_called()
    audit = state['sys'].addaudithook.call_args.args[0]
    with pytest.raises(RuntimeError, match='Native library loading is disabled'):
        audit('ctypes.dlopen', ('fceumm_libretro.so',))


def test_rehearsal_requires_explicit_headless_selection():
    api = runpy.run_path(str(SOURCE))
    with pytest.raises(ValueError, match='fixed headless worker'):
        api['worker'](use_qt=True, rehearse_fceumm_options=True)
    with pytest.raises(ValueError, match='fixed headless worker'):
        api['worker'](rehearse_fceumm_options=1)
