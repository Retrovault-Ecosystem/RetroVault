"""D1 cgroup observation tests using ordinary disposable files only."""

from dataclasses import asdict
import errno
import os

import pytest

from services.libretro_runtime import managed_cgroup


GROUP = '/system.slice/rv-d1-fixture.service'


@pytest.fixture
def cgroup(tmp_path):
    node = tmp_path / GROUP[1:]
    node.mkdir(parents=True)
    files = {
        'cgroup.type': 'domain\n',
        'cgroup.procs': '12\n11\n',
        'cgroup.events': 'populated 1\nfrozen 0\n',
        'cpu.max': '100000 100000\n',
        'cpu.max.burst': '0\n',
        'cpu.stat': 'usage_usec 765\nnr_periods 12\nnr_throttled 3\n',
        'memory.max': '536870912\n',
        'memory.swap.max': '0\n',
        'memory.current': '16384\n',
        'memory.peak': '32768\n',
        'memory.events': 'max 1\noom 0\noom_kill 0\n',
        'pids.current': '5\n',
        'pids.max': '32\n',
        'pids.events': 'max 4\n',
    }
    for name, value in files.items():
        (node / name).write_text(value, encoding='ascii')
    return tmp_path, node


def _child(parent, name, members):
    child = parent / name
    child.mkdir()
    (child / 'cgroup.type').write_text('domain\n', encoding='ascii')
    (child / 'cgroup.procs').write_text(members, encoding='ascii')
    return child


def test_collects_limits_and_descendant_members(cgroup):
    root, node = cgroup
    middle = _child(node, 'descendants', '19\n')
    _child(middle, 'nested', '23\n')

    with managed_cgroup.open_workload_cgroup(GROUP, mount_root=root) as workload:
        record = workload.observe()

    assert record.limits_match
    assert record.populated and not record.empty
    assert record.processes == (11, 12, 19, 23)
    assert record.members == (('.', (11, 12)), ('descendants', (19,)), ('descendants/nested', (23,)))
    assert record.tasks == 5
    assert record.inode == node.stat().st_ino
    assert record.sample_finished_ns >= record.sample_started_ns
    assert not record.kernel_mount
    assert asdict(record)['memory_peak'] == 32768
    assert dict(record.memory_events)['max'] == 1
    assert dict(record.cpu_stat)['nr_throttled'] == 3
    assert dict(record.pids_events)['max'] == 4


@pytest.mark.parametrize('tasks,empty', [(0, True), (1, False)])
def test_distinguishes_empty_from_outstanding_task_accounting(cgroup, tasks, empty):
    root, node = cgroup
    (node / 'cgroup.procs').write_bytes(b'')
    (node / 'cgroup.events').write_bytes(b'populated 0\n')
    (node / 'pids.current').write_text(str(tasks) + '\n', encoding='ascii')

    with managed_cgroup.open_workload_cgroup(GROUP, mount_root=root) as workload:
        record = workload.observe()

    assert record.empty is empty
    assert not record.populated
    assert record.processes == ()


@pytest.mark.parametrize(('name', 'value'), [
    ('memory.max', b'max\n'),
    ('memory.swap.max', b'1\n'),
    ('pids.max', b'31\n'),
    ('cpu.max', b'50000 100000\n'),
    ('cpu.max', b'max 100000\n'),
    ('cpu.max.burst', b'1\n'),
])
def test_reports_different_limits_without_granting_a_match(cgroup, name, value):
    root, node = cgroup
    (node / name).write_bytes(value)

    with managed_cgroup.open_workload_cgroup(GROUP, mount_root=root) as workload:
        assert not workload.observe().limits_match


@pytest.mark.parametrize(('name', 'value'), [
    ('memory.max', b'-1\n'),
    ('memory.current', b'18446744073709551616\n'),
    ('memory.peak', b'1' * 8193),
    ('pids.events', b'max 0\nmax 1\n'),
    ('cpu.stat', b'usage_usec 10\n'),
    ('cpu.max', b'100000 0\n'),
    ('cgroup.events', b'populated 0\n'),
    ('cgroup.events', b'populated 2\n'),
    ('cgroup.type', b'domain threaded\n'),
    ('cgroup.procs', b'12\n12\n'),
    ('cgroup.procs', b'0\n'),
    ('cgroup.procs', b'\0\n'),
    ('pids.current', b'1\n'),
])
def test_rejects_malformed_or_inconsistent_evidence(cgroup, name, value):
    root, node = cgroup
    (node / name).write_bytes(value)

    with managed_cgroup.open_workload_cgroup(GROUP, mount_root=root) as workload:
        with pytest.raises(managed_cgroup.CgroupEvidenceError):
            workload.observe()


@pytest.mark.parametrize('group', [
    'system.slice/rv-d1-fixture.service',
    '/user.slice/rv-d1-fixture.service',
    '/system.slice/../rv-d1-fixture.service',
    '/system.slice/rv-d1-fixture.service/other.service',
    '/system.slice/rv-d1-fixture.scope',
    '/system.slice/rv d1 fixture.service',
])
def test_rejects_invalid_cgroup_paths(cgroup, group):
    root, _ = cgroup
    with pytest.raises(managed_cgroup.CgroupEvidenceError):
        with managed_cgroup.open_workload_cgroup(group, mount_root=root):
            pytest.fail('Invalid group path produced an observer.')


@pytest.mark.parametrize('replace', [False, True])
def test_removed_or_replaced_group_cannot_prove_emptiness(cgroup, replace):
    root, node = cgroup
    with managed_cgroup.open_workload_cgroup(GROUP, mount_root=root) as workload:
        assert not workload.observe().empty
        node.rename(node.with_name('retired.service'))
        if replace:
            node.mkdir()
        with pytest.raises(managed_cgroup.CgroupEvidenceError):
            workload.observe()


