from dataclasses import replace
import errno
import fcntl
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from services.libretro_runtime import save_storage
from services.libretro_runtime.launch_boundary import LaunchPlan
from services.libretro_runtime.models import LaunchRequest
from services.libretro_runtime.save_storage import (
    DirectSaveBinding, DirectSaveStore, SaveIntegrityError, SavePublicationUncertain,
)


BINDING = DirectSaveBinding('local-file:edition', '1' * 64, '2' * 64, '3' * 64)


class DirectSaveStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name)
        self.root = self.parent / 'direct'
        self.root.mkdir(mode=0o700)
        self.store = DirectSaveStore(self.root)

    def save_path(self):
        path, = self.root.glob('*/sram.bin')
        return path

    def test_plan_binding_survives_run_changes_but_tracks_worker_and_runtime(self):
        request = LaunchRequest(
            run_id='save-fixture', core_path='/d1/core/fceumm_libretro.so', core_sha256='a' * 64,
            content_path='/d1/content/fixture.nes', content_sha256='b' * 64,
            system_directory='/d1/system', save_directory='/d1/save',
            build_manifest_sha256='c' * 64,
        )
        plan = LaunchPlan(request, 'd' * 64, 'e' * 64, request.content_sha256, 'f' * 64)
        binding = DirectSaveBinding.from_plan(BINDING.edition_id, plan)
        next_plan = replace(plan, request=replace(request, run_id='another-fixture'),
                            admission_receipt_sha256='9' * 64)
        self.assertEqual(binding, DirectSaveBinding.from_plan(BINDING.edition_id, next_plan))
        self.assertEqual((binding.content_sha256, binding.core_sha256), ('b' * 64, 'a' * 64))
        for field in ('runtime_tree_sha256', 'worker_source_sha256'):
            changed = DirectSaveBinding.from_plan(BINDING.edition_id, replace(plan, **{field: '9' * 64}))
            self.assertNotEqual(changed.runtime_sha256, binding.runtime_sha256)
        with self.assertRaisesRegex(ValueError, 'staged content differ'):
            DirectSaveBinding.from_plan(BINDING.edition_id, replace(plan, library_content_sha256='9' * 64))

    def test_missing_read_does_not_create_entries_and_slots_round_trip(self):
        self.assertIsNone(self.store.load(BINDING, 'sram'))
        self.assertEqual(list(self.root.iterdir()), [])
        self.store.store(BINDING, 'sram', b'first SRAM')
        self.store.store(BINDING, 'state', b'initial state', slot=0)
        self.store.store(BINDING, 'state', b'later state', slot=99)
        self.assertEqual(self.store.load(BINDING, 'sram'), b'first SRAM')
        self.assertEqual(self.store.load(BINDING, 'state', slot=0), b'initial state')
        self.assertEqual(self.store.load(BINDING, 'state', slot=99), b'later state')
        self.assertIsNone(self.store.load(BINDING, 'state', slot=1))
        target = self.save_path()
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)

    def test_each_identity_change_uses_a_separate_entry(self):
        self.store.store(BINDING, 'sram', b'original bytes')
        for field in ('edition_id', 'core_sha256', 'content_sha256', 'runtime_sha256'):
            with self.subTest(field=field):
                changed = replace(BINDING, **{field: '4' * 64})
                self.assertIsNone(self.store.load(changed, 'sram'))
                self.store.store(changed, 'sram', field.encode())
                self.assertEqual(self.store.load(changed, 'sram'), field.encode())
        self.assertEqual(self.store.load(BINDING, 'sram'), b'original bytes')
        self.assertEqual(len(list(self.root.iterdir())), 5)

    def test_copied_record_cannot_substitute_another_slot_or_edition(self):
        self.store.store(BINDING, 'sram', b'edition SRAM')
        self.store.store(BINDING, 'state', b'first state', slot=5)
        self.store.store(BINDING, 'state', b'second state', slot=6)
        directory = self.save_path().parent
        victim, source = directory / 'state-5.bin', directory / 'state-6.bin'
        victim.write_bytes(source.read_bytes())
        with self.assertRaisesRegex(SaveIntegrityError, 'identity'):
            self.store.load(BINDING, 'state', slot=5)

        original = self.save_path().read_bytes()
        other = replace(BINDING, edition_id='different edition')
        self.store.store(other, 'sram', b'other SRAM')
        other_path, = (path for path in self.root.glob('*/sram.bin') if path.parent != directory)
        other_path.write_bytes(original)
        with self.assertRaisesRegex(SaveIntegrityError, 'identity'):
            self.store.load(other, 'sram')
        with self.assertRaisesRegex(SaveIntegrityError, 'identity'):
            self.store.store(other, 'sram', b'would overwrite')
        self.assertEqual(other_path.read_bytes(), original)

    def test_payload_and_slot_bounds_are_enforced_without_publication(self):
        for kind, slot in (('cartridge', None), ('sram', 0), ('state', None), ('state', True),
                           ('state', -1), ('state', 100), ('state', '5')):
            with self.subTest(kind=kind, slot=slot), self.assertRaises(ValueError):
                self.store.store(BINDING, kind, b'bytes', slot=slot)
        for payload in (b'', bytearray(b'data'), memoryview(b'data')):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.store.store(BINDING, 'sram', payload)
        with patch.object(save_storage, 'MAX_SRAM_BYTES', 4):
            with self.assertRaisesRegex(ValueError, 'size bound'):
                self.store.store(BINDING, 'sram', b'12345')
        self.assertEqual(list(self.root.iterdir()), [])

    def test_binding_validation_rejects_unregistered_ids_and_unpinned_artifacts(self):
        for value in (None, '', '  ', 'a\0b', '1' * 257):
            with self.subTest(edition=value), self.assertRaises(ValueError):
                replace(BINDING, edition_id=value)
        for value in (True, 'A' * 64, 'x' * 64, '1' * 63):
            with self.subTest(digest=value), self.assertRaises(ValueError):
                replace(BINDING, core_sha256=value)

    def test_root_path_and_ancestor_are_checked_before_any_mutation(self):
        for root in ('relative', '/', self.root / '..' / 'direct'):
            with self.subTest(root=root), self.assertRaises(ValueError):
                DirectSaveStore(root)
        unsafe_parent = self.parent / 'writable-parent'
        unsafe_parent.mkdir()
        unsafe_parent.chmod(0o777)
        real_root = unsafe_parent / 'private'
        real_root.mkdir(mode=0o700)
        with self.assertRaisesRegex(PermissionError, 'untrusted ancestor'):
            DirectSaveStore(real_root).store(BINDING, 'sram', b'refuse')
        self.assertEqual(list(real_root.iterdir()), [])
        linked = self.parent / 'linked'
        linked.symlink_to(self.parent, target_is_directory=True)
        with self.assertRaises(OSError):
            DirectSaveStore(linked / self.root.name).store(BINDING, 'sram', b'refuse')
        self.root.chmod(0o750)
        with self.assertRaisesRegex(PermissionError, 'private'):
            self.store.store(BINDING, 'sram', b'refuse')
        self.assertEqual(list(self.root.iterdir()), [])

    def test_edition_requires_private_owner(self):
        self.store.store(BINDING, 'sram', b'working save')
        target = self.save_path()
        target.parent.chmod(0o750)
        with self.assertRaises(PermissionError):
            self.store.load(BINDING, 'sram')
        target.parent.chmod(0o700)
        with patch.object(save_storage.os, 'geteuid', return_value=os.geteuid() + 1):
            with self.assertRaises(PermissionError):
                self.store.store(BINDING, 'sram', b'refuse')
        self.assertEqual(self.store.load(BINDING, 'sram'), b'working save')

    def test_symlink_hardlink_and_fifo_entries_are_preserved(self):
        self.store.store(BINDING, 'sram', b'first SRAM')
        target = self.save_path()
        outside = self.parent / 'legacy.srm'
        outside.write_bytes(b'legacy bytes stay')
        outside.chmod(0o600)
        makers = (lambda: target.symlink_to(outside), lambda: os.link(outside, target),
                  lambda: os.mkfifo(target, 0o600))
        for make in makers:
            with self.subTest(make=make):
                target.unlink()
                make()
                before = target.lstat()
                with self.assertRaisesRegex(SaveIntegrityError, 'single-link regular'):
                    self.store.store(BINDING, 'sram', b'refuse')
                self.assertEqual(target.lstat(), before)
                self.assertEqual(outside.read_bytes(), b'legacy bytes stay')

    def test_truncation_oversize_and_payload_corruption_fail_closed(self):
        self.store.store(BINDING, 'sram', b'known contents')
        path = self.save_path()
        record = path.read_bytes()
        for damaged in (record[:3], record[:-1], record[:-1] + b'?', record + b'?'):
            with self.subTest(damaged=damaged):
                path.write_bytes(damaged)
                with self.assertRaises(SaveIntegrityError):
                    self.store.load(BINDING, 'sram')
                self.assertEqual(path.read_bytes(), damaged)
        with patch.object(save_storage, 'MAX_SRAM_BYTES', 4):
            with self.assertRaisesRegex(SaveIntegrityError, 'size'):
                self.store.load(BINDING, 'sram')

    def test_prepublication_failures_preserve_previous_bytes(self):
        self.store.store(BINDING, 'sram', b'prior SRAM')
        target = self.save_path()
        previous = target.read_bytes()
        for step in ('fchmod', 'fsync', 'rename'):
            with self.subTest(step=step):
                owner = save_storage.guard if step == 'rename' else save_storage.os
                with patch.object(owner, step, side_effect=OSError(errno.ENOSPC, step)):
                    with self.assertRaises(OSError) as failure:
                        self.store.store(BINDING, 'sram', b'next SRAM')
                self.assertEqual(failure.exception.errno, errno.ENOSPC)
                self.assertNotIsInstance(failure.exception, SavePublicationUncertain)
                self.assertEqual(target.read_bytes(), previous)
                self.assertEqual(list(target.parent.iterdir()), [target])

    def test_new_file_keeps_private_owner_access_under_restrictive_umask(self):
        self.store.store(BINDING, 'sram', b'prior SRAM')
        previous_mask = os.umask(0o777)
        try:
            self.store.store(BINDING, 'sram', b'replacement SRAM')
        finally:
            os.umask(previous_mask)
        self.assertEqual(stat.S_IMODE(self.save_path().stat().st_mode), 0o600)
        self.assertEqual(self.store.load(BINDING, 'sram'), b'replacement SRAM')

    def test_cleanup_failure_preserves_primary_error_and_previous_record(self):
        self.store.store(BINDING, 'sram', b'prior SRAM')
        target = self.save_path()
        with (
            patch.object(save_storage.os, 'fsync', side_effect=OSError(errno.ENOSPC, 'primary sync')),
            patch.object(save_storage.os, 'unlink', side_effect=OSError(errno.EIO, 'cleanup unlink')),
        ):
            with self.assertRaisesRegex(OSError, 'primary sync') as failure:
                self.store.store(BINDING, 'sram', b'candidate SRAM')
        self.assertIn('cleanup unlink', failure.exception.__notes__[0])
        self.assertEqual(len(list(target.parent.glob('*.partial'))), 1)
        self.assertEqual(self.store.load(BINDING, 'sram'), b'prior SRAM')

    def test_directory_sync_failure_retains_visible_replacement(self):
        self.store.store(BINDING, 'sram', b'prior SRAM')
        target = self.save_path()
        original_fsync = os.fsync
        for failed_dir in (target.parent, self.root):
            with self.subTest(failed_dir=failed_dir):
                failed_inode = failed_dir.stat().st_ino

                def sync(fd):
                    if os.fstat(fd).st_ino == failed_inode:
                        raise OSError(errno.EIO, 'directory sync failed')
                    original_fsync(fd)

                payload = failed_dir.name.encode()
                with patch.object(save_storage.os, 'fsync', side_effect=sync):
                    with self.assertRaises(SavePublicationUncertain) as failure:
                        self.store.store(BINDING, 'sram', payload)
                self.assertTrue(failure.exception.published)
                self.assertEqual(self.store.load(BINDING, 'sram'), payload)
                self.assertEqual(list(target.parent.iterdir()), [target])

    def test_sync_order_and_stale_temporaries(self):
        self.store.store(BINDING, 'sram', b'prior SRAM')
        target = self.save_path()
        stale = target.parent / '.save-crashed.partial'
        stale.write_bytes(b'partial from earlier interruption')
        events = []
        original_fsync, original_rename = os.fsync, save_storage.guard.rename

        def sync(fd):
            info = os.fstat(fd)
            events.append(('sync', info.st_ino))
            original_fsync(fd)

        def publish(src_fd, source, dst_fd, destination, flags):
            self.assertEqual(flags, save_storage.guard.EXCHANGE)
            self.assertEqual(src_fd, dst_fd)
            events.append(('replace', destination))
            original_rename(src_fd, source, dst_fd, destination, flags)

        with (
            patch.object(save_storage.os, 'fsync', side_effect=sync),
            patch.object(save_storage.guard, 'rename', side_effect=publish),
        ):
            self.store.store(BINDING, 'sram', b'new SRAM')
        self.assertEqual(events, [('sync', target.stat().st_ino), ('replace', target.name),
                                 ('sync', target.parent.stat().st_ino), ('sync', self.root.stat().st_ino)])
        self.assertEqual(self.store.load(BINDING, 'sram'), b'new SRAM')
        self.assertEqual(stale.read_bytes(), b'partial from earlier interruption')

    def test_concurrent_writer_holds_exclusive_lock(self):
        self.store.store(BINDING, 'sram', b'prior SRAM')
        target = self.save_path()
        held = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.store.load(BINDING, 'sram')
            with self.assertRaises(BlockingIOError):
                self.store.store(BINDING, 'sram', b'competing write')
        finally:
            os.close(held)
        self.assertEqual(self.store.load(BINDING, 'sram'), b'prior SRAM')
        self.assertEqual(list(target.parent.iterdir()), [target])
