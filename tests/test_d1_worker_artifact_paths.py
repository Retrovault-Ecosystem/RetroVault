"""Verify private worker paths in a disposable Linux namespace."""

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock, call

import pytest

from services.libretro_runtime.launch_boundary import BoundaryObservation, LaunchPlan, digest
from services.libretro_runtime.models import LaunchRequest
from services.libretro_runtime.protocol import Decoder
from services.libretro_runtime.worker_artifact_paths import (
    WorkerPathObservation, verify_worker_mapping, worker_artifact_mounts,
)
from services.libretro_runtime.worker_path_startup import WorkerPathStartupObservation, WorkerPathSupervisor


_BWRAP = '/usr/bin/bwrap'
_PYTHON = '/usr/bin/python3.14'
_LIBDIR = '/usr/lib/x86_64-linux-gnu'
_LOADER = '/lib64/ld-linux-x86-64.so.2'
_STDLIB = '/usr/lib/python3.14'
_RUNTIME = Path(__file__).resolve().parents[1] / 'services/libretro_runtime'

pytestmark = pytest.mark.skipif(
    sys.platform != 'linux' or any(not os.path.exists(p) for p in (_BWRAP, _PYTHON, _LOADER, _STDLIB)),
    reason='D1 namespace fixtures require the local Linux Bubblewrap and Python runtime',
)

_OBSERVE = '''
import errno
import json
import os
import sys
from dataclasses import asdict

sys.path.insert(0, '/fixture-code')
from services.libretro_runtime.worker_artifact_paths import observe_worker_path

core, content, core_fd, content_fd = sys.argv[1:]
records = []
for path in core, content:
    records.append(asdict(observe_worker_path(path)))
    try:
        fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW)
    except OSError as error:
        # Read-only mode can deny the open before the read-only mount check.
        if error.errno not in (errno.EROFS, errno.EACCES):
            raise
    else:
        os.close(fd)
        raise RuntimeError('Worker artifact opened for write')
for descriptor in core_fd, content_fd:
    try:
        os.fstat(int(descriptor))
    except OSError as error:
        if error.errno != errno.EBADF:
            raise
    else:
        raise RuntimeError('Setup source descriptor leaked to fixture')
print(json.dumps({'mount_namespace': os.readlink('/proc/self/ns/mnt'), 'artifacts': records}))
'''


@pytest.fixture
def plan_and_sources(tmp_path):
    paths = [tmp_path / 'fixture.so', tmp_path / 'chosen.nes']
    payloads = [b'Synthetic FCEUmm bytes\n' * 4096, b'Synthetic selected NES edition\n']
    for path, payload in zip(paths, payloads, strict=True):
        path.write_bytes(payload)
    core_sha256, content_sha256 = (hashlib.sha256(payload).hexdigest() for payload in payloads)
    request = LaunchRequest(
        run_id='path-fixture',
        core_path='/d1/core/fceumm_libretro.so',
        core_sha256=core_sha256,
        content_path='/d1/content/chosen.nes',
        content_sha256=content_sha256,
        system_directory='/d1/system',
        save_directory='/d1/save',
        build_manifest_sha256='a' * 64,
    )
    plan = LaunchPlan(request, 'b' * 64, 'c' * 64, content_sha256, 'd' * 64)
    return plan, {'core_file': str(paths[0]), 'edition_file': str(paths[1])}


def run_fixture(plan, mounts, options):
    return subprocess.run(
        (_BWRAP, '--unshare-user', '--unshare-pid', '--unshare-net',
         '--die-with-parent', '--clearenv', '--cap-drop', 'ALL', '--chdir', '/',
         '--proc', '/proc',
         '--ro-bind', _PYTHON, _PYTHON,
         '--ro-bind', _LOADER, _LOADER,
         '--ro-bind', _LIBDIR, _LIBDIR,
         '--ro-bind', _STDLIB, _STDLIB,
         '--ro-bind', str(_RUNTIME), '/fixture-code/services/libretro_runtime',
         *options, '--remount-ro', '/',
         '--', _PYTHON, '-I', '-S', '-B', '-c', _OBSERVE,
         plan.request.core_path, plan.request.content_path, *map(str, mounts.pass_fds)),
        pass_fds=mounts.pass_fds, stdin=subprocess.DEVNULL, capture_output=True,
        timeout=8, cwd='/', env={'LANG': 'C'},
    )


