"""Durable Linux storage for bytes from one direct Libretro edition.

The host caller supplies verified launch identities and an existing private
root outside the core's write authority. The store assumes a local filesystem
with atomic rename, fsync and advisory locking. Each operation is independent
of the core and of the RetroArch and standalone save routes.
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import os
from pathlib import Path
import secrets
import stat
import struct

from .core import MAX_SRAM_BYTES, MAX_STATE_BYTES
from .core_selection import DirectCoreCandidate
from .launch_boundary import LaunchPlan, digest, hex_digest
from .profiled_request import ProfiledWorkerPlan


_MAGIC = b'RVD1SAV1'
_HEADER = struct.Struct('!8s32sQ32s')
_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
MAX_STATE_SLOT = 99


class SaveIntegrityError(ValueError):
    """An existing direct save failed its format, binding or integrity check."""


class SavePublicationUncertain(OSError):
    """The complete replacement is visible, with durability unconfirmed."""

    published = True


@dataclass(frozen=True, slots=True)
class DirectSaveBinding:
    edition_id: str
    content_sha256: str
    core_sha256: str
    runtime_sha256: str

    def __post_init__(self) -> None:
        if (type(self.edition_id) is not str or not self.edition_id.strip()
                or len(self.edition_id) > 256 or '\0' in self.edition_id):
            raise ValueError('A registered edition identity is required.')
        if not all(hex_digest(value) for value in
                   (self.content_sha256, self.core_sha256, self.runtime_sha256)):
            raise ValueError('Expected exact content, core and runtime SHA-256 bindings.')

    @classmethod
    def from_plan(cls, edition_id: str, plan: LaunchPlan) -> 'DirectSaveBinding':
        """The selected edition comes from the same trusted handoff as the plan."""
        if type(plan) is not LaunchPlan:
            raise TypeError('Expected an exact Libretro launch plan.')
        plan.validate()
        runtime = digest({
            'domain': 'retrovault-direct-save-runtime-v1',
            'runtime_tree_sha256': plan.runtime_tree_sha256,
            'worker_source_sha256': plan.worker_source_sha256,
        })
        return cls(edition_id, plan.library_content_sha256, plan.request.core_sha256, runtime)

    @classmethod
    def from_profiled_plan(
        cls, candidate: DirectCoreCandidate, plan: ProfiledWorkerPlan, *, expected_plan_sha256: str,
    ) -> 'DirectSaveBinding':
        """Derive a cross-run save key from a separately pinned, selected plan."""
        if type(candidate) is not DirectCoreCandidate or type(plan) is not ProfiledWorkerPlan:
            raise TypeError('Expected an exact selected candidate and profiled worker plan.')
        if not hex_digest(expected_plan_sha256) or plan.sha256 != expected_plan_sha256:
            raise ValueError('Profiled save plan differs from the independently approved digest.')
        if plan.candidate_sha256 != candidate.sha256:
            raise ValueError('Profiled save plan does not bind the selected candidate.')
        request = plan.request
        candidate.verify_profiled_request(request)
        runtime = digest({
            'domain': 'retrovault-direct-save-runtime-v2',
            'runtime_tree_sha256': plan.runtime_tree_sha256,
            'worker_source_sha256': plan.worker_source_sha256,
            'header_sha256': plan.header_sha256,
            'platform_id': request.platform_id,
            'archive_member': candidate.content.archive_member,
            'build_manifest_sha256': request.approved_build.manifest_sha256,
            'library_version': request.expected_library_version,
            'effective_options': dict(request.expected_options),
        })
        return cls(candidate.local_file_id, candidate.content.sha256, candidate.core.sha256, runtime)


def _entry(binding: DirectSaveBinding, kind: str, slot: int | None) -> tuple[str, str, bytes, int]:
    if type(binding) is not DirectSaveBinding:
        raise TypeError('Expected a DirectSaveBinding.')
    if type(kind) is not str:
        raise ValueError('Expected save kind sram or state.')
    if kind == 'sram' and slot is None:
        name, cap = 'sram.bin', MAX_SRAM_BYTES
    elif kind == 'state' and type(slot) is int and 0 <= slot <= MAX_STATE_SLOT:
        name, cap = f'state-{slot}.bin', MAX_STATE_BYTES
    else:
        raise ValueError('Use SRAM without a slot, or a state with slot 0 through 99.')
    edition = digest({'domain': 'retrovault-direct-save-edition-v1', **asdict(binding)})
    entry = digest({'domain': 'retrovault-direct-save-entry-v1', 'edition': edition, 'name': name})
    return edition, name, bytes.fromhex(entry), cap


@contextmanager
def _root_directory(root: Path):
    directory = os.open('/', _DIRECTORY | os.O_PATH)
    uid = os.geteuid()
    try:
        for index, part in enumerate(root.parts[1:], start=1):
            ancestor = os.fstat(directory)
            sticky_root = ancestor.st_uid == 0 and ancestor.st_mode & stat.S_ISVTX
            if ancestor.st_uid not in (0, uid) or (ancestor.st_mode & 0o022 and not sticky_root):
                raise PermissionError('Save root has an untrusted ancestor.')
            flags = os.O_RDONLY if index == len(root.parts) - 1 else os.O_PATH
            child = os.open(part, _DIRECTORY | flags, dir_fd=directory)
            os.close(directory)
            directory = child
        _require_private(os.fstat(directory), uid)
        yield directory
    finally:
        os.close(directory)


def _require_private(info: os.stat_result, uid: int) -> None:
    if info.st_uid != uid or info.st_mode & 0o077:
        raise PermissionError('Direct save storage must be private and owned by the host caller.')


@contextmanager
def _edition_directory(root: int, edition: str, *, writing: bool):
    if writing:
        try:
            os.mkdir(edition, 0o700, dir_fd=root)
        except FileExistsError:
            pass
    try:
        directory = os.open(edition, _DIRECTORY | os.O_RDONLY, dir_fd=root)
    except FileNotFoundError:
        if writing:
            raise
        yield None
        return
    try:
        _require_private(os.fstat(directory), os.geteuid())
        fcntl.flock(directory, (fcntl.LOCK_EX if writing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        yield directory
    finally:
        os.close(directory)


def _record_identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            info.st_uid, info.st_mode, info.st_nlink)


def _read_record(directory: int, name: str, entry: bytes, cap: int) -> bytes | None:
    try:
        listed = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(listed.st_mode) or listed.st_nlink != 1:
        raise SaveIntegrityError('Direct save must be a single-link regular file.')
    _require_private(listed, os.geteuid())
    if not _HEADER.size < listed.st_size <= _HEADER.size + cap:
        raise SaveIntegrityError('Direct save size is outside the supported bound.')

    fd = os.open(name, _FILE | os.O_RDONLY, dir_fd=directory)
    with os.fdopen(fd, 'rb') as saved:
        identity = _record_identity(listed)
        if _record_identity(os.fstat(fd)) != identity:
            raise SaveIntegrityError('Direct save changed while being opened.')
        header = saved.read(_HEADER.size)
        if len(header) != _HEADER.size:
            raise SaveIntegrityError('Direct save header is truncated.')
        magic, stored_entry, size, checksum = _HEADER.unpack(header)
        if magic != _MAGIC or stored_entry != entry or size != listed.st_size - _HEADER.size:
            raise SaveIntegrityError('Direct save format, length or identity does not match.')
        payload = saved.read(size)
        if (len(payload) != size or saved.read(1) or hashlib.sha256(payload).digest() != checksum
                or _record_identity(os.fstat(fd)) != identity
                or _record_identity(os.stat(name, dir_fd=directory, follow_symlinks=False)) != identity):
            raise SaveIntegrityError('Direct save contents or backing identity changed.')
        return payload


class DirectSaveStore:
    """Store one SRAM image and numbered states for each exact compatibility identity.

    An unused entry returns None. Other read failures must reach the caller.
    Replacement checks the existing entry and flushes a private temporary file
    before atomic publication. A post-publication sync error is reported as
    SavePublicationUncertain, so callers can inspect before attempting a retry.
    """

    def __init__(self, root: Path):
        self._root = Path(root)
        if self._root.anchor != '/' or len(self._root.parts) < 2 or '..' in self._root.parts:
            raise ValueError('Expected an absolute private direct-save directory.')

    def load(self, binding: DirectSaveBinding, kind: str, *, slot: int | None = None) -> bytes | None:
        edition, name, entry, cap = _entry(binding, kind, slot)
        with (
            _root_directory(self._root) as root,
            _edition_directory(root, edition, writing=False) as directory,
        ):
            return None if directory is None else _read_record(directory, name, entry, cap)

    def store(self, binding: DirectSaveBinding, kind: str, payload: bytes, *, slot: int | None = None) -> None:
        edition, name, entry, cap = _entry(binding, kind, slot)
        if type(payload) is not bytes or not 0 < len(payload) <= cap:
            raise ValueError('Expected nonempty immutable save bytes within the size bound.')
        with (
            _root_directory(self._root) as root,
            _edition_directory(root, edition, writing=True) as directory,
        ):
            _read_record(directory, name, entry, cap)
            self._publish(root, directory, name, entry, payload)

    @staticmethod
    def _publish(root: int, directory: int, name: str, entry: bytes, payload: bytes) -> None:
        temporary = f'.save-{secrets.token_hex(16)}.partial'
        flags = _FILE | os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(temporary, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, 'wb') as pending:
                os.fchmod(fd, 0o600)
                header = _HEADER.pack(_MAGIC, entry, len(payload), hashlib.sha256(payload).digest())
                if pending.write(header) != len(header) or pending.write(payload) != len(payload):
                    raise OSError('Direct save temporary write was incomplete.')
                pending.flush()
                os.fsync(fd)
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        except BaseException as primary:
            try:
                os.unlink(temporary, dir_fd=directory)
            except OSError as cleanup:
                primary.add_note(f'Could not remove the temporary direct save: {cleanup}')
            raise

        try:
            os.fsync(directory)
            os.fsync(root)
        except OSError as error:
            raise SavePublicationUncertain(
                error.errno, 'Direct save is visible with durability unconfirmed.', name,
            ) from error


class DirectSaveSession:
    """Host-side save I/O for one admitted profiled run.

    The trusted caller authenticates the worker and enforces when bytes may be
    loaded or collected. This class compares identities supplied by that caller
    and exchanges save bytes. The save directory stays inside the host store.
    """

    def __init__(
        self, store: DirectSaveStore, candidate: DirectCoreCandidate, plan: ProfiledWorkerPlan, *,
        expected_plan_sha256: str,
    ):
        self._binding = DirectSaveBinding.from_profiled_plan(
            candidate, plan, expected_plan_sha256=expected_plan_sha256,
        )
        self._store = store
        self._run_id = plan.request.run_id
        self._plan_sha256 = expected_plan_sha256

    def _require_run(self, run_id: str, plan_sha256: str) -> None:
        if type(run_id) is not str or run_id != self._run_id:
            raise ValueError('Save operation does not match the admitted run.')
        if not hex_digest(plan_sha256) or plan_sha256 != self._plan_sha256:
            raise ValueError('Save operation does not match the admitted plan.')

    def load(self, *, run_id: str, plan_sha256: str, kind: str, slot: int | None = None) -> bytes | None:
        self._require_run(run_id, plan_sha256)
        return self._store.load(self._binding, kind, slot=slot)

    def publish(
        self, payload: bytes, *, run_id: str, plan_sha256: str, kind: str, slot: int | None = None,
    ) -> None:
        self._require_run(run_id, plan_sha256)
        self._store.store(self._binding, kind, payload, slot=slot)
