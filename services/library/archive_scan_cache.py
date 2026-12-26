"""Disposable archive classification cache; never used to validate launches."""
import json
import os
import stat
import tempfile
from pathlib import Path

from config.paths import cache_home
from services.retroarch.archive_runtime import ArchiveRuntime


class ArchiveScanCache:
    VERSION = 1
    MAX_BYTES = 32 * 1024 * 1024

    def __init__(self, path=None):
        cache_root = cache_home()
        self.path = Path(path) if path is not None else cache_root / "retrovault/archive-scan.json"
        self.entries = {}
        self.dirty = False
        try:
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > self.MAX_BYTES:
                return
            with self.path.open('rb') as handle:
                raw = handle.read(info.st_size + 1)
            if len(raw) != info.st_size:
                return
            data = json.loads(raw.decode('utf-8'))
            if (isinstance(data, dict) and type(data.get('version')) is int
                    and data['version'] == self.VERSION and isinstance(data.get('entries'), dict)):
                self.entries = data["entries"]
        except (OSError, ValueError, RecursionError):
            pass

    @staticmethod
    def _signature(path):
        stat = path.stat()
        return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]

    def inspect_members(self, archive, runtime, control):
        """List once for import. Never poison the ordinary cache with a filtered choice."""
        path = Path(archive).resolve()
        before = self._signature(path)
        members = tuple(runtime.playable_members(archive, control=control))
        if self._signature(path) != before:
            raise ValueError('The archive changed while reading its versions.')
        preferred = runtime.preferred_from_members(archive, members)
        if preferred:
            entry = self.entries.get(str(path))
            if (not isinstance(entry, dict) or entry.get('signature') != before
                    or entry.get('member') != preferred):
                self.entries[str(path)] = {'signature': before, 'member': preferred}
                self.dirty = True
        return members, preferred

    def remember_choice(self, archive, allowed, preferred):
        """Store the import hint beside, never in place of, the original preference."""
        entry = self.entries.get(str(Path(archive).resolve()))
        if isinstance(entry, dict) and preferred in allowed:
            hint = {'allowed': list(allowed), 'preferred': preferred}
            if entry.get('import_choice') != hint:
                entry['import_choice'] = hint
                self.dirty = True

    def chosen_member(self, archive, runtime, allowed, control):
        """Avoid starting 7-Zip for every filtered archive on every Library refresh."""
        path = Path(archive).resolve()
        entry = self.entries.get(str(path))
        if isinstance(entry, dict) and entry.get('signature') == self._signature(path):
            hint = entry.get('import_choice')
            if isinstance(hint, dict) and hint.get('allowed') == list(allowed):
                name = hint.get('preferred')
                if ArchiveRuntime.playable_name(name) and name in allowed:
                    return name
        members, _ = self.inspect_members(archive, runtime, control)
        permitted = set(allowed)
        available = [m for m in members if m in permitted]
        if not available:
            return None
        preferred = runtime.preferred_from_members(archive, available)
        self.remember_choice(archive, allowed, preferred)
        return preferred

    def preferred_member(self, archive, runtime, *, control=None):
        path = Path(archive).expanduser().resolve()
        try:
            signature = self._signature(path)
        except OSError:
            return runtime.preferred_member(archive, **({"control": control} if control is not None else {}))
        key = str(path)
        entry = self.entries.get(key)
        if (isinstance(entry, dict) and entry.get("signature") == signature
                and ArchiveRuntime.playable_name(entry.get('member'))):
            return entry["member"]
        member = runtime.preferred_member(archive, **({"control": control} if control is not None else {}))
        # Missing tools, unreadable archives, or an archive being changed
        # during inspection must be retried, rather than cached as failures.
        try:
            unchanged = self._signature(path) == signature
        except OSError:
            unchanged = False
        if isinstance(member, str) and member and unchanged:
            self.entries[key] = {"signature": signature, "member": member}
            self.dirty = True
        return member

    def genesis_bin(self, archive, member):
        """Do not unpack the same raw cartridge on every Library refresh."""
        from services.emulators.managed_archive import genesis_bin_member

        return self._hint(archive, member, 'genesis_bin_v1', genesis_bin_member)

    def mega_duck_bin(self, archive, member):
        from services.emulators.managed_archive import mega_duck_member

        return self._hint(archive, member, 'mega_duck_bin_v1', mega_duck_member)

    def cartridge_hint(self, archive, member, check, choices):
        """Retain only a valid console hint for the exact inspected member."""
        return self._hint(archive, member, 'cartridge_v1', check, choices=choices)

    def _hint(self, archive, member, key, check, *, choices=None):
        path = Path(archive).expanduser().resolve()
        before = self._signature(path)
        entry = self.entries.get(str(path))
        matched = (isinstance(entry, dict) and entry.get('signature') == before
                   and entry.get('member') == member)
        if matched:
            hint = entry.get(key)
            if choices is None and type(hint) is bool:
                return hint
            if choices and type(hint) is str and hint in choices:
                return hint
        result = check(str(path), member)
        if self._signature(path) != before:
            raise ValueError('The archive changed during identification.')
        if matched:
            entry[key] = result
            self.dirty = True
        return result

    def flush(self):
        if not self.dirty:
            return
        temporary = None
        try:
            if self.path.is_symlink():
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                             dir=self.path.parent, delete=False) as handle:
                temporary = Path(handle.name)
                # Count ASCII bytes without flushing the buffer for each field.
                size = 0
                encoder = json.JSONEncoder(ensure_ascii=True)
                for chunk in encoder.iterencode({"version": self.VERSION, "entries": self.entries}):
                    size += len(chunk)
                    if size > self.MAX_BYTES:
                        return
                    handle.write(chunk)
            os.replace(temporary, self.path)
            self.dirty = False
        except (OSError, RecursionError):
            # Cache availability must never prevent library discovery.
            pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