def fixture_report(result):
    assert result.returncode == 0, result.stderr.decode(errors='replace')
    assert len(result.stdout) < 4096 and not result.stderr
    record = json.loads(result.stdout)
    assert record['mount_namespace'] != os.readlink('/proc/self/ns/mnt')
    artifacts = tuple(WorkerPathObservation(**row) for row in record['artifacts'])
    return record['mount_namespace'], artifacts


def observations(result):
    return fixture_report(result)[1]


def test_maps_sealed_bytes_at_real_readonly_worker_paths(plan_and_sources):
    plan, sources = plan_and_sources
    paths = plan.request.core_path, plan.request.content_path
    host_paths = tuple(map(os.path.lexists, paths))
    with worker_artifact_mounts(plan, **sources) as mounts:
        original_identities = tuple((os.fstat(fd).st_dev, os.fstat(fd).st_ino) for fd in mounts.pass_fds)
        assert all(not os.get_inheritable(fd) for fd in mounts.pass_fds)
        observed = observations(run_fixture(plan, mounts, mounts.options))
        mapping = verify_worker_mapping(plan, mounts.staging, observed)
        assert mapping.plan_sha256 == plan.sha256
        assert mapping.staging_sha256 == mounts.staging.sha256
        assert mapping.core.sha256 == plan.request.core_sha256
        assert mapping.content.sha256 == plan.library_content_sha256
        assert mapping.core.read_only and mapping.content.read_only
        assert (mapping.core.device, mapping.core.inode) != original_identities[0]
        assert (mapping.content.device, mapping.content.inode) != original_identities[1]
        assert all(os.fstat(fd).st_size > 0 for fd in mounts.pass_fds)
        assert tuple(map(os.path.lexists, paths)) == host_paths
    for fd in mounts.pass_fds:
        with pytest.raises(OSError):
            os.fstat(fd)


def test_readonly_namespace_with_roles_swapped_cannot_verify(plan_and_sources):
    plan, sources = plan_and_sources
    with worker_artifact_mounts(plan, **sources) as mounts:
        options = list(mounts.options)
        options[3], options[8] = options[8], options[3]
        observed = observations(run_fixture(plan, mounts, options))
        with pytest.raises(ValueError, match='does not match verified staging'):
            verify_worker_mapping(plan, mounts.staging, observed)


@pytest.mark.parametrize('fault', ['writable', 'symlink'])
def test_refuses_unsafe_private_path(plan_and_sources, fault):
    plan, sources = plan_and_sources
    with worker_artifact_mounts(plan, **sources) as mounts:
        options = list(mounts.options)
        if fault == 'writable':
            options[2] = '--bind-data'
            expected = b'Worker artifact mount is writable'
        else:
            options[:5] = ['--symlink', plan.request.content_path, plan.request.core_path]
            expected = b'Too many levels of symbolic links'
        result = run_fixture(plan, mounts, options)
        assert result.returncode != 0
        assert not result.stdout
        assert expected in result.stderr


def test_mapping_rejects_foreign_staging_receipt(plan_and_sources):
    plan, sources = plan_and_sources
    with worker_artifact_mounts(plan, **sources) as mounts:
        observed = observations(run_fixture(plan, mounts, mounts.options))
        foreign = replace(mounts.staging, run_id='foreign-run')
        with pytest.raises(ValueError, match='different staging run'):
            verify_worker_mapping(plan, foreign, observed)


