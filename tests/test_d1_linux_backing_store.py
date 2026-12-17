"""Verify the Linux store with disposable files containing synthetic bytes."""

import errno
import hashlib
import os
import stat
import sys

import pytest

from services.libretro_runtime.artifact_staging import stage_artifacts
from services.libretro_runtime.launch_boundary import LaunchPlan
from services.libretro_runtime.linux_backing_store import LinuxStagingBackend
from services.libretro_runtime.models import LaunchRequest


pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux backing store tests')


@pytest.fixture
def fixture_files(tmp_path):
    core, edition = tmp_path / 'fixture.so', tmp_path / 'edition.nes'
    # Cross a copy chunk boundary without embedding a native binary.
    core.write_bytes(b'FCEUmm backing object fixture\n' * 4096)
    edition.write_bytes(b'Plain bytes for the selected NES edition')
    request = LaunchRequest(
        run_id='os-stage-test',
        core_path='/d1/core/fceumm_libretro.so',
        core_sha256=hashlib.sha256(core.read_bytes()).hexdigest(),
        content_path='/d1/content/edition.nes',
        content_sha256=hashlib.sha256(edition.read_bytes()).hexdigest(),
        system_directory='/d1/system',
        save_directory='/d1/save',
        build_manifest_sha256='a' * 64,
    )
    plan = LaunchPlan(request, 'b' * 64, 'c' * 64, request.content_sha256, 'd' * 64)
    return plan, core, edition


@pytest.fixture
def memfds(monkeypatch):
    """Record real descriptors without replacing their OS behavior."""
    create = os.memfd_create
    descriptors = []

    def capture(*args):
        fd = create(*args)
        descriptors.append(fd)
        return fd

    monkeypatch.setattr(os, 'memfd_create', capture)
    return descriptors


def _stage(plan, core, edition):
    backend = LinuxStagingBackend(core_file=str(core), edition_file=str(edition))
    return stage_artifacts(plan, core_file=str(core), edition_file=str(edition), backend=backend)


def _assert_closed(descriptors, expected_count):
    assert len(descriptors) == expected_count
    for fd in descriptors:
        with pytest.raises(OSError) as closed:
            os.fstat(fd)
        assert closed.value.errno == errno.EBADF


def test_staged_pair_matches_plan_and_kernel_enforces_seals(fixture_files, memfds):
    plan, core, edition = fixture_files
    original = [core.read_bytes(), edition.read_bytes()]

    with _stage(plan, core, edition) as receipt:
        assert receipt.plan_sha256 == plan.sha256
        assert receipt.core.sha256 == plan.request.core_sha256
        assert receipt.content.sha256 == plan.library_content_sha256
        assert receipt.core.backing.worker_path == plan.request.core_path
        assert receipt.content.backing.worker_path == plan.request.content_path
        assert receipt.core.backing.object_id != receipt.content.backing.object_id
        assert len(memfds) == 2
        for fd, raw, verified in zip(memfds, original, (receipt.core, receipt.content), strict=True):
            assert verified.backing.sealed is True
            info = os.fstat(fd)
            assert verified.backing.object_id.endswith(f':{info.st_dev:x}:{info.st_ino:x}')
            assert info.st_size == verified.backing.size == len(raw)
            assert os.get_inheritable(fd) is False
            assert stat.S_IMODE(info.st_mode) & 0o111 == 0
            for operation, args in (
                (os.pwrite, (b'x', 0)),
                (os.ftruncate, (1,)),
                (os.ftruncate, (len(raw) + 1,)),
                (os.fchmod, (0o700,)),
            ):
                with pytest.raises(OSError) as denied:
                    operation(fd, *args)
                assert denied.value.errno == errno.EPERM

        core.write_bytes(b'Changed disposable source')
        edition.unlink()
        for fd, raw in zip(memfds, original, strict=True):
            assert os.pread(fd, len(raw), 0) == raw

    _assert_closed(memfds, 2)


@pytest.mark.parametrize('which', ['core', 'content'])
def test_substituted_source_bytes_fail_plan_verification(fixture_files, memfds, which):
    plan, core, edition = fixture_files
    source = core if which == 'core' else edition
    source.write_bytes(b'x' * source.stat().st_size)
    with pytest.raises(ValueError, match=f'Staged {which} SHA-256 does not match'):
        with _stage(plan, core, edition):
            pytest.fail('Substituted bytes passed staging')
    _assert_closed(memfds, 2)


