"""Private connection, read-only source, and single-download checks. No network or cores."""
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services import file_guard
from services.emulators import core_manager, core_source, on_demand
from services.emulators.models import GENESIS, MASTER_SYSTEM
from services.emulators.session import EmulatorSession
from services.emulators.trial_runtime import TrialRuntime
from services.libretro_runtime import desktop_catalog
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from tools import managed_core_source as source, serve_managed_core as handler


def digest(data):
    return sha256(data).hexdigest()


@pytest.fixture
def pair(tmp_path, monkeypatch):
    for var in ('HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(var, str(tmp_path/var))
    raw = b'private test bytes'
    pin = PinnedCoreArtifact('genesis_plus_gx_libretro.so', len(raw), digest(raw))
    monkeypatch.setattr(desktop_catalog, 'entry', lambda key: SimpleNamespace(artifact=pin))
    payload = source._inventory({pin.sha256: pin})
    access = core_source.Connection(17329, digest(b'server'), digest(b'client'), digest(payload))
    folder = core_source.access_home()
    folder.mkdir(mode=0o700, parents=True)
    for name, data in {'server.pem': b'server', 'client.pem': b'client',
                       'client-key.pem': b'never included in an offer',
                       'inventory.json': payload, 'connection.json': source._encode(asdict(access))}.items():
        (folder/name).write_bytes(data)
        (folder/name).chmod(0o600)
    return folder, pin, access, raw


def owner():
    adapter = Mock()
    adapter.process_running.return_value = False
    return EmulatorSession(adapter, managed_libretro=TrialRuntime())


def test_no_credentials_read_until_play_and_no_implicit_override(pair):
    folder, pin, conn, raw = pair
    offer = on_demand.managed(GENESIS)
    assert offer.connection == conn
    assert offer.url == f'https://127.0.0.1:17329/cores/{pin.sha256}/{pin.filename}'
    assert 'never included' not in repr(offer)
    assert conn.credentials() == (b'server', b'client', b'never included in an offer')
    (folder/'client-key.pem').unlink()
    assert on_demand.managed(GENESIS) == offer
    with pytest.raises(ValueError):
        conn.credentials()
    for value, expected in (('https://example.org/verified', 'https://example.org/verified/'),
                            ('', ''), (None, conn.base + '/')):
        on_demand.set_source(file_guard.Snapshot(on_demand.source_file()), value)
        selected = on_demand.managed(GENESIS)
        assert (selected.connection == conn) is (value is None)
        assert selected.url == (expected + pin.sha256 + '/' + pin.filename if expected else '')
    cache = core_manager.build_path(GENESIS)
    cache.parent.mkdir(parents=True, mode=0o700)
    cache.write_bytes(raw)
    cache.chmod(0o600)
    selected = on_demand.managed(GENESIS)
    assert selected.local == cache and not selected.connection and not selected.url


@pytest.mark.parametrize('damage', ['folder', 'client-key.pem', 'client.pem', 'server.pem', 'linked',
                                    'inventory.json', 'connection.json', 'duplicate', 'port', 'remote'])
def test_untrusted_pairing_fails_closed(pair, damage):
    folder, pin, conn, raw = pair
    if damage == 'folder':
        folder.chmod(0o750)
    elif damage == 'linked':
        (folder/'server.pem').unlink()
        (folder/'server.pem').symlink_to('client.pem')
    elif damage == 'client-key.pem':
        (folder/damage).chmod(0o640)
    elif damage == 'duplicate':
        path = folder/'connection.json'
        path.write_bytes(b'{"port":22333,' + path.read_bytes()[1:])
    elif damage in ('remote', 'port'):
        update = dict(host='example.org') if damage == 'remote' else dict(port=65536)
        (folder/'connection.json').write_text(json.dumps({**asdict(conn), **update}))
    else:
        (folder/damage).write_bytes(b'substitution')
    with pytest.raises((ValueError, PermissionError)):
        core_source.paired(pin).credentials()


def test_pairing_changed_during_download_never_publishes(pair):
    folder, pin, conn, raw = pair
    first = owner()
    offer = on_demand.managed(GENESIS)

    def transfer(url, limit, stream):
        stream.write(raw)
        (folder/'connection.json').write_text(json.dumps(dict(asdict(conn), port=7732)))

    with pytest.raises(ValueError, match='changed'):
        on_demand.install(offer, first, transfer, check=lambda: None)
    assert first.managed_core_installed(GENESIS) is False


def test_two_windows_share_one_transfer_across_systems_and_reopen(pair):
    folder, pin, conn, raw = pair
    a, b = owner(), owner()
    one = on_demand.managed(GENESIS)
    two = on_demand.managed(MASTER_SYSTEM)
    assert one.connection == two.connection and one.url == two.url
    calls = []

    def transfer(url, limit, stream):
        calls.append(url)
        with pytest.raises(ValueError, match='already downloading'):
            on_demand.install(two, b, pytest.fail, check=lambda: None)
        stream.write(raw)

    installed = on_demand.install(one, a, transfer, check=lambda: None)
    assert installed.read_bytes() == raw and calls == [one.url]
    with pytest.raises(ValueError, match='installation changed'):
        on_demand.install(two, b, pytest.fail, check=lambda: None)
    folder.rename(folder.with_name('access-removed'))
    assert owner().managed_core_installed(MASTER_SYSTEM) is True


def test_interrupted_transfer_does_not_keep_the_lock(pair):
    _, _, _, raw = pair
    client = owner()
    offer = on_demand.managed(GENESIS)
    with pytest.raises(TimeoutError):
        on_demand.install(offer, client, Mock(side_effect=TimeoutError), check=lambda: None)
    assert not client.managed_core_installed(GENESIS)
    path = on_demand.install(offer, client, lambda url, limit, stream: stream.write(raw), check=lambda: None)
    assert path.read_bytes() == raw


def test_server_only_returns_the_exact_private_object(tmp_path):
    raw = b'listed'
    pin = digest(raw)
    name = 'example_libretro.so'
    objects = {pin: [name, len(raw)]}
    blob = tmp_path/pin/name
    blob.parent.mkdir(mode=0o700)
    blob.write_bytes(raw)
    blob.chmod(0o600)
    with file_guard.directory(tmp_path) as root:
        assert handler.object_bytes(root.fd, objects, (pin, name)) == raw
        assert handler.object_bytes(root.fd, objects, (pin, 'other')) is None
        assert handler.object_bytes(root.fd, objects, ('0'*64, name)) is None
        blob.write_bytes(b'hidden')
        with pytest.raises(ValueError):
            handler.object_bytes(root.fd, objects, (pin, name))
        external = tmp_path/'private'
        blob.rename(external)
        blob.symlink_to(external)
        with pytest.raises((ValueError, PermissionError)):
            handler.object_bytes(root.fd, objects, (pin, name))


@pytest.mark.parametrize('substitution', [b'GET /../key', b'POST /bad', b'GET https://example.org',
                                          b'GET /cores/invalid', b'GET //server', b'HEAD /'])
def test_rejects_unexpected_target(substitution):
    request = substitution + b' HTTP/1.1\r\nHost: 127.0.0.1:9898\r\n\r\n'
    assert handler.request(BytesIO(request), 9898) is None


@pytest.mark.parametrize('header', [b'Range: bytes=0-', b'Host: 127.0.0.1:9898', b'Content-Length: 1',
                                   b'Bad line', b'Connection: close\n', b'Extra: '+b'X'*2048,
                                   b'Extra: '+b'X'*1100+(b'\r\nExtra: '+b'X'*1100)*8])
def test_only_a_single_whole_object_request(header):
    target = b'GET /cores/' + b'1'*64 + b'/abc_libretro.so HTTP/1.1\r\nHost: 127.0.0.1:9898\r\n'
    assert handler.request(BytesIO(target+b'\r\n'), 9898) == ('1'*64, 'abc_libretro.so')
    assert handler.request(BytesIO(target+b'\r\n'), 9899) is None
    assert handler.request(BytesIO(target+header+b'\r\n\r\n'), 9898) is None