@pytest.mark.parametrize(('fault', 'error'), [
    ('none', None),
    ('swapped', 'does not match verified staging'),
    ('writable', 'Worker artifact mount is writable'),
    ('symlink', 'Too many levels of symbolic links'),
    ('missing', 'Invalid worker path observation'),
    ('process', 'Invalid worker path observation'),
    ('boundary', 'Invalid worker path observation'),
    ('plan', 'Invalid worker path observation'),
    ('staging', 'Invalid worker path observation'),
    ('namespace', 'Invalid worker path observation'),
    ('missing_namespace', 'missing a mount namespace identity'),
    ('open', 'Invalid worker path observation'),
    ('stale', 'stale or has invalid timing'),
    ('future', 'stale or has invalid timing'),
    ('deadline', 'Admission/startup deadline'),
    ('unacknowledged', 'Authoritative evidence append failed'),
    ('publication_delay', 'Stale/future observation'),
    ('slow_observer', 'Stale/future observation'),
])
def test_worker_paths_gate_release_and_configure(plan_and_sources, fault, error):
    """Use actual namespace measurements with a mock process authority."""
    plan, sources = plan_and_sources
    now = [10.0]
    token = 'fixture-process'
    boundary_id = 'fixture-boundary'
    authority = Mock(spec=['create_gated', 'observe', 'release', 'send', 'kill', 'poll_exit', 'reaped'])
    authority.create_gated.return_value = token
    authority.poll_exit.return_value = -9
    authority.reaped.return_value = True
    retained = []

    def append(record):
        if record['kind'] == 'worker_paths_verified':
            if fault == 'unacknowledged':
                return '0' * 64
            if fault == 'publication_delay':
                now[0] += 2
        retained.append(record)
        return digest(record)

    evidence = Mock()
    evidence.append.side_effect = append
    def release(*_):
        assert retained[-1]['kind'] == 'worker_paths_verified'

    authority.release.side_effect = release

    with worker_artifact_mounts(plan, **sources) as mounts:
        options = list(mounts.options)
        if fault == 'swapped':
            options[3], options[8] = options[8], options[3]
        elif fault == 'writable':
            options[2] = '--bind-data'
        elif fault == 'symlink':
            options[:5] = ['--symlink', plan.request.content_path, plan.request.core_path]
        fixture = run_fixture(plan, mounts, options)
        if fixture.returncode == 0:
            namespace, _ = fixture_report(fixture)
        else:
            # The rejected fixture cannot emit a path report. Its mock boundary
            # record still supplies the required namespace field.
            namespace = 'mnt:[1]'
        authority.observe.side_effect = lambda *_: BoundaryObservation(
            token, boundary_id, now[0], tuple(plan.requirements().items()), True,
            None if fault == 'missing_namespace' else namespace,
        )

        def measure(owned_token, observation_id, observed_plan, staging_sha256):
            assert (owned_token, observation_id, observed_plan, staging_sha256) == (
                token, boundary_id, plan, mounts.staging.sha256,
            )
            observed_namespace, artifacts = fixture_report(fixture)
            paths = WorkerPathStartupObservation(
                owned_token, observation_id, plan.sha256, staging_sha256,
                observed_namespace, now[0], True, artifacts,
            )
            if fault == 'missing':
                return None
            if fault == 'deadline':
                now[0] += 15
            elif fault == 'slow_observer':
                now[0] += 2
            changes = {
                'process': {'process_token': 'foreign-process'},
                'boundary': {'boundary_observation_id': 'foreign-observation'},
                'plan': {'plan_sha256': '0' * 64},
                'staging': {'staging_sha256': '0' * 64},
                'namespace': {'mount_namespace': 'mnt:[1]'},
                'open': {'workload_gate_closed': False},
                'stale': {'observed_at': now[0] - 1},
                'future': {'observed_at': now[0] + 1},
            }
            return replace(paths, **changes.get(fault, {}))

        observer = Mock(side_effect=measure)
        supervisor = WorkerPathSupervisor(
            plan, authority, evidence, lambda: now[0],
            staging=mounts.staging, observe_worker_paths=observer,
        )
        supervisor.begin()
        if fault == 'missing_namespace':
            observer.assert_not_called()
        else:
            observer.assert_called_once_with(token, boundary_id, plan, mounts.staging.sha256)

        if error is None:
            authority.release.assert_called_once_with(token, plan.sha256, boundary_id)
            assert supervisor.state == 'STARTING'
            authority.send.assert_called_once()
            assert Decoder().feed(authority.send.call_args.args[1])[0]['type'] == 'CONFIGURE'
            assert authority.mock_calls[:3] == [
                call.create_gated(plan), call.observe(token, plan), call.release(token, plan.sha256, boundary_id),
            ]
            assert [row['kind'] for row in retained] == [
                'begin', 'boundary_verified', 'worker_paths_verified', 'parent_message',
            ]
            mapping = retained[2]['payload']
            assert mapping['mapping']['staging_sha256'] == mounts.staging.sha256
            assert mapping['mapping']['core']['sha256'] == plan.request.core_sha256
            assert mapping['mapping']['content']['sha256'] == plan.library_content_sha256
            assert mapping['mount_namespace'] != os.readlink('/proc/self/ns/mnt')
            authority.kill.assert_not_called()
        else:
            assert supervisor.state == 'KILLING'
            assert error in supervisor.primary[0]
            authority.release.assert_not_called()
            authority.send.assert_not_called()
            authority.kill.assert_called_once_with(token)
            supervisor.output_eof()
            supervisor.stderr_eof()
            supervisor.poll()
            authority.reaped.assert_called_once_with(token)
            assert supervisor.state == 'DONE'
            status = 'INCOMPLETE' if fault == 'unacknowledged' else 'FAILED'
            assert supervisor.final_record['payload']['disposition'] == status
