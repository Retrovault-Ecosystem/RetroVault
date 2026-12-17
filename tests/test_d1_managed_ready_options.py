"""Exercise the managed observer with synthetic worker protocol packets."""

from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import socket
import struct
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from services.libretro_runtime.models import OVERRIDES
from services.libretro_runtime.protocol import Decoder, encode


OBSERVER = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-worker/managed_worker.py'
RUN = 'd1-options'
MANIFEST = 'a' * 64
OPTIONS_SHA256 = '4fc963e20a98b208615dde5e9cba35fe7f2d0976371eac2ea18178bbb55e6afc'


def packet(kind, sequence, payload, *, run=RUN):
    return {'version': 1, 'run_id': run, 'sequence': sequence, 'type': kind, 'payload': payload}


def ready(options, *, run=RUN, sequence=1):
    return packet('READY', sequence, {'options': options, 'fps': 60.099826520671044,
                                      'sample_rate': 48000, 'width': 256, 'height': 224}, run=run)


def raw_json(body):
    return struct.pack('!I', len(body)) + body


@pytest.fixture
def observer(monkeypatch, tmp_path):
    api = runpy.run_path(str(OBSERVER))
    exchange = api['controller_exchange']
    state = exchange.__globals__
    runtime = tmp_path / 'runtime'
    worker = runtime / 'sdk/services/libretro_runtime/worker.py'
    worker.parent.mkdir(parents=True)
    worker.write_bytes(b'synthetic observer test worker')
    proc = tmp_path / 'proc'
    proc.mkdir()
    loader = {'dev': 1, 'ino': 90}
    python = {'dev': os.makedev(8, 1), 'ino': 91}
    (proc / 'maps').write_bytes(b'1000-2000 r-xp 00000000 08:01 91 /d1/bin/python3.14\n')
    stage = {'fixtures': {
        role: {'path': path, 'sha256': sha256(data).hexdigest()}
        for role, (path, data) in api['FIXTURES'].items()
    }}
    monkeypatch.setitem(state, 'ROOT', runtime)
    monkeypatch.setitem(state, 'Path', lambda _: proc)
    monkeypatch.setitem(state, 'identify', lambda path: python if path.name == 'python3.14' else loader)
    monkeypatch.setitem(state, 'pinned_paths', lambda _: stage)
    monkeypatch.setitem(state, 'peer', lambda _: (100, 60321, 60321))
    monkeypatch.setitem(state, 'select', SimpleNamespace(select=lambda sources, *_: ([sources[0]], [], [])))
    channel = MagicMock()
    channel.__enter__.return_value = channel
    channel.send.side_effect = len
    server = Mock()
    server.accept.return_value = channel, None

    def run(response, *, rehearse=False, flags=0):
        channel.recvmsg.side_effect = [
            (response, (), flags, None),
            (encode(packet('STARTED', 2, {'frames': 1})), (), 0, None),
            (encode(packet('TERMINAL', 3, {'primary': 'STOPPED', 'cleanup': [], 'frames': 1})), (), 0, None),
        ]
        return exchange(server, object(), 100, object(), RUN, MANIFEST, 'invocation', stage,
                        rehearse_fceumm_options=rehearse)

    def sent_types():
        return [Decoder().feed(call.args[0])[0]['type'] for call in channel.send.call_args_list]

    return SimpleNamespace(api=api, stage=stage, run=run, sent_types=sent_types)


