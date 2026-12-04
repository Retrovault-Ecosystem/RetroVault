from contextlib import contextmanager, suppress
import errno
import fcntl
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from services.libretro_runtime.core_acquisition import (
    CorePublicationError, MAX_CORE_BYTES, PinnedCoreArtifact, install_core, installed_core_matches,
)


NAME = 'fceumm_libretro.so'
DATA = b'fixture core bytes'


def artifact(data=DATA):
    return PinnedCoreArtifact(NAME, len(data), sha256(data).hexdigest())


class AcquisitionTests(unittest.TestCase):

    def test_verification_failure_remains_primary_if_temp_cleanup_fails(self):
        @contextmanager
        def transfer(_):
            yield BytesIO(b'x' * len(DATA))

        with patch('services.libretro_runtime.core_acquisition.os.unlink',
                   side_effect=OSError(errno.EIO, 'temporary cleanup failure')):
            with self.assertRaisesRegex(ValueError, 'pinned SHA-256') as refusal:
                install_core(self.directory, artifact(), open_transfer=transfer)
        self.assertIn('Could not remove the temporary core', refusal.exception.__notes__[0])
        self.assertFalse((self.directory / NAME).exists())

    def setUp(self):
        working = tempfile.TemporaryDirectory()
        self.addCleanup(working.cleanup)
        self.root = Path(working.name)
        self.directory = self.root / 'cores'
        self.directory.mkdir()
        self.target = self.directory / NAME

    def test_installed_core_lookup_reads_only_the_pinned_entry(self):
        self.assertFalse(installed_core_matches(self.directory, artifact()))
        self.assertEqual(list(self.directory.iterdir()), [])
        self.target.write_bytes(DATA)
        modtime = self.target.stat().st_mtime_ns
        self.assertTrue(installed_core_matches(self.directory, artifact()))
        self.assertEqual(self.target.stat().st_mtime_ns, modtime)
        self.assertEqual(list(self.directory.iterdir()), [self.target])

    def test_installed_core_lookup_preserves_a_mismatched_binary(self):
        altered = b'x' * len(DATA)
        self.target.write_bytes(altered)
        with self.assertRaisesRegex(ValueError, 'pinned SHA-256'):
            installed_core_matches(self.directory, artifact())
        self.assertEqual(self.target.read_bytes(), altered)
        with self.assertRaisesRegex(ValueError, 'pinned size'):
            installed_core_matches(self.directory, artifact(b'short'))

    def test_installed_core_lookup_refuses_symlinks_and_special_files(self):
        alternate = self.root / 'alternate'
        alternate.write_bytes(DATA)
        self.target.symlink_to(alternate)
        with self.assertRaisesRegex(ValueError, 'unsafe metadata'):
            installed_core_matches(self.directory, artifact())
        self.assertTrue(self.target.is_symlink())
        self.target.unlink()
        os.mkfifo(self.target)
        with self.assertRaisesRegex(ValueError, 'unsafe metadata'):
            installed_core_matches(self.directory, artifact())

    def test_installed_core_lookup_refuses_a_replaced_entry(self):
        from services.libretro_runtime import core_acquisition

        self.target.write_bytes(DATA)
        alternate = self.directory / 'alternate'
        alternate.write_bytes(DATA)
        verify = core_acquisition._verify_bytes

        def replace_entry(*args):
            verify(*args)
            alternate.replace(self.target)

        with patch.object(core_acquisition, '_verify_bytes', side_effect=replace_entry):
            with self.assertRaisesRegex(ValueError, 'changed during verification'):
                installed_core_matches(self.directory, artifact())

    def test_pinned_metadata_rejects_unsafe_or_unbounded_values(self):
        pin = artifact()
        for name in ('../' + NAME, '/' + NAME, 'other/' + NAME, 'other\\' + NAME,
                     '.' + NAME, NAME + '.zip', NAME + '\0', 'core with spaces_libretro.so'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                PinnedCoreArtifact(name, pin.size, pin.sha256)
        for size in (0, -1, True, MAX_CORE_BYTES + 1, '18'):
            with self.subTest(size=size), self.assertRaises(ValueError):
                PinnedCoreArtifact(NAME, size, pin.sha256)
        for checksum in ('x' * 64, pin.sha256.upper(), pin.sha256[:-1]):
            with self.subTest(checksum=checksum), self.assertRaises(ValueError):
                PinnedCoreArtifact(NAME, pin.size, checksum)

    def test_explicit_install_streams_multi_chunk_exactly(self):
        data = b'x' * 150_000
        pin = artifact(data)
        opens = []
        reads = []

        class Input(BytesIO):
            def read(self, limit):
                reads.append(limit)
                return super().read(limit)

        @contextmanager
        def transfer(selected):
            opens.append(selected)
            self.assertFalse(self.target.exists())
            self.assertEqual(list(self.directory.glob('*.so')), [])
            with Input(data) as response:
                yield response

        self.assertEqual(opens, [])
        install_core(self.directory, pin, open_transfer=transfer)
        self.assertEqual(opens, [pin])
        self.assertEqual(reads, [65_536, 65_536, 18_928, 1])
        self.assertEqual(self.target.read_bytes(), data)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertEqual(list(self.directory.iterdir()), [self.target])

    def test_short_reads_are_consumed_until_exact_size(self):
        class ShortReads(BytesIO):
            def read(self, limit):
                return super().read(min(limit, 3))

        install_core(self.directory, artifact(), open_transfer=lambda _: ShortReads(DATA))
        self.assertEqual(self.target.read_bytes(), DATA)

    def test_rejects_short_trailing_and_digest_mismatch_with_cleanup(self):
        for response in (DATA[:-1], DATA + b'!', b'?' + DATA[1:]):
            with self.subTest(response=response), self.assertRaises(ValueError):
                install_core(self.directory, artifact(), open_transfer=lambda _: BytesIO(response))
            self.assertEqual(list(self.directory.iterdir()), [])

    def test_rejects_invalid_and_oversized_read_interface(self):
        for block in (None, bytearray(DATA), DATA + b'!'):
            with self.subTest(block=block):
                class Invalid(BytesIO):
                    def read(self, limit):
                        return block

                with self.assertRaisesRegex(ValueError, 'invalid or oversized'):
                    install_core(self.directory, artifact(), open_transfer=lambda _: Invalid())
                self.assertEqual(list(self.directory.iterdir()), [])

    def test_existing_file_is_preserved_without_opening_transfer(self):
        self.target.write_bytes(b'prior installed core')
        with self.assertRaises(FileExistsError):
            install_core(self.directory, artifact(), open_transfer=self.unexpected_transfer)
        self.assertEqual(self.target.read_bytes(), b'prior installed core')

    def test_existing_dangling_symlink_is_preserved(self):
        self.target.symlink_to(self.root / 'missing')
        with self.assertRaises(FileExistsError):
            install_core(self.directory, artifact(), open_transfer=self.unexpected_transfer)
        self.assertTrue(self.target.is_symlink())

    def test_concurrent_publication_is_preserved(self):
        @contextmanager
        def transfer(_):
            with BytesIO(DATA) as response:
                yield response
            self.target.write_bytes(b'installed by another actor')

        with self.assertRaises(FileExistsError):
            install_core(self.directory, artifact(), open_transfer=transfer)
        self.assertEqual(self.target.read_bytes(), b'installed by another actor')
        self.assertEqual(list(self.directory.iterdir()), [self.target])

    def test_transport_open_read_and_close_failures_clean_up(self):
        def open_failure(_):
            raise OSError('transport open failed')

        class ReadFailure(BytesIO):
            def read(self, limit):
                raise OSError('transport read failed')

        @contextmanager
        def close_failure(_):
            with BytesIO(DATA) as response:
                yield response
            raise OSError('transport close failed')

        for action in (open_failure, lambda _: ReadFailure(), close_failure):
            with self.subTest(action=action), self.assertRaises(OSError):
                install_core(self.directory, artifact(), open_transfer=action)
            self.assertEqual(list(self.directory.iterdir()), [])

    def test_suppressed_verification_failure_still_refuses_publication(self):
        @contextmanager
        def transfer(_):
            with suppress(ValueError), BytesIO(DATA[:-1]) as response:
                yield response

        with self.assertRaisesRegex(ValueError, 'suppressed'):
            install_core(self.directory, artifact(), open_transfer=transfer)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_failed_link_removes_temporary(self):
        with patch('services.libretro_runtime.core_acquisition.os.link', side_effect=PermissionError('link refused')):
            with self.assertRaisesRegex(PermissionError, 'link refused'):
                install_core(self.directory, artifact(), open_transfer=lambda _: BytesIO(DATA))
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_syncs_file_before_publication_and_read_only_directory_after_unlink(self):
        seen = []
        real_fsync = os.fsync

        def observe(fd):
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode):
                seen.append('directory')
                flags = fcntl.fcntl(fd, fcntl.F_GETFL)
                self.assertEqual(flags & os.O_ACCMODE, os.O_RDONLY)
                self.assertFalse(flags & os.O_PATH)
                self.assertTrue(os.path.samestat(info, self.directory.stat()))
                self.assertEqual(list(self.directory.iterdir()), [self.target])
                self.assertEqual(self.target.read_bytes(), DATA)
            else:
                seen.append('file')
                self.assertTrue(stat.S_ISREG(info.st_mode))
                self.assertEqual(info.st_size, len(DATA))
                self.assertFalse(self.target.exists())
            real_fsync(fd)

        with patch('services.libretro_runtime.core_acquisition.os.fsync', side_effect=observe):
            install_core(self.directory, artifact(), open_transfer=lambda _: BytesIO(DATA))
        self.assertEqual(seen, ['file', 'directory'])

    def test_file_sync_failure_prevents_publication_and_cleans_up(self):
        failure = OSError(errno.EIO, 'file sync failed')
        with patch('services.libretro_runtime.core_acquisition.os.fsync', side_effect=failure):
            with self.assertRaises(OSError) as caught:
                install_core(self.directory, artifact(), open_transfer=lambda _: BytesIO(DATA))
        self.assertIs(caught.exception, failure)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_directory_sync_failure_retains_verified_publication(self):
        failure = OSError(errno.EIO, 'directory sync failed')
        real_fsync = os.fsync

        def flush(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise failure
            real_fsync(fd)

        with patch('services.libretro_runtime.core_acquisition.os.fsync', side_effect=flush):
            with self.assertRaises(CorePublicationError) as caught:
                install_core(self.directory, artifact(), open_transfer=lambda _: BytesIO(DATA))
        self.assertTrue(caught.exception.published)
        self.assertIs(caught.exception.__cause__, failure)
        self.assertEqual(caught.exception.filename, NAME)
        self.assertEqual(self.target.read_bytes(), DATA)
        self.assertEqual(list(self.directory.iterdir()), [self.target])
        with self.assertRaises(FileExistsError):
            install_core(self.directory, artifact(), open_transfer=self.unexpected_transfer)

    def test_refuses_symlink_directory_and_ancestor_before_fetch(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.directory, target_is_directory=True)
        root_alias = self.root / 'root-alias'
        root_alias.symlink_to(self.root, target_is_directory=True)
        for destination in (alias, root_alias / 'cores'):
            with self.subTest(destination=destination), self.assertRaises(OSError):
                install_core(destination, artifact(), open_transfer=self.unexpected_transfer)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_refuses_other_writers_before_fetch(self):
        self.directory.chmod(0o777)
        with self.assertRaises(PermissionError):
            install_core(self.directory, artifact(), open_transfer=self.unexpected_transfer)
        self.assertEqual(list(self.directory.iterdir()), [])

    def unexpected_transfer(self, _):
        self.fail('The transfer should only open for an eligible explicit install')


if __name__ == '__main__':
    unittest.main()
