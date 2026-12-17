"""Durable Linux storage for bytes from one direct Libretro edition.

The host caller supplies verified launch identities and an existing private
root outside the core's write authority. The store assumes a local filesystem
with atomic rename, fsync and advisory locking. Each operation is independent
of the core and of the RetroArch and standalone save routes.
"""

from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import struct

from services import file_guard as guard
from .save_limits import MAX_SRAM_BYTES, MAX_STATE_BYTES, MAX_STATE_SLOT
from .core_selection import DirectCoreCandidate
from .launch_boundary import LaunchPlan, digest, hex_digest
from .profiled_request import ProfiledWorkerPlan


_MAGIC = b'RVD1SAV1'
_HEADER = struct.Struct('!8s32sQ32s')
_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC

# The playtime-only desktop update changes the worker archive and entry source,
# but neither core nor its save format. Only this exact successor may read its
# predecessor's slots. New writes always use the actual admitted runtime.
_DESKTOP_SAVE_PREDECESSORS = {
    ('6f1389703cc399d8b3f279ce1e00e40c05319306bf876cd2e1bcc755cbbbf325',
     '1d194d542b20411c5366be38f1a8c374d59c665da7b0c5d96cec1e0c92172f96'): (
        '12505eeaf551e1369ec0e53a5ac65d6624f0ce00e598ee73041b7ca041627b5d',
        'fdce145960c9f9bf95731ec4898ea8b6f3e91613a120299b27d996e28bdf1048',
    ),
}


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
        candidate.verify_profiled_request(plan.request)
        return cls._profiled_key(candidate, plan, plan.runtime_tree_sha256, plan.worker_source_sha256)

    @classmethod
    def _profiled_key(cls, candidate, plan, tree, worker):
        request = plan.request
        runtime = digest({
            'domain': 'retrovault-direct-save-runtime-v2',
            'runtime_tree_sha256': tree,
            'worker_source_sha256': worker,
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
        location = guard.Directory(directory, root)
        location.check()
        yield directory
        location.check()
    finally:
        os.close(directory)


def _require_private(info: os.stat_result, uid: int) -> None:
    if info.st_uid != uid or info.st_mode & 0o077:
        raise PermissionError('Direct save storage must be private and owned by the host caller.')


@contextmanager
def _edition_directory(root: int, edition: str, *, writing: bool):
    if not edition or edition in ('.', '..') or '/' in edition:
        raise ValueError('Expected one edition directory name.')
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
        guard.require(edition, None, guard.info_at(root, edition))
        return
    try:
        _require_private(os.fstat(directory), os.geteuid())
        fcntl.flock(directory, (fcntl.LOCK_EX if writing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        expected = guard.inode(os.fstat(directory))
        yield directory
        current = guard.info_at(root, edition)
        if current is None or guard.inode(current) != expected:
            raise SaveIntegrityError('Save directory changed during the operation.')
    finally:
        os.close(directory)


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

    with guard.regular(directory, name, expected=listed) as (saved, _):
        header = saved.read(_HEADER.size)
        if len(header) != _HEADER.size:
            raise SaveIntegrityError('Direct save header is truncated.')
        magic, stored_entry, size, checksum = _HEADER.unpack(header)
        if magic != _MAGIC or stored_entry != entry or size != listed.st_size - _HEADER.size:
            raise SaveIntegrityError('Direct save format, length or identity does not match.')
        payload = saved.read(size)
        if len(payload) != size or saved.read(1) or hashlib.sha256(payload).digest() != checksum:
            raise SaveIntegrityError('Direct save contents or backing identity changed.')
        return payload


@dataclass(frozen=True)
class _Version:
    root: tuple
    edition: tuple | None
    record: tuple | None
    predecessor: tuple[str, '_Version'] | None = None

    def check(self, root, directory, current):
        # Another slot from the same session can create a previously absent
        # directory. It must still be private and this entry must remain absent.
        if (self.root != guard.inode(os.fstat(root))
                or self.edition is not None and (directory is None or self.edition != guard.inode(os.fstat(directory)))
                or self.record != guard.identity(current)):
            raise SaveIntegrityError('The save changed in another session. The newer copy was preserved.')

    def check_predecessor(self, root, name):
        # A first write to this runtime must not conceal newer progress that
        # appeared in the compatible predecessor after the game opened.
        if self.predecessor is not None:
            previous, observed = self.predecessor
            with _edition_directory(root, previous, writing=False) as directory:
                observed.check(root, directory, None if directory is None else guard.info_at(directory, name))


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

    def snapshot(self, binding, kind, *, slot=None):
        edition, name, entry, cap = _entry(binding, kind, slot)
        with (
            _root_directory(self._root) as root,
            _edition_directory(root, edition, writing=False) as directory,
        ):
            origin = guard.inode(os.fstat(root))
            if directory is None:
                return None, _Version(origin, None, None)
            current = guard.info_at(directory, name)
            data = _read_record(directory, name, entry, cap)
            guard.require(name, current, guard.info_at(directory, name))
            return data, _Version(origin, guard.inode(os.fstat(directory)), guard.identity(current))

    def load(self, binding: DirectSaveBinding, kind: str, *, slot: int | None = None) -> bytes | None:
        return self.snapshot(binding, kind, slot=slot)[0]

    def store(self, binding: DirectSaveBinding, kind: str, payload: bytes, *, slot: int | None = None,
              expected: _Version | None = None) -> _Version:
        edition, name, entry, cap = _entry(binding, kind, slot)
        if type(payload) is not bytes or not 0 < len(payload) <= cap:
            raise ValueError('Expected nonempty immutable save bytes within the size bound.')
        with (
            _root_directory(self._root) as root,
            _edition_directory(root, edition, writing=True) as directory,
        ):
            folder = guard.Directory(directory, self._root / edition)
            current = folder.info(name)
            if expected is not None:
                expected.check(root, directory, current)
            _read_record(directory, name, entry, cap)
            header = _HEADER.pack(_MAGIC, entry, len(payload), hashlib.sha256(payload).digest())
            digest = hashlib.sha256(header)
            digest.update(payload)
            try:
                check = None if expected is None else lambda: expected.check_predecessor(root, name)
                with folder.writer(name, expected=current, mode=0o600, check=check,
                                   digest=digest.digest(), prefix='.save-') as pending:
                    output = pending.stream
                    if output.write(header) != len(header) or output.write(payload) != len(payload):
                        raise OSError('Direct save temporary write was incomplete.')
            except guard.PublicationUncertain as error:
                raise SavePublicationUncertain(error.errno, str(error), name) from error
            published = pending.published
            try:
                os.fsync(root)
                folder.check()
                folder.verify(name, published)
            except (OSError, ValueError) as error:
                raise SavePublicationUncertain(
                    getattr(error, 'errno', None), 'Direct save is visible with durability unconfirmed.', name,
                ) from error
            return _Version(guard.inode(os.fstat(root)), folder.original, guard.identity(published))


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
        previous = _DESKTOP_SAVE_PREDECESSORS.get((plan.runtime_tree_sha256, plan.worker_source_sha256))
        self._previous = DirectSaveBinding._profiled_key(candidate, plan, *previous) if previous else None
        self._store = store
        self._run_id = plan.request.run_id
        self._plan_sha256 = expected_plan_sha256
        self._versions = {}

    def _require_run(self, run_id: str, plan_sha256: str) -> None:
        if type(run_id) is not str or run_id != self._run_id:
            raise ValueError('Save operation does not match the admitted run.')
        if not hex_digest(plan_sha256) or plan_sha256 != self._plan_sha256:
            raise ValueError('Save operation does not match the admitted plan.')

    def load(self, *, run_id: str, plan_sha256: str, kind: str, slot: int | None = None) -> bytes | None:
        self._require_run(run_id, plan_sha256)
        data, version = self._store.snapshot(self._binding, kind, slot=slot)
        # An integrity or I/O error must propagate, never select an older save.
        if data is None and self._previous is not None:
            data, previous = self._store.snapshot(self._previous, kind, slot=slot)
            version = replace(version, predecessor=(_entry(self._previous, kind, slot)[0], previous))
        self._versions[kind, slot] = version
        return data

    def prepare_state(self, *, run_id: str, plan_sha256: str, kind: str, slot: int) -> None:
        """Observe a slot before asking the asynchronous worker to serialize."""
        self._require_run(run_id, plan_sha256)
        if kind != 'state':
            raise ValueError('Expected a state slot.')
        if (kind, slot) not in self._versions:
            self.load(run_id=run_id, plan_sha256=plan_sha256, kind=kind, slot=slot)

    def publish(
        self, payload: bytes, *, run_id: str, plan_sha256: str, kind: str, slot: int | None = None,
    ) -> None:
        self._require_run(run_id, plan_sha256)
        current = self._versions.get((kind, slot))
        options = {} if current is None else {'expected': current}
        self._versions[kind, slot] = self._store.store(self._binding, kind, payload, slot=slot, **options)