@pytest.mark.parametrize('link_location', ['leaf', 'parent'])
def test_symlinks_are_rejected(fixture_files, memfds, tmp_path, link_location):
    plan, core, edition = fixture_files
    if link_location == 'leaf':
        linked_core = tmp_path / 'linked.so'
        linked_core.symlink_to(core)
        error = ValueError
    else:
        linked_dir = tmp_path / 'linked-dir'
        linked_dir.symlink_to(tmp_path, target_is_directory=True)
        linked_core = linked_dir / core.name
        error = OSError

    with pytest.raises(error):
        with _stage(plan, linked_core, edition):
            pytest.fail('Symlink passed staging')
    _assert_closed(memfds, 0)


def test_nonregular_second_source_is_rejected_and_first_object_closed(fixture_files, memfds):
    plan, core, edition = fixture_files
    edition.unlink()
    os.mkfifo(edition)

    with pytest.raises(ValueError, match='must be a regular file'):
        with _stage(plan, core, edition):
            pytest.fail('FIFO passed staging')
    _assert_closed(memfds, 1)


def test_size_cap_applies_before_creating_backing(fixture_files, memfds):
    plan, core, edition = fixture_files
    backend = LinuxStagingBackend(core_file=str(core), edition_file=str(edition))
    with backend.open_run(plan.request.run_id, plan.sha256) as run:
        with pytest.raises(ValueError, match='size is outside'):
            run.stage(str(core), plan.request.core_path, limit=core.stat().st_size - 1)
    _assert_closed(memfds, 0)


def test_source_changed_during_copy_closes_partial_object(fixture_files, memfds, monkeypatch):
    plan, core, edition = fixture_files
    real_pread = os.pread
    source_ino = core.stat().st_ino
    changed = False

    def change_after_read(fd, length, offset):
        nonlocal changed
        raw = real_pread(fd, length, offset)
        if not changed and os.fstat(fd).st_ino == source_ino:
            # Preserve size so the stable identity check must detect the edit.
            with core.open('r+b') as source:
                source.write(b'x')
            changed = True
        return raw

    monkeypatch.setattr(os, 'pread', change_after_read)
    with pytest.raises(ValueError, match='source changed during copying'):
        with _stage(plan, core, edition):
            pytest.fail('Source mutation passed staging')
    assert changed
    _assert_closed(memfds, 1)


def test_paths_and_object_ids_belong_to_their_own_scope(fixture_files, memfds, tmp_path):
    plan, core, edition = fixture_files
    backend = LinuxStagingBackend(core_file=str(core), edition_file=str(edition))
    other = tmp_path / 'other.so'
    other.write_bytes(core.read_bytes())

    with backend.open_run(plan.request.run_id, plan.sha256) as first:
        with pytest.raises(ValueError, match='outside the approved'):
            first.stage(str(other), plan.request.core_path, limit=core.stat().st_size)
        record = first.stage(str(core), plan.request.core_path, limit=core.stat().st_size)
        with pytest.raises(ValueError, match='duplicate'):
            first.stage(str(core), plan.request.core_path, limit=core.stat().st_size)
        with pytest.raises(ValueError, match='read bounds'):
            first.read_at(record.object_id, 0, 65537)
        assert first.observe(record.worker_path) == record

    with pytest.raises(RuntimeError, match='run is closed'):
        first.observe(record.worker_path)
    with pytest.raises(RuntimeError, match='run is closed'):
        first.read_at(record.object_id, 0, 1)

    with backend.open_run(plan.request.run_id, plan.sha256) as second:
        fresh = second.stage(str(core), plan.request.core_path, limit=core.stat().st_size)
        assert fresh.object_id != record.object_id
        with pytest.raises(ValueError, match='Unknown D1 backing object'):
            second.read_at(record.object_id, 0, 1)
    _assert_closed(memfds, 2)


def test_unavailable_kernel_feature_stops_after_one_attempt(fixture_files, monkeypatch):
    plan, core, edition = fixture_files
    attempts = []

    def unavailable(name, flags):
        attempts.append((name, flags))
        raise OSError(errno.EINVAL, 'Fixture kernel rejects memfd flags')

    monkeypatch.setattr(os, 'memfd_create', unavailable)
    with pytest.raises(OSError, match='kernel rejects memfd flags'):
        with _stage(plan, core, edition):
            pytest.fail('Unavailable seals passed staging')
    assert len(attempts) == 1
