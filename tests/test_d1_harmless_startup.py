"""Verify the live D1 gate with sealed synthetic bytes and a fixed probe."""

from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import errno
import os
from pathlib import Path
import sys

import pytest

from services.libretro_runtime import harmless_startup
from services.libretro_runtime.harmless_worker import CONTENT_FIXTURE, CORE_FIXTURE
from services.libretro_runtime.launch_boundary import LaunchPlan
from services.libretro_runtime.models import LaunchRequest


pytestmark = pytest.mark.skipif(
    sys.platform != 'linux' or os.geteuid() == 0
    or any(not os.path.exists(path)
           for path in ('/usr/bin/bwrap', '/usr/bin/python3.14', '/lib64/ld-linux-x86-64.so.2')),
    reason='D1 live probe requires the unprivileged Linux fixture tools',
)


@pytest.fixture
def disposable():
    request = LaunchRequest(
        run_id='harmless-live-test',
        core_path='/d1/core/fceumm_libretro.so',
        core_sha256=sha256(CORE_FIXTURE).hexdigest(),
        content_path='/d1/content/fixture.nes',
        content_sha256=sha256(CONTENT_FIXTURE).hexdigest(),
        system_directory='/d1/system',
        save_directory='/d1/save',
        build_manifest_sha256=sha256(b'fixture build').hexdigest(),
    )
    return LaunchPlan(request, sha256(b'fixture runtime').hexdigest(),
                      sha256(b'fixture worker').hexdigest(), request.content_sha256,
                      sha256(b'fixture admission').hexdigest())


@pytest.fixture
def fixture_sources(tmp_path):
    core, content = tmp_path / 'inert.so', tmp_path / 'inert.nes'
    core.write_bytes(CORE_FIXTURE)
    content.write_bytes(CONTENT_FIXTURE)
    return {'core_file': str(core), 'edition_file': str(content)}


def assert_owned_probe_exited(result):
    assert result.probe_pid is not None
    assert result.probe_exited
    assert result.monitor_exit is not None
    assert not result.cleanup_errors
    assert result.mount_namespace != os.readlink('/proc/self/ns/mnt')


def test_live_probe_releases_configures_and_reaps(disposable, fixture_sources):
    result = harmless_startup.run_harmless_startup(disposable, **fixture_sources)

    assert_owned_probe_exited(result)
    assert result.release_written and result.configure_written
    assert result.monitor_exit == 0
    assert result.disposition == 'COMPLETE'
    assert result.final['payload']['operational_qualification'] is False
    assert result.final['payload']['terminal'] == {'primary': 'STOPPED', 'cleanup': [], 'frames': 0}
    kinds = [entry['kind'] for entry in result.records]
    assert kinds.index('worker_paths_verified') < kinds.index('parent_message') < kinds.index('worker_message')
    verified = next(entry['payload'] for entry in result.records if entry['kind'] == 'worker_paths_verified')
    assert verified['mount_namespace'] == result.mount_namespace
    assert verified['mapping']['core']['sha256'] == disposable.request.core_sha256
    assert verified['mapping']['content']['sha256'] == disposable.request.content_sha256
    assert result.records[0]['payload']['boundary_properties'] == 'fixture-only'


@pytest.mark.parametrize('fault', ['swapped', 'writable'])
def test_real_private_path_failure_aborts_before_release(disposable, fixture_sources, monkeypatch, fault):
    original = harmless_startup.worker_artifact_mounts

    @contextmanager
    def altered(*args, **kwargs):
        with original(*args, **kwargs) as mounts:
            options = list(mounts.options)
            if fault == 'swapped':
                options[3], options[8] = options[8], options[3]
            else:
                options[2] = '--bind-data'
            yield replace(mounts, options=tuple(options))

    monkeypatch.setattr(harmless_startup, 'worker_artifact_mounts', altered)
    result = harmless_startup.run_harmless_startup(disposable, **fixture_sources)

    assert_owned_probe_exited(result)
    assert result.monitor_exit != 0
    assert not result.release_written and not result.configure_written
    assert result.disposition == 'FAILED'
    assert result.final['payload']['terminal'] is None
    assert not any(entry['kind'] == 'parent_message' for entry in result.records)
    if fault == 'swapped':
        assert 'does not match verified staging' in result.final['payload']['primary'][0]
    else:
        assert 'Worker artifact mount is writable' in result.final['payload']['primary'][0]


def test_live_probe_cannot_release_without_evidence_ack(disposable, fixture_sources, monkeypatch):
    append = harmless_startup._MemoryEvidence.append

    def reject(self, entry):
        receipt = append(self, entry)
        return '0' * 64 if entry['kind'] == 'worker_paths_verified' else receipt

    monkeypatch.setattr(harmless_startup._MemoryEvidence, 'append', reject)
    result = harmless_startup.run_harmless_startup(disposable, **fixture_sources)

    assert_owned_probe_exited(result)
    assert result.monitor_exit != 0
    assert not result.release_written and not result.configure_written
    assert result.disposition == 'INCOMPLETE'
    assert result.final['payload']['evidence_errors']