def test_rejects_cgroup_links(cgroup):
    root, node = cgroup
    (node / 'fake-child').symlink_to(root)
    with managed_cgroup.open_workload_cgroup(GROUP, mount_root=root) as workload:
        with pytest.raises(managed_cgroup.CgroupEvidenceError):
            workload.observe()
    node.rename(node.with_name('relocated.service'))
    node.symlink_to(node.with_name('relocated.service'))
    with pytest.raises(managed_cgroup.CgroupEvidenceError):
        with managed_cgroup.open_workload_cgroup(GROUP, mount_root=root):
            pytest.fail('Group symlink produced an observer.')


def test_repeated_child_membership_and_changed_sample_are_unavailable(cgroup, monkeypatch):
    root, node = cgroup
    child = _child(node, 'child', '11\n')
    original = managed_cgroup._read_cgroup_file

    with managed_cgroup.open_workload_cgroup(GROUP, mount_root=root) as workload:
        with pytest.raises(managed_cgroup.CgroupEvidenceError):
            workload.observe()
        (child / 'cgroup.procs').write_bytes(b'13\n')
        assert workload.observe().processes == (11, 12, 13)

        def move_during_sampling(fd, name):
            if name == 'memory.current':
                (child / 'cgroup.procs').write_bytes(b'14\n')
            return original(fd, name)

        monkeypatch.setattr(managed_cgroup, '_read_cgroup_file', move_during_sampling)
        with pytest.raises(managed_cgroup.CgroupEvidenceError):
            workload.observe()

    with pytest.raises(managed_cgroup.CgroupEvidenceError):
        workload.observe()


@pytest.fixture
def retained_slice(cgroup):
    root, old_node = cgroup
    node = root / managed_cgroup.MANAGED_SLICE_GROUP[1:]
    old_node.rename(node)
    (node / 'cgroup.procs').write_bytes(b'')
    leaf = _child(node, managed_cgroup.MANAGED_SERVICE, '11\n12\n')
    return root, node, leaf


def test_leaf_pruning_keeps_the_exact_slice_observable(retained_slice):
    root, node, leaf = retained_slice
    with managed_cgroup.open_managed_workload_slice(managed_cgroup.MANAGED_SLICE_GROUP, mount_root=root) as group:
        with pytest.raises(managed_cgroup.CgroupEvidenceError, match='no pinned service leaf'):
            group.observe()
        binding = group.binding
        assert group.pin_service_leaf(leaf.name)['inode'] == leaf.stat().st_ino
        live = group.observe()
        assert live.members == (('.', ()), (leaf.name, (11, 12)))
        leaf.rename(root / 'retired.service')
        (node / 'cgroup.events').write_bytes(b'populated 0\n')
        assert not group.observe().empty
        (node / 'pids.current').write_bytes(b'0\n')
        terminal = group.observe()
        assert terminal.empty and terminal.processes == ()
        assert terminal.members == (('.', ()),)
        assert (terminal.device, terminal.inode) == (binding['device'], binding['inode'])
        assert not terminal.kernel_mount


@pytest.mark.parametrize('drift,diagnostic', [
    ('slice process', 'outside the pinned service leaf'),
    ('foreign empty child', 'foreign cgroup'),
    ('nested empty child', 'foreign cgroup'),
    ('leaf replacement', 'leaf was replaced'),
    ('slice replacement', 'cgroup identity changed'),
    ('ancestor replacement', 'cgroup identity changed'),
])
def test_retained_slice_rejects_foreign_or_replaced_membership(retained_slice, drift, diagnostic):
    root, node, leaf = retained_slice
    with managed_cgroup.open_managed_workload_slice(managed_cgroup.MANAGED_SLICE_GROUP, mount_root=root) as group:
        group.pin_service_leaf(leaf.name)
        if drift == 'slice process':
            (node / 'cgroup.procs').write_bytes(b'42\n')
        elif drift == 'foreign empty child':
            _child(node, 'foreign.service', '')
        elif drift == 'nested empty child':
            _child(leaf, 'nested', '')
        else:
            original = {'leaf replacement': leaf, 'slice replacement': node,
                        'ancestor replacement': node.parent}[drift]
            original.rename(root / 'retired')
            original.mkdir()
        with pytest.raises(managed_cgroup.CgroupEvidenceError, match=diagnostic):
            group.observe()


@pytest.mark.parametrize('prune', [True, False])
def test_retry_requires_actual_disappearance_of_known_leaf(retained_slice, monkeypatch, prune):
    root, node, leaf = retained_slice
    leaf_id = leaf.stat().st_ino
    original_read = managed_cgroup._read_cgroup_file

    def flaky_read(fd, name):
        if os.fstat(fd).st_ino == leaf_id and name == 'cgroup.procs':
            if prune:
                leaf.rename(root / 'retired')
                (node / 'cgroup.events').write_bytes(b'populated 0\n')
                (node / 'pids.current').write_bytes(b'0\n')
            raise OSError(errno.ENODEV, 'fixture error')
        return original_read(fd, name)

    with managed_cgroup.open_managed_workload_slice(managed_cgroup.MANAGED_SLICE_GROUP, mount_root=root) as group:
        group.pin_service_leaf(leaf.name)
        monkeypatch.setattr(managed_cgroup, '_read_cgroup_file', flaky_read)
        if prune:
            with pytest.raises(managed_cgroup.CgroupSampleChanged):
                group.observe()
            assert group.observe().empty
        else:
            with pytest.raises(managed_cgroup.CgroupEvidenceError, match='errno 19') as error:
                group.observe()
            assert not isinstance(error.value, managed_cgroup.CgroupSampleChanged)
