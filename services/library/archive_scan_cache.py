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