def test_full_map_rehearsal_requires_the_reviewed_expectation(observer):
    options = dict(observer.api['FCEUMM_READY_OPTIONS'])
    assert len(options) == 43
    assert options.items() >= dict(OVERRIDES).items()
    assert sha256(json.dumps(options, sort_keys=True, separators=(',', ':')).encode()).hexdigest() == OPTIONS_SHA256
    reversed_order = dict(reversed(tuple(options.items())))

    result = observer.run(encode(ready(reversed_order)), rehearse=True)

    assert observer.sent_types() == ['CONFIGURE', 'START', 'STOP']
    assert result['option_rehearsal'] == {
        'reference_core_sha256': observer.api['FCEUMM_CORE_SHA256'],
        'reference_content_sha256': observer.api['FCEUMM_DIAGNOSTIC_SHA256'],
        'options_sha256': OPTIONS_SHA256,
    }
    configured = result['transcript'][0]['message']['payload']['request']
    assert configured['core_sha256'] == observer.stage['fixtures']['core']['sha256']
    assert configured['build_manifest_sha256'] == MANIFEST
    assert configured['core_sha256'] != result['option_rehearsal']['reference_core_sha256']


@pytest.mark.parametrize('fault', ['changed default', 'missing default', 'extra option', 'missing override'])
def test_mismatched_complete_map_blocks_start(observer, fault):
    options = dict(observer.api['FCEUMM_READY_OPTIONS'])
    if fault == 'changed default':
        options['fceumm_region'] = 'NTSC'
    elif fault == 'missing default':
        del options['fceumm_sndvolume']
    elif fault == 'extra option':
        options['fceumm_dipswitch_foreign'] = 'enabled'
    else:
        del options['fceumm_sndrate_hint']

    with pytest.raises(ValueError, match='Managed worker options differ'):
        observer.run(encode(ready(options)), rehearse=True)

    assert observer.sent_types() == ['CONFIGURE']


@pytest.mark.parametrize('fault', ['wrong type', 'duplicate key', 'oversize', 'wrong run', 'wrong sequence'])
def test_invalid_ready_packet_blocks_start(observer, fault):
    options = dict(observer.api['FCEUMM_READY_OPTIONS'])
    flags = 0
    if fault == 'wrong type':
        options['fceumm_sndvolume'] = 7
        response = raw_json(json.dumps(ready(options)).encode())
    elif fault == 'duplicate key':
        body = json.dumps(ready(options)).encode().replace(
            b'"fceumm_region": "Auto"', b'"fceumm_region": "Auto", "fceumm_region": "Auto"')
        response = raw_json(body)
    elif fault == 'oversize':
        response = b'x' * observer.api['CAP']
        flags = socket.MSG_TRUNC
    elif fault == 'wrong run':
        response = encode(ready(options, run='other-run'))
    else:
        response = encode(ready(options, sequence=2))

    with pytest.raises(ValueError):
        observer.run(response, rehearse=True, flags=flags)

    assert observer.sent_types() == ['CONFIGURE']


def test_legacy_harmless_exchange_still_requires_exactly_five_options(observer):
    result = observer.run(encode(ready(dict(OVERRIDES))))

    assert observer.sent_types() == ['CONFIGURE', 'START', 'STOP']
    assert 'option_rehearsal' not in result


def test_full_map_without_rehearsal_selection_blocks_start(observer):
    options = dict(observer.api['FCEUMM_READY_OPTIONS'])

    with pytest.raises(ValueError, match='Managed worker options differ'):
        observer.run(encode(ready(options)))

    assert observer.sent_types() == ['CONFIGURE']


def test_rehearsal_never_admits_real_core_bytes(observer):
    observer.stage['fixtures']['core']['sha256'] = observer.api['FCEUMM_CORE_SHA256']
    options = dict(observer.api['FCEUMM_READY_OPTIONS'])

    with pytest.raises(ValueError, match='Plan core identity differs'):
        observer.run(encode(ready(options)), rehearse=True)

    assert observer.sent_types() == []


def test_full_map_fits_the_managed_packet_cap(observer):
    options = dict(observer.api['FCEUMM_READY_OPTIONS'])
    message = ready(options, run='r' * 64, sequence=100000)
    raw = encode(message)

    assert len(raw) == 1480 < observer.api['CAP']
    assert Decoder().feed(raw) == [message]
