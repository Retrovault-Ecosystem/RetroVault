"""Exercise the installer slice contract with a mock manager and disposable files."""

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
from unittest.mock import Mock

import pytest


PACKAGE = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-deployment'
BOOT = '00000001-0002-0003-0004-000000000005'
INVOCATION = 'a' * 32
DIGEST = 'b' * 64


@pytest.fixture
def slice_deployment(monkeypatch, tmp_path):
    api = runpy.run_path(str(PACKAGE / 'deploy.py'))
    globals_ = api['start_slice'].__globals__
    units = tmp_path / 'manager'
    evidence = tmp_path / 'evidence'
    mount = tmp_path / 'mount'
    (mount / 'system.slice').mkdir(parents=True)
    units.mkdir()
    evidence.mkdir()
    boot_id = tmp_path / 'boot_id'
    boot_id.write_text(BOOT + '\n')
    for name, path in [('CGROUP_MOUNT', mount), ('MANAGER_DIR', units), ('BOOT_ID', boot_id)]:
        monkeypatch.setitem(globals_, name, path)
    owner = {'payload_sha256': DIGEST, 'evidence': str(evidence), 'hashes': {}}
    states = {}
    for unit in api['UNITS']:
        source = (PACKAGE / unit).read_bytes()
        (units / unit).write_bytes(source)
        owner['hashes'][str(api['PACKAGE'] / unit)] = sha256(source).hexdigest()
        states[unit] = {'LoadState': 'loaded', 'ActiveState': 'inactive', 'SubState': 'dead',
                        'FragmentPath': str(units / unit), 'DropInPaths': '', 'ControlGroup': '',
                        'InvocationID': '', 'MainPID': '0', 'ControlPID': '0'}
    states[api['SLICE']].update(
        {field: api['WORKLOAD'] if field in ('SliceOf', 'RequiredBy') else ''
         for field in api['SLICE_DEPENDENCIES']}
    )

    @contextmanager
    def fixture_directory(path, *, protected=False):
        assert path.is_relative_to(tmp_path)
        with api['directory'](path) as fd:
            if protected:
                assert os.fstat(fd).st_uid == os.getuid()
            yield fd

    def fixture_group_file(fd, name):
        assert name in ('cgroup.procs', 'cgroup.events', 'pids.current')
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd), 'rb') as stream:
            return stream.read()

    def set_active(unit):
        states[unit].update(ActiveState='active', SubState='active', InvocationID=INVOCATION,
                            ControlGroup='/' + str(api['cgroup_path'](unit).relative_to(mount)))
        group = api['cgroup_path'](unit)
        group.mkdir()
        (group / 'cgroup.procs').write_bytes(b'')
        (group / 'cgroup.events').write_bytes(b'populated 0\nfrozen 0\n')
        (group / 'pids.current').write_bytes(b'0\n')

    def set_inactive(unit):
        group = api['cgroup_path'](unit)
        for path in group.iterdir():
            path.unlink()
        group.rmdir()
        states[unit].update(ActiveState='inactive', SubState='dead', InvocationID='', ControlGroup='')

    def command(argv):
        systemctl, scope, noninteractive, verb, unit = argv
        assert (systemctl, scope, noninteractive) == (api['SYSTEMCTL'], '--system', '--no-ask-password')
        assert unit in api['UNITS'] and verb in ('start', 'stop')
        {'start': set_active, 'stop': set_inactive}[verb](unit)

    manager = Mock(side_effect=command)
    monkeypatch.setitem(globals_, 'directory', fixture_directory)
    monkeypatch.setitem(globals_, 'read_cgroup_file', fixture_group_file)
    monkeypatch.setitem(globals_, 'unit_state', lambda unit: states[unit].copy())
    monkeypatch.setitem(globals_, 'command', manager)
    return api, owner, states, manager, evidence