def test_release_rechecks_live_namespace_after_path_ack(disposable, fixture_sources, monkeypatch):
    live_namespace = harmless_startup._HarmlessAuthority._live_namespace

    def lose_before_release(self):
        namespace = live_namespace(self)
        if self.release_attempted:
            raise ValueError('Fixture namespace continuity lost at release.')
        return namespace

    monkeypatch.setattr(harmless_startup._HarmlessAuthority, '_live_namespace', lose_before_release)
    result = harmless_startup.run_harmless_startup(disposable, **fixture_sources)

    assert_owned_probe_exited(result)
    assert any(entry['kind'] == 'worker_paths_verified' for entry in result.records)
    assert result.disposition == 'FAILED'
    assert 'continuity lost at release' in result.final['payload']['primary'][0]
    assert not result.release_written and not result.configure_written


def test_nonfixture_plan_is_rejected_before_any_process(disposable, fixture_sources, monkeypatch):
    def deny(*args, **kwargs):
        pytest.fail('An unauthorized fixture started a process.')

    monkeypatch.setattr(harmless_startup.subprocess, 'Popen', deny)
    other = replace(disposable, request=replace(disposable.request, core_sha256='f' * 64))
    with pytest.raises(ValueError, match='Only inert D1 probe artifacts'):
        harmless_startup.run_harmless_startup(other, **fixture_sources)


def containment_record(result, kind):
    return next(row['payload'] for row in result.startup.records if row['kind'] == kind)


def assert_host_controls_intact(result):
    assert result.host_canary_unchanged
    assert result.host_listener_reachable_before and result.host_listener_reachable_after


def test_containment_blocks_host_resources_and_allows_private_save(disposable, fixture_sources, monkeypatch):
    create = harmless_startup._HarmlessAuthority.create_gated
    owned = []

    def track(self, plan):
        owned.append(self)
        return create(self, plan)

    monkeypatch.setattr(harmless_startup._HarmlessAuthority, 'create_gated', track)
    result = harmless_startup.run_harmless_containment(disposable, **fixture_sources)

    assert_host_controls_intact(result)
    assert_owned_probe_exited(result.startup)
    assert result.startup.disposition == 'COMPLETE'
    assert result.startup.release_written and result.startup.configure_written
    observations = containment_record(result, 'harmless_containment_verified')['checks']
    assert observations['host_canary_absent']
    assert observations['root_read_only']
    assert observations['save_writable'] and observations['save_cleanup']
    assert observations['network_interfaces'] == ['lo']
    assert observations['ipv4_loopback_errno'] in (errno.ECONNREFUSED, errno.ENETUNREACH)
    assert observations['no_external_ipv4_routes']
    assert observations['visible_pids'] == [1] and observations['host_pid_absent']
    assert observations['open_descriptors'] == [0, 1, 2]
    authority, = owned
    assert not Path(authority.challenge.host_canary).parent.exists()
    assert all(stream.closed for stream in (authority.process.stdin, authority.process.stdout,
                                            authority.process.stderr))
    for fd in (*authority.mounts.pass_fds, authority.pidfd, authority.proc_fd, authority.info_fd):
        with pytest.raises(OSError) as closed:
            os.fstat(fd)
        assert closed.value.errno == errno.EBADF


def test_visible_host_canary_blocks_live_release(disposable, fixture_sources, monkeypatch):
    create = harmless_startup._HarmlessAuthority.create_gated

    def expose_disposable_canary(self, plan):
        canary = self.challenge.host_canary
        self.mounts = replace(self.mounts, options=(*self.mounts.options, '--ro-bind', canary, canary))
        return create(self, plan)

    monkeypatch.setattr(harmless_startup._HarmlessAuthority, 'create_gated', expose_disposable_canary)
    result = harmless_startup.run_harmless_containment(disposable, **fixture_sources)

    assert_host_controls_intact(result)
    assert_owned_probe_exited(result.startup)
    assert result.startup.disposition == 'FAILED'
    assert not result.startup.release_written and not result.startup.configure_written
    rejected = containment_record(result, 'harmless_containment_rejected')['checks']
    assert rejected['host_canary_absent'] is False
    assert 'host_canary_absent' in result.startup.final['payload']['primary'][0]


