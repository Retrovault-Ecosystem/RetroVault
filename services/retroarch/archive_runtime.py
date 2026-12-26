
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import selectors
import shutil
import stat
import subprocess
import tempfile
from time import monotonic
from zlib import crc32

from config.paths import runtime_directory


_MAX_LIST_BYTES = 4 * 1024 * 1024
_MAX_MEMBERS = 8192
_MAX_RECORD_BYTES = 16 * 1024
_MAX_CARTRIDGE = 128 * 1024 * 1024
_MAX_DISC = 16 * 1024**3
_BLOCK = 64 * 1024
_LIST_SECONDS = 30
_EXTRACT_SECONDS = 120


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _regular_opener(name, flags):
    return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


@dataclass(frozen=True)
class _Member:
    size: int
    crc: int | None

    def matches(self, count, checksum):
        return count == self.size and (self.crc is None or checksum == self.crc)

    def cached(self, path):
        """An old, interrupted extraction may have left a nonempty prefix."""
        if path.is_symlink():
            raise ValueError('The archive cache contains a symbolic link.')
        if not path.exists():
            return False
        if not path.is_file():
            raise ValueError('The cached game is not a regular file.')
        if self.crc is None or path.stat().st_size != self.size:
            return False
        with open(path, 'rb', opener=_regular_opener) as handle:
            before = os.fstat(handle.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size != self.size:
                return False
            checksum = count = 0
            while count < self.size:
                block = handle.read(min(_BLOCK, self.size - count))
                if not block:
                    return False
                count += len(block)
                checksum = crc32(block, checksum)
            return self.matches(count, checksum) and _signature(before) == _signature(path.lstat())


def _read_output(process, maximum, write, timeout, control):
    """Bound both streamed bytes and time, including exit after stdout closes."""
    deadline = monotonic() + timeout

    def remaining():
        if control is not None:
            control.check()
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError('Reading the selected archive timed out.')
        return min(left, .1) if control is not None else left

    count = 0
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            if not selector.select(remaining()):
                continue
            chunk = os.read(process.stdout.fileno(), min(_BLOCK, maximum - count + 1))
            if not chunk:
                break
            count += len(chunk)
            if count > maximum:
                raise ValueError('7-Zip exceeded the listing or selected file size.')
            write(chunk)
    while True:
        try:
            status = process.wait(timeout=remaining())
        except subprocess.TimeoutExpired:
            continue
        remaining()
        if status:
            raise ValueError(f'7-Zip could not read this archive (exit {status}).')
        return count


class ArchiveRuntime:
    """
    Resolve launchable content from supported compressed archives.

    The original archive remains the durable RetroVault Library identity.
    Extracted content is transient runtime material stored beneath the
    RetroVault cache.
    """

    ARCHIVE_EXTENSIONS = {
        ".7z",
    }

    PLAYABLE_EXTENSIONS = {
        ".gb",
        ".gbc",
        ".gba", ".nds",
        ".a26",
        ".a52",
        ".lnx",
        ".a78",
        ".ngp",
        ".ngc",
        ".ngpc",
        ".npc",
        ".pce",
        ".sgx",
        ".ws",
        ".wsc",
        ".vb",
        ".vboy",
        ".32x",
        ".sv",
        ".ch8",
        ".sc8",
        ".xo8",
        ".hex",
        ".wasm", ".st", ".com", ".adf", ".uw8", ".vms", ".lutro", ".nx", ".cas", ".pz", ".pzp",
        ".uze",
        ".min", ".myv", ".gtr", ".p8", ".sna", ".p", ".mx1", ".mx2", ".exe", ".prg", ".m5", ".crt", ".sc", ".vec",
        ".car",
        ".cpr",
        ".j64", ".jag",
        ".nes",
        ".unf",
        ".unif",
        ".sfc",
        ".smc",
        ".bin",
        ".gen",
        ".smd",
        ".md",
        ".sms",
        ".sg",
        ".gg",
        ".chd",
        ".iso",
        ".cue",
        ".z64",
        ".n64",
        ".v64",
    }

    def __init__(
        self,
        cache_root=None,
        executable=None,
    ):
        self.cache_root = Path(
            cache_root
            if cache_root is not None
            else (
                runtime_directory("archive-runtime")
            )
        )

        self.executable = (
            executable
            if executable is not None
            else (
                shutil.which("7z")
                or shutil.which("7za")
            )
        )

    def playable_members(self, rom, *, control=None):
        source = (
            Path(rom)
            .expanduser()
            .resolve()
        )

        if (
            source.suffix.lower()
            not in self.ARCHIVE_EXTENSIONS
        ):
            return []

        if not source.is_file():
            return []

        if self.executable is None:
            return []

        members = self._list_members(
            source, **({"control": control} if control is not None else {})
        )

        return self._game_candidates(members)

    def cue_sheet(self, rom, member, *, control=None):
        """Read one bounded text descriptor for import without creating an extracted file."""
        if (not self.executable or not self.playable_name(member)
                or Path(member).suffix.lower() != '.cue'):
            raise ValueError('Expected an archive cue sheet.')
        source = Path(rom).absolute()
        if source.suffix.lower() not in self.ARCHIVE_EXTENSIONS:
            raise ValueError('Expected a 7-Zip archive.')
        original = _signature(source.lstat())
        entry = self._list_members(source, control=control).get(member)
        if not entry or entry.size > 256 << 10:
            raise ValueError('Missing or oversized cue sheet.')
        data = bytearray()
        size = self._stream(source, ['x', '-so', '-i!' + member], entry.size,
                            data.extend, _LIST_SECONDS, control)
        self._check_source(source, original)
        if not entry.matches(size, crc32(data)):
            raise ValueError('The cue sheet changed during import.')
        return bytes(data)

    def preferred_member(self, rom, *, control=None):
        source = (
            Path(rom)
            .expanduser()
            .resolve()
        )

        playable = self.playable_members(
            source, **({"control": control} if control is not None else {})
        )

        if not playable:
            return None

        return self._select_member(
            source,
            playable,
        )

    def resolve(
        self,
        rom,
        member=None,
    ):
        source = (
            Path(rom)
            .expanduser()
            .resolve()
        )

        if (
            source.suffix.lower()
            not in self.ARCHIVE_EXTENSIONS
        ):
            return str(source)

        if not source.is_file():
            raise ValueError(
                f"Archive does not exist: {source}"
            )

        if self.executable is None:
            raise ValueError(
                "7-Zip executable was not found."
            )

        signature = _signature(source.stat())
        members = self._list_members(source)

        playable = self._game_candidates(members)

        if not playable:
            raise ValueError(
                "Archive contains no supported "
                f"ROM content: {source.name}"
            )

        if member:
            if not self._member_is_safe(
                member
            ):
                raise ValueError(
                    "Selected archive member has "
                    f"an unsafe path: {member}"
                )

            if member not in playable:
                raise ValueError(
                    "Selected archive member is not "
                    f"playable or is not present: {member}"
                )
        else:
            member = self._select_member(
                source,
                playable,
            )

        entry = members[member]
        path = self._destination(source) / member
        # Keep the existing runtime path and edition identity. Never let the
        # extractor choose a destination or populate sibling files.
        if any(parent.is_symlink() for parent in path.parents):
            raise ValueError('The archive cache contains a symbolic link.')
        if entry.cached(path):
            self._check_source(source, signature)
            return str(path.absolute())
        path.parent.mkdir(parents=True, exist_ok=True)
        self._extract(source, signature, member, entry, path)
        return str(path.absolute())

    @staticmethod
    def _check_source(source, signature):
        if _signature(source.stat()) != signature:
            raise ValueError('Archive changed while preparing the game. Select it again.')

    def _extract(self, source, signature, member, entry, path):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.rom-', delete=False) as handle:
                temporary = Path(handle.name)
                checksum = 0

                def write(chunk):
                    nonlocal checksum
                    handle.write(chunk)
                    checksum = crc32(chunk, checksum)

                count = self._stream(source, ['x', '-so', '-i!' + member], entry.size,
                                     write, _EXTRACT_SECONDS)
                if not entry.matches(count, checksum):
                    raise ValueError('The extracted game does not match its archive entry.')
                handle.flush()
                os.fsync(handle.fileno())
            self._check_source(source, signature)
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _stream(self, source, arguments, maximum, write, timeout, control=None):
        # The pinned descriptor is the only archive input. Select member names
        # literally (including '?', '*' and leading '@' or '-') on Linux.
        with open(source, 'rb', opener=_regular_opener) as archive:
            info = os.fstat(archive.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_DISC:
                raise ValueError('Use a nonempty 7z file of at most 16 GiB.')
            fd = archive.fileno()
            command = [self.executable, *arguments, '-t7z', '-spd', '-ssc', '-r-', '-mmt=1',
                       '-bd', '-sccUTF-8', '--', f'/proc/self/fd/{fd}']
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, pass_fds=(fd,))
            try:
                with process.stdout:
                    count = _read_output(process, maximum, write, timeout, control)
            finally:
                if process.poll() is None:
                    process.kill()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired as exc:
                        raise TimeoutError('Could not confirm 7-Zip shutdown.') from exc
            self._check_source(source, _signature(info))
            return count

    def _list_members(self, source, *, control=None):
        if control is not None:
            control.check()
            control.report('Inspecting archive')
        raw = bytearray()
        self._stream(source, ['l', '-ba', '-slt'], _MAX_LIST_BYTES,
                     raw.extend, _LIST_SECONDS, control)
        return self._parse_members(raw.decode('utf-8'))

    @classmethod
    def _parse_members(cls, listing):
        """Keep exact names and integrity fields from the same bounded listing."""
        from services.library.media_formats import FORMATS, PLAYLISTS, OPTICAL
        extensions = cls.PLAYABLE_EXTENSIONS | FORMATS | PLAYLISTS
        members = {}
        seen = set()
        if not listing.strip():
            return members
        for record in listing.strip('\n').split('\n\n', _MAX_MEMBERS):
            if len(record) > _MAX_RECORD_BYTES or len(record.encode('utf-8')) > _MAX_RECORD_BYTES:
                raise ValueError('7-Zip member metadata is too large.')
            fields = {}
            for line in record.split('\n'):
                key, sep, value = line.partition(' = ')
                if not sep or key in fields:
                    raise ValueError('Malformed 7-Zip file listing.')
                fields[key] = value
            name = fields.get('Path', '')
            if not name or name in seen or len(seen) >= _MAX_MEMBERS:
                raise ValueError('Missing, duplicate or excessive 7-Zip entries.')
            seen.add(name)
            extension = Path(name).suffix.lower()
            if extension not in extensions or not cls._member_is_safe(name):
                continue
            attributes = fields.get('Attributes', '')
            if (fields.get('Encrypted') != '-' or fields.get('Folder', '-') != '-'
                    or 'Symbolic Link' in fields or 'Hard Link' in fields
                    or not re.fullmatch(r'[A-Z_]*(?: -[rwxStTs-]{9})?', attributes)
                    or 'D' in attributes.partition(' ')[0]):
                continue
            size, crc = fields.get('Size', ''), fields.get('CRC', '')
            if (not re.fullmatch('[0-9]{1,11}', size)
                    or (crc and not re.fullmatch('[0-9A-Fa-f]{8}', crc))):
                raise ValueError('Invalid 7-Zip member size or checksum.')
            maximum = _MAX_DISC if extension in OPTICAL or extension in ('.img', '.raw', '.wav', '.flac') else _MAX_CARTRIDGE
            if 0 < int(size) <= maximum:
                members[name] = _Member(int(size), int(crc, 16) if crc else None)
        return members

    @staticmethod
    def _member_is_safe(member):
        """
        Accept only relative archive-member paths that remain beneath
        the extraction destination.

        Archive listings are untrusted input. Reject parent traversal,
        absolute POSIX paths, Windows drive paths, UNC paths, and their
        backslash-separated equivalents before a member can participate
        in selection or extraction.
        """
        if not isinstance(member, str):
            return False

        value = member.strip()

        if not value or value != member or '\\' in value or any(ord(c) < 32 for c in value):
            return False

        if len(value) >= 2 and value[0].isalpha() and value[1] == ":":
            return False

        return all(part not in ('', '.', '..') for part in value.split('/'))

    @classmethod
    def playable_name(cls, member):
        from services.library.media_formats import FORMATS, PLAYLISTS
        return cls._member_is_safe(member) and Path(member).suffix.lower() in (
            cls.PLAYABLE_EXTENSIONS | FORMATS | PLAYLISTS)

    @classmethod
    def _game_candidates(cls, members):
        # Some existing archives include a Windows utility or installer.
        # Never replace the regular game or offer that utility as an edition.
        # Standalone PS-X programs still have to pass header validation.
        matches = [member for member in members if cls.playable_name(member)]
        other = [name for name in matches if Path(name).suffix.casefold() != '.exe']
        return other or matches

    def preferred_from_members(
        self,
        rom,
        members,
    ):
        """
        Select RetroVault's preferred archive member from an
        already-inspected playable-member list.

        This avoids re-running the external archive listing when a
        caller, such as the launch-time variant selector, already has
        the authoritative member list.
        """
        source = Path(rom).expanduser().resolve()

        playable = self._game_candidates(members)

        if not playable:
            return ""

        return self._select_member(
            source,
            playable,
        )

    def _select_member(
        self,
        source,
        playable,
    ):
        if len(playable) == 1:
            return playable[0]

        # A data track may have an exact archive-name match. The sheet or
        # playlist still owns the tracks, including inside a nested folder.
        # Don't change the normal member picker for mixed game collections.
        from services.library.media_formats import FORMATS, PLAYLISTS, SHEETS
        if all(Path(item).suffix.lower() in FORMATS | PLAYLISTS for item in playable):
            for extensions in (PLAYLISTS, SHEETS):
                primary = [item for item in playable if Path(item).suffix.lower() in extensions]
                if primary:
                    playable = primary
                    break

        archive_stem = (
            source.stem
            .casefold()
        )

        exact = [
            member
            for member in playable
            if (
                Path(member)
                .stem
                .casefold()
                == archive_stem
            )
        ]

        if len(exact) == 1:
            return exact[0]

        ranked = sorted(
            playable,
            key=lambda member: (
                self._member_rank(
                    source,
                    member,
                ),
                Path(member).name.casefold(),
                member.casefold(),
            ),
        )

        return ranked[0]

    @staticmethod
    def _member_rank(
        source,
        member,
    ):
        """
        Deterministically select the preferred playable member
        from GoodSet-style multi-ROM archives.

        Preference order:
        1. Good dump marker [!]
        2. Verified/common region releases
        3. Non-beta/non-prototype/non-hack/non-bad dumps
        4. Stable lexical ordering as final tie-break
        """

        name = (
            Path(member)
            .name
            .casefold()
        )

        score = 1000

        if "[!]" in name:
            score -= 500

        preferred_regions = (
            "(u)",
            "(usa)",
            "(e)",
            "(europe)",
            "(j)",
            "(japan)",
            "(w)",
            "(world)",
        )

        for index, marker in enumerate(
            preferred_regions
        ):
            if marker in name:
                score -= (
                    100
                    - index
                )
                break

        undesirable = (
            "[b",
            "[h",
            "[t",
            "[o",
            "[p",
            "(beta",
            "(proto",
            "(prototype",
            "(sample",
            "(demo",
            "(hack",
            "(pirate",
        )

        for marker in undesirable:
            if marker in name:
                score += 250

        archive_name = (
            source.stem
            .casefold()
        )

        member_stem = (
            Path(member)
            .stem
            .casefold()
        )

        if member_stem.startswith(
            archive_name
        ):
            score -= 25

        return score

    def _destination(
        self,
        source,
    ):
        stat = source.stat()

        identity = (
            f"{source}|"
            f"{stat.st_size}|"
            f"{stat.st_mtime_ns}"
        )

        digest = hashlib.sha256(
            identity.encode(
                "utf-8"
            )
        ).hexdigest()[:24]

        return (
            self.cache_root
            / digest
        )