def test_installer_pins_started_slice_and_records_owned_stop(slice_deployment):
    api, owner, states, manager, evidence = slice_deployment
    api['start_slice'](owner)
    slice_group = api['cgroup_path'](api['SLICE'])
    info = slice_group.stat()
    activation = json.loads((evidence / api['SLICE_RECEIPT']).read_bytes())
    assert activation == {
        'payload_sha256': DIGEST, 'boot_id': BOOT, 'invocation': INVOCATION,
        'control_group': api['SLICE_GROUP'], 'device': info.st_dev, 'inode': info.st_ino,
    }
    # The watchdog is outside the workload-accounting slice.
    watchdog = api['WATCHDOG']
    manager.side_effect([api['SYSTEMCTL'], '--system', '--no-ask-password', 'start', watchdog])
    assert states[watchdog]['ControlGroup'] == f'/system.slice/{watchdog}'
    api['stop_units'](owner)
    assert [call.args[0][-2:] for call in manager.call_args_list] == [
        ['start', api['SLICE']], ['stop', watchdog], ['stop', api['SLICE']],
    ]
    assert not slice_group.exists()
    assert json.loads((evidence / api['SLICE_STOP_RECEIPT']).read_bytes()) == {
        'activation': activation, 'owned_slice_removed': True,
    }
    # An interruption after slice removal retains enough authority for later cleanup.
    manager.reset_mock()
    api['stop_units'](owner)
    manager.assert_not_called()


@pytest.mark.parametrize('change, diagnostic', [
    ('foreign dependency', 'Foreign system-manager relationship'),
    ('foreign child', 'Unexpected cgroup entry'),
    ('direct member', 'contains direct processes'),
    ('different invocation', 'differs from its owned receipt'),
    ('different inode', 'differs from its owned receipt'),
    ('missing receipt', 'slice-identity'),
    ('still populated', 'no confirmed empty sample'),
])
def test_teardown_refuses_uncertain_or_foreign_slice(slice_deployment, change, diagnostic):
    api, owner, states, manager, evidence = slice_deployment
    api['start_slice'](owner)
    unit = api['SLICE']
    group = api['cgroup_path'](unit)
    if change == 'foreign dependency':
        states[unit]['ConsistsOf'] = 'foreign.service'
    elif change == 'foreign child':
        (group / 'foreign.scope').mkdir()
    elif change == 'direct member':
        (group / 'cgroup.procs').write_bytes(b'99\n')
    elif change == 'different invocation':
        states[unit]['InvocationID'] = 'd' * 32
    elif change == 'different inode':
        original = group.with_name('retired.slice')
        group.rename(original)
        group.mkdir()
        for item in original.iterdir():
            (group / item.name).write_bytes(item.read_bytes())
    elif change == 'missing receipt':
        (evidence / api['SLICE_RECEIPT']).unlink()
    else:
        (group / 'cgroup.events').write_bytes(b'populated 1\nfrozen 0\n')
    manager.reset_mock()
    with pytest.raises((RuntimeError, FileNotFoundError), match=diagnostic):
        api['stop_units'](owner)
    manager.assert_not_called()
    assert group.exists()


def test_unrecorded_slice_disappearance_cannot_complete_teardown(slice_deployment):
    api, owner, _, manager, evidence = slice_deployment
    api['start_slice'](owner)
    manager.side_effect([api['SYSTEMCTL'], '--system', '--no-ask-password', 'stop', api['SLICE']])
    manager.reset_mock()
    with pytest.raises(FileNotFoundError, match='slice-stop'):
        api['stop_units'](owner)
    manager.assert_not_called()
    assert (evidence / api['SLICE_RECEIPT']).is_file()


def test_active_service_with_wrong_cgroup_cannot_be_stopped(slice_deployment):
    api, owner, states, manager, _ = slice_deployment
    api['start_slice'](owner)
    watchdog = api['WATCHDOG']
    manager.side_effect([api['SYSTEMCTL'], '--system', '--no-ask-password', 'start', watchdog])
    states[watchdog]['ControlGroup'] = '/system.slice/foreign.service'
    manager.reset_mock()
    with pytest.raises(RuntimeError, match='Cannot stop unit outside its owned cgroup'):
        api['stop_units'](owner)
    manager.assert_not_called()