def test_setup_deadline_kills_owned_probe_with_gate_closed(disposable, fixture_sources):
    result = harmless_startup.run_harmless_containment(disposable, **fixture_sources, scenario='setup-stall')

    assert_host_controls_intact(result)
    assert_owned_probe_exited(result.startup)
    assert result.startup.disposition == 'FAILED'
    assert not result.startup.release_written and not result.startup.configure_written
    assert result.startup.final['payload']['terminal'] is None
    expiry = containment_record(result, 'harmless_setup_deadline')
    assert expiry['probe_pid'] == result.startup.probe_pid
    assert expiry['expired_at'] >= expiry['deadline']
    assert 2 <= result.elapsed_seconds < 8


def test_workload_deadline_terminates_and_reaps_private_descendant(disposable, fixture_sources):
    result = harmless_startup.run_harmless_containment(disposable, **fixture_sources, scenario='workload-stall')

    assert_host_controls_intact(result)
    assert_owned_probe_exited(result.startup)
    assert result.startup.disposition == 'FAILED'
    assert result.startup.release_written and result.startup.configure_written
    assert result.startup.final['payload']['terminal'] is None
    assert result.startup.descendant_pid is not None and result.startup.descendant_exited
    assert result.startup.descendant_pid != result.startup.probe_pid
    observed = containment_record(result, 'harmless_containment_verified')
    assert observed['descendant_host_pid'] == result.startup.descendant_pid
    expiry = containment_record(result, 'harmless_workload_deadline')
    assert expiry['expired_at'] >= expiry['configured_at'] + 2
    assert 2 <= result.elapsed_seconds < 8


def test_same_host_credentials_cannot_open_production_gate(disposable, fixture_sources):
    result = harmless_startup.run_harmless_containment(
        disposable, **fixture_sources, scenario='credential-check',
    )

    assert_host_controls_intact(result)
    assert_owned_probe_exited(result.startup)
    credentials = containment_record(result, 'harmless_effective_credentials')
    assert credentials['host_controller_uid'] == os.geteuid()
    assert credentials['host_controller_gid'] == os.getegid()
    assert credentials['workload']['uids'][1] == os.geteuid()
    assert credentials['workload']['gids'][1] == os.getegid()
    assert credentials['workload']['cap_eff'] == 0
    assert credentials['workload']['no_new_privs'] is True
    assert credentials['production_qualification'] is False
    assert 'share a host UID or GID' in result.startup.final['payload']['primary'][0]
    assert result.startup.disposition == 'FAILED'
    assert not result.startup.release_written and not result.startup.configure_written


def test_resource_limits_check_effective_memory_and_shared_save_capacity(disposable, fixture_sources):
    result = harmless_startup.run_harmless_containment(
        disposable, **fixture_sources, scenario='resource-limits',
    )

    assert_host_controls_intact(result)
    assert_owned_probe_exited(result.startup)
    assert result.startup.disposition == 'COMPLETE'
    assert result.startup.release_written and result.startup.configure_written
    limits = containment_record(result, 'harmless_resource_limits_verified')
    assert limits['memory_scope'] == 'one-process-address-space'
    assert limits['parent_address_space_bytes'] == [536870912, 536870912]
    assert limits['storage_scope'] == 'one-private-save-tmpfs'
    measurements = limits['measurements']
    assert measurements['address_space_overlimit_errno'] == errno.ENOMEM
    assert measurements['save_capacity_bytes'] == measurements['save_available_after_bytes'] == 67108864
    assert measurements['save_allocated_file_bytes'] == [33554432, 33554432]
    assert measurements['save_available_at_limit_bytes'] == 0
    assert measurements['save_overlimit_errno'] == errno.ENOSPC
    assert measurements['save_probe_files_removed']


@pytest.mark.parametrize(('scenario', 'actor', 'controller_alive'), [
    ('controller-death', 'watchdog', False),
    ('heartbeat-expiry', 'watchdog', True),
    ('watchdog-loss', 'manager-analogue', True),
])
def test_independent_fixture_actor_terminates_workload_and_descendant(
    disposable, fixture_sources, scenario, actor, controller_alive,
):
    result = harmless_startup.run_harmless_containment(disposable, **fixture_sources, scenario=scenario)

    assert_host_controls_intact(result)
    assert_owned_probe_exited(result.startup)
    assert result.startup.release_written and result.startup.configure_written
    assert result.startup.descendant_pid is not None and result.startup.descendant_exited
    assert result.startup.disposition == 'FAILED'
    assert result.startup.monitor_exit != 0 and result.startup.final['payload']['terminal'] is None
    assert not any(row['kind'] == 'harmless_workload_deadline' for row in result.startup.records)
    watchdog = result.startup.watchdog
    assert watchdog is not None, result.startup.watchdog_error
    assert watchdog['actor'] == actor
    assert watchdog['cause'] == scenario
    assert watchdog['target_pid'] == result.startup.probe_pid
    assert watchdog['target_exited'] is True
    assert watchdog['controller_alive_at_action'] is controller_alive
    assert watchdog['armed_ns'] <= watchdog['action_ns']
