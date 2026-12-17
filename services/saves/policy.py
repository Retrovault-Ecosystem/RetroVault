"""Explicit RetroArch edition isolation; absence preserves existing save routing."""
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import stat

from config.paths import data_home
from services.retroarch.core_identity import canonical_libretro_core_identity
from services import file_guard as guard
from .recovery import METADATA_LIMIT, decode_metadata, encode_metadata


def reserve_saves(folder):
    """Keep the lock on this opened directory for the owned session's lifetime."""
    fcntl.flock(folder.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def check():
        folder.check()
        for name in os.listdir(folder.fd):
            info = folder.info(name)
            if info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise guard.Changed(f'Unsafe or changed save entry in {folder.path}: {name}')
        folder.check()

    return check


class SavePolicy:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else data_home() / 'retrovault/saves/retroarch'

    def directory(self, local_file_id, core):
        if not isinstance(local_file_id, str) or not local_file_id.strip():
            raise ValueError('Isolated saves require a registered physical edition.')
        identity = canonical_libretro_core_identity(core)
        key = hashlib.sha256((identity + '\0' + local_file_id).encode()).hexdigest()
        return self.root / key

    def _manifest(self, local_file_id, core, rom):
        rom = Path(rom)
        if rom.suffix.lower() not in ('.nes', '.sfc', '.smc', '.md', '.gen', '.bin', '.sms'):
            raise ValueError('This save-isolation slice requires a loose cartridge file.')
        if any(char in str(rom) for char in '\n\r"'):
            raise ValueError('Unsupported character in save content path.')
        return {'version': 1, 'local_file_id': local_file_id,
                'core': canonical_libretro_core_identity(core), 'filename': rom.name}

    @staticmethod
    def _folders(stack, parent, *, create=False, reserve=False):
        try:
            folders = [stack.enter_context(parent.child(name, create=create)) for name in ('sram', 'states')]
        except (FileNotFoundError, guard.Changed) as error:
            raise ValueError('Isolated save directory is missing or is a symbolic link.') from error

        checks = [reserve_saves(folder) for folder in folders] if reserve else []

        def verify():
            for check in checks:
                check()
            for folder in folders:
                folder.check()
                if create and os.listdir(folder.fd):
                    raise ValueError('Unregistered save storage is not empty; inspect before enabling.')

        verify()
        return verify

    @staticmethod
    def _enabled(parent, info, expected):
        manifest = decode_metadata(parent.read('policy.json', METADATA_LIMIT, expected=info))
        enabled = manifest.pop('enabled', True)
        if not isinstance(enabled, bool) or manifest != expected:
            raise ValueError('The isolated save filename or identity changed; inspect recovery before launching.')
        return enabled

    @staticmethod
    def _route(root):
        return {'savefile_directory': str(root / 'sram'),
                'savestate_directory': str(root / 'states'),
                'savefiles_in_content_dir': 'false', 'savestates_in_content_dir': 'false',
                'sort_savefiles_enable': 'false', 'sort_savestates_enable': 'false',
                'sort_savefiles_by_content_enable': 'false', 'sort_savestates_by_content_enable': 'false'}

    def settings(self, local_file_id, core, rom):
        with self._selection(local_file_id, core, rom, reserve=False) as (values, _):
            return values

    def for_launch(self, local_file_id, core, rom):
        return self._selection(local_file_id, core, rom, reserve=True)

    @contextmanager
    def _selection(self, local_file_id, core, rom, *, reserve):
        def unchanged_default():
            if local_file_id and self.settings(local_file_id, core, rom):
                raise guard.Changed('Save routing changed before launch')

        if not local_file_id:
            yield {}, unchanged_default
            return
        root = self.directory(local_file_id, core)
        with ExitStack() as stack:
            try:
                parent = stack.enter_context(guard.directory(root, lock=fcntl.LOCK_SH))
            except FileNotFoundError:
                yield {}, unchanged_default
                return
            current = parent.info('policy.json')
            enabled = current is not None and self._enabled(parent, current, self._manifest(local_file_id, core, rom))
            verify = self._folders(stack, parent, reserve=reserve) if enabled else None

            def check():
                if verify:
                    verify()
                parent.check()
                parent.verify('policy.json', current)

            check()
            yield self._route(root) if enabled else {}, check

    def enable(self, session, local_file_id, core, rom):
        """Caller confirms starting separate storage. No legacy save is copied."""
        with session.idle_file_access(), ExitStack() as stack:
            root = self.directory(local_file_id, core)
            manifest = self._manifest(local_file_id, core, rom)
            parent = stack.enter_context(guard.directory(root, create=True, lock=fcntl.LOCK_EX))
            current = parent.info('policy.json')
            enabled = current is not None and self._enabled(parent, current, manifest)
            if current is not None:
                manifest['enabled'] = True
            data = encode_metadata(manifest)
            verify = self._folders(stack, parent, create=current is None)
            if not enabled:
                current = parent.write('policy.json', data, expected=current, check=verify)
            parent.verify('policy.json', current)
            return self._route(root)

    def disable(self, session, local_file_id, core, rom):
        """Return routing to RetroArch without deleting or moving either save set."""
        with session.idle_file_access(), ExitStack() as stack:
            root = self.directory(local_file_id, core)
            try:
                parent = stack.enter_context(guard.directory(root, lock=fcntl.LOCK_EX))
            except FileNotFoundError:
                return
            current = parent.info('policy.json')
            if current is None:
                return
            manifest = self._manifest(local_file_id, core, rom)
            if self._enabled(parent, current, manifest):
                verify = self._folders(stack, parent)
                data = encode_metadata({**manifest, 'enabled': False})
                parent.write('policy.json', data, expected=current, check=verify)
