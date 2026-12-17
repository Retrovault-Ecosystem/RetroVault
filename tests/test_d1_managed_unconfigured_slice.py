"""Exercise reserved-unit absence with a mock manager and disposable paths."""

from hashlib import sha256
from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


DEPLOY = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-deployment/deploy.py'
SLICE_STATE = {
    'LoadState': 'loaded', 'ActiveState': 'inactive', 'SubState': 'dead',
    'FragmentPath': '', 'SourcePath': '', 'DropInPaths': '', 'UnitFileState': '',
    'Transient': 'no', 'ControlGroup': '', 'InvocationID': '', 'SliceOf': '',
    'RequiredBy': '', 'RequisiteOf': '', 'BoundBy': '', 'ConsistsOf': '', 'PropagatesStopTo': '',
}


@pytest.fixture
def deployment(monkeypatch, tmp_path):
    api = runpy.run_path(str(DEPLOY))
    state = api['unit_state'].__globals__
    for name in ('CGROUP_MOUNT', 'MANAGER_DIR'):
        monkeypatch.setitem(state, name, tmp_path / name)
    monkeypatch.setitem(state, 'SLICE_CONFIG_DIRS', (tmp_path / 'etc', tmp_path / 'usr'))
    manager = Mock()
    monkeypatch.setitem(state, 'command', manager)
    return api, state, manager


def reply(fields):
    return SimpleNamespace(stdout=''.join(f'{key}={value}\n' for key, value in fields.items()).encode(),
                           stderr=b'')


@pytest.mark.parametrize('load_state', ['loaded', 'not-found'])
def test_complete_unconfigured_slice_passes_reservation_and_partial_cleanup(deployment, tmp_path, load_state):
    api, _, manager = deployment
    observed = dict(SLICE_STATE, LoadState=load_state)
    manager.return_value = reply(observed)

    assert api['unit_absent'](api['SLICE'])
    assert {arg.removeprefix('--property=') for arg in manager.call_args.args[0]
            if arg.startswith('--property=')} == set(SLICE_STATE)
    assert api['owned_slice']({'evidence': str(tmp_path)}, empty=True) is None


@pytest.mark.parametrize('field, value', [
    ('LoadState', 'masked'), ('ActiveState', 'active'), ('SubState', 'failed'),
    ('Transient', 'yes'), ('FragmentPath', '/etc/systemd/system/configured.slice'),
    ('SourcePath', '/run/generator/input'), ('DropInPaths', '/run/config.conf'),
    ('UnitFileState', 'static'), ('InvocationID', 'a' * 32), ('ControlGroup', '/active.slice'),
    ('SliceOf', 'foreign.service'), ('RequiredBy', 'foreign.service'),
    ('RequisiteOf', 'foreign.service'), ('BoundBy', 'foreign.service'),
    ('ConsistsOf', 'foreign.service'), ('PropagatesStopTo', 'foreign.service'),
])
def test_altered_manager_state_rejects_absence(deployment, field, value):
    api, _, manager = deployment
    manager.return_value = reply(dict(SLICE_STATE, **{field: value}))
    assert not api['unit_absent'](api['SLICE'])


@pytest.mark.parametrize('response_change', ['missing', 'duplicate', 'stderr'])
def test_ambiguous_manager_evidence_fails_closed(deployment, response_change):
    api, _, manager = deployment
    response = reply(SLICE_STATE)
    if response_change == 'missing':
        response.stdout = response.stdout.replace(b'SourcePath=\n', b'')
    elif response_change == 'duplicate':
        response.stdout = response.stdout.replace(b'SourcePath=\n', b'FragmentPath=\n')
    else:
        response.stderr = b'warning\n'
    manager.return_value = response
    with pytest.raises(RuntimeError, match='system-manager identity'):
        api['unit_absent'](api['SLICE'])


@pytest.mark.parametrize('location', ['runtime', 'etc', 'vendor', 'cgroup'])
def test_dangling_reserved_path_rejects_otherwise_unconfigured_slice(deployment, tmp_path, location):
    api, state, manager = deployment
    unit = api['SLICE']
    paths = {'runtime': state['MANAGER_DIR'] / unit, 'etc': tmp_path / 'etc' / unit,
             'vendor': tmp_path / 'usr' / unit, 'cgroup': api['cgroup_path'](unit)}
    occupied = paths[location]
    occupied.parent.mkdir(parents=True)
    occupied.symlink_to(tmp_path / 'missing')
    manager.return_value = reply(SLICE_STATE)
    assert not api['unit_absent'](unit)


def test_loaded_service_does_not_receive_the_slice_exception(deployment):
    api, _, manager = deployment
    manager.return_value = reply({
        'LoadState': 'loaded', 'ActiveState': 'inactive', 'SubState': 'dead',
        'FragmentPath': '', 'DropInPaths': '', 'ControlGroup': '', 'InvocationID': '',
        'MainPID': '0', 'ControlPID': '0',
    })
    assert not api['unit_absent'](api['WORKLOAD'])


def test_matching_installed_unit_bytes_do_not_make_a_synthetic_slice_owned(deployment, tmp_path):
    api, state, manager = deployment
    destination = state['MANAGER_DIR'] / api['SLICE']
    destination.parent.mkdir()
    unit_bytes = (DEPLOY.parent / api['SLICE']).read_bytes()
    destination.write_bytes(unit_bytes)
    owner = {'evidence': str(tmp_path),
             'hashes': {str(api['PACKAGE'] / api['SLICE']): sha256(unit_bytes).hexdigest()}}
    manager.return_value = reply(SLICE_STATE)

    with pytest.raises(RuntimeError, match='Unexpected effective system unit'):
        api['owned_slice'](owner, empty=True)


def test_post_reload_teardown_accepts_the_same_synthetic_slice(deployment, monkeypatch, tmp_path):
    api, state, manager = deployment
    base = tmp_path / 'base'
    base.mkdir()
    owner_file = base / 'owner.json'
    owner_file.write_text('{}')
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    retain = Mock()
    for name, value in {
        'BASE': base, 'OWNER': owner_file, 'READY': base / 'ready.json', 'ROOT_ID': base / 'root.json',
        'IMAGE': base / 'save.ext4', 'INPUTS': {}, 'RUNTIME_DIRECTORIES': (),
        'verify_root': Mock(return_value=False), 'stop_units': Mock(), 'owned_loop': Mock(return_value=None),
        'storage_mount': Mock(return_value=None), 'remove_identities': Mock(), 'create_json': retain,
    }.items():
        monkeypatch.setitem(state, name, value)
    services = {key: SLICE_STATE[key] for key in ('ActiveState', 'SubState', 'FragmentPath',
                                                 'DropInPaths', 'ControlGroup', 'InvocationID')}
    services.update(LoadState='not-found', MainPID='0', ControlPID='0')
    manager.side_effect = [None, None, reply(services), reply(services), reply(SLICE_STATE)]

    api['teardown']({'evidence': str(evidence), 'hashes': {}})

    assert not base.exists()
    retain.assert_called_once()
    path, value = retain.call_args.args
    assert path.parent == evidence and path.match('teardown-*.json')
    assert value == {'owned_resources_removed': True}
    assert [call.args[0][-1] for call in manager.call_args_list] == [
        'daemon-reload', 'daemon-reload', *api['UNITS'],
    ]
