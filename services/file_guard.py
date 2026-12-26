"""Local Linux files used by saves, recovery and the offline installers.

Resolve each directory component without following links. Keep the opened
parent through the mutation, including cleanup. A missing destination always
means create-only. For replacement, keep the displaced file until we have
checked what the kernel actually moved. Never fall back to blind replacement.
"""
from contextlib import ExitStack, contextmanager, nullcontext
import ctypes
import errno
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import secrets
import stat


_DIR = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
_ANY = object()
_INSTALL_PROFILE = None
NOREPLACE, EXCHANGE = 1, 2


class Changed(ValueError):
    """A name or file no longer refers to the inspected contents."""


class PublicationUncertain(OSError):
    """A commit was observed, but its cleanup or persistence is unconfirmed."""


def _leaf(name):
    if not isinstance(name, str) or name in ('', '.', '..') or '/' in name or '\0' in name:
        raise ValueError('Expected one local filename')
    return name


def inode(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid


def identity(info, *, moved=False):
    if info is None:
        return None
    # A rename changes ctime even when the contents are unchanged.
    return inode(info) + (info.st_nlink, info.st_size, info.st_mtime_ns,
                          None if moved else info.st_ctime_ns)


def require(name, expected, actual, *, moved=False):
    if identity(expected, moved=moved) != identity(actual, moved=moved):
        raise Changed(f'{name} changed during the operation')


def info_at(fd, name):
    try:
        return os.stat(_leaf(name), dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _open_dir(parent, name, flags, create=False, exclusive=False):
    _leaf(name)
    if create:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent)
        except FileExistsError:
            if exclusive:
                raise
    observed = os.stat(name, dir_fd=parent, follow_symlinks=False)
    try:
        child = os.open(name, _DIR | flags, dir_fd=parent)
        if inode(observed) != inode(os.fstat(child)):
            os.close(child)
            raise Changed(f'Directory changed: {name}')
        return child
    except OSError as error:
        if error.errno in (errno.ENOTDIR, errno.ELOOP):
            raise Changed(f'{name} redirects through a symbolic link or is not a directory') from error
        raise


@contextmanager
def installer_profile(fd):
    """Bind only the isolated installer's private HOME to its inherited directory.

    The regular application never enables this. No pathname supplied by an
    environment variable is interpreted as authority to follow a proc link.
    """
    global _INSTALL_PROFILE
    if type(fd) is not int or fd < 3 or _INSTALL_PROFILE is not None:
        raise Changed('Invalid installer profile descriptor')
    root = Path(f'/proc/self/fd/{fd}')
    info = os.fstat(fd)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077
            or os.environ.get('HOME') != str(root)):
        raise Changed('Expected the pinned private installer profile')
    _INSTALL_PROFILE = root, fd, inode(info)
    try:
        yield
    finally:
        _INSTALL_PROFILE = None


def _walk(path, create=False):
    if path.anchor != '/' or '..' in path.parts:
        raise ValueError('Expected an unambiguous absolute local path')
    anchor = _INSTALL_PROFILE
    if anchor is not None and path.is_relative_to(anchor[0]):
        root, parent, expected = anchor
        parts = path.relative_to(root).parts
        # Open beneath the descriptor itself. Never traverse /proc/self or
        # re-resolve the installer's on-disk name, even after a rename.
        fd = os.open('.', _DIR | os.O_RDONLY, dir_fd=parent)
        if inode(os.fstat(fd)) != expected:
            os.close(fd)
            raise Changed('Installer profile was replaced')
    else:
        parts = path.parts[1:]
        fd = os.open('/', _DIR | (os.O_PATH if parts else os.O_RDONLY))
    try:
        for i, part in enumerate(parts, 1):
            flags = os.O_RDONLY if i == len(parts) else os.O_PATH
            child = _open_dir(fd, part, flags, create)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _regular(name, info, *, single=True):
    if info is None:
        raise FileNotFoundError(errno.ENOENT, 'Missing file', name)
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(f'{name} is a symbolic link (symlink)')
    if not stat.S_ISREG(info.st_mode) or (single and info.st_nlink != 1):
        raise ValueError(f'Expected a regular file with a single link: {name}')
    return info


def _open_regular(parent, name, expected, *, single=True):
    # O_PATH cannot activate a device substituted for the observed file.
    # Reopen our pinned regular file, never a second lookup of the leaf.
    _regular(name, expected, single=single)
    pin = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
    try:
        require(name, expected, os.fstat(pin))
        return os.open(f'/proc/self/fd/{pin}', os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    finally:
        os.close(pin)


@contextmanager
def regular(fd, name, *, expected=_ANY, single=True):
    """Pin the listed file, including across a caller's streaming read."""
    before = info_at(fd, name)
    if expected is not _ANY:
        require(name, expected, before)
    with os.fdopen(_open_regular(fd, name, before, single=single), 'rb') as handle:
        require(name, before, os.fstat(handle.fileno()))
        yield handle, before
        require(name, before, os.fstat(handle.fileno()))
        require(name, before, info_at(fd, name))


def fingerprint(fd, size):
    """Hash exactly the listed size, independently of buffered stream position."""
    digest = sha256()
    offset = 0
    while offset < size:
        block = os.pread(fd, min(size - offset, 1024 * 1024), offset)
        if not block:
            raise Changed('File changed during hashing')
        offset += len(block)
        digest.update(block)
    if os.pread(fd, 1, size):
        raise Changed('File size changed during hashing')
    return digest.digest()


def rename(src_fd, src, dst_fd, dst, flags):
    """Atomic Linux rename. Refuse unsupported filesystems and weaker modes."""
    if flags not in (NOREPLACE, EXCHANGE):
        raise ValueError('An explicit protected rename is required')
    try:
        operation = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError as exc:
        raise OSError(errno.ENOSYS, 'Protected rename unavailable') from exc
    operation.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    operation.restype = ctypes.c_int
    if operation(src_fd, os.fsencode(_leaf(src)), dst_fd, os.fsencode(_leaf(dst)), flags):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), dst)


def _check_moved(parent, name, handle, before, digest):
    current = os.fstat(handle)
    require(name, before, current, moved=True)
    require(name, current, info_at(parent, name))
    if digest != fingerprint(handle, current.st_size):
        raise Changed(f'{name} changed during publication')
    require(name, current, os.fstat(handle))
    require(name, current, info_at(parent, name))
    return current


@contextmanager
def _prior(fd, name, expected, *, single=True):
    require(name, expected, info_at(fd, name))
    if expected is None:
        yield None, None
        return
    old = _open_regular(fd, name, expected, single=single)
    try:
        require(name, expected, os.fstat(old))
        digest = fingerprint(old, expected.st_size)
        require(name, expected, os.fstat(old))
        yield old, digest
    finally:
        os.close(old)


def _undo(fd, name, temporary, candidate, written, staged, displaced, replacing):
    # Do not overwrite a third writer or remove an unidentified entry. If we
    # cannot undo, leave both names available for explicit recovery.
    visible = _check_moved(fd, name, candidate, written, staged)
    if replacing != (displaced is not None):
        raise Changed('Displaced file unavailable or unexpected')
    require(temporary, displaced, info_at(fd, temporary))
    require(name, visible, info_at(fd, name))
    rename(fd, name, fd, temporary, EXCHANGE if replacing else NOREPLACE)
    require(name, displaced, info_at(fd, name), moved=True)
    _check_moved(fd, temporary, candidate, visible, staged)
    os.fsync(fd)


@contextmanager
def locked_file(parent, name, *, create):
    """Keep the existing lock protocol. A replacement lock never inherits it."""
    before = parent.info(name)
    if before is None and create:
        fd = os.open(name, _FILE | os.O_RDONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent.fd)
        before = os.fstat(fd)
    else:
        fd = _open_regular(parent.fd, name, before)
    try:
        def check():
            parent.check()
            require(name, before, os.fstat(fd))
            parent.verify(name, before)

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check()
        yield check
    finally:
        os.close(fd)


@contextmanager
def detached(fd, name, expected):
    """Take a private name before deleting. Restore on mismatch without clobbering."""
    temporary = '.retiring-' + secrets.token_hex(16)
    if expected is None:
        raise Changed(f'Missing retirement identity for {name}')
    prior = (_prior(fd, name, expected, single=False) if stat.S_ISREG(expected.st_mode)
             else nullcontext((None, None)))
    with prior as (handle, digest):
        require(name, expected, info_at(fd, name))
        rename(fd, name, fd, temporary, NOREPLACE)
        current = info_at(fd, temporary)
        try:
            require(name, expected, current, moved=True)
            if handle is not None:
                _check_moved(fd, temporary, handle, expected, digest)
            require(name, None, info_at(fd, name))
            yield temporary, current
        except BaseException as primary:
            try:
                retained = info_at(fd, temporary)
                if current is None or retained is None or not os.path.samestat(current, retained):
                    raise Changed('Retirement entry changed or unavailable')
                rename(fd, temporary, fd, name, NOREPLACE)
                require(name, retained, info_at(fd, name), moved=True)
                os.fsync(fd)
            except (OSError, ValueError) as error:
                primary.add_note(f'Inspect {temporary} for {name}. Restore failed: {error}')
            raise


class _Pending:
    """Expose the exact checked commit identity only after a successful exit."""

    def __init__(self, stream):
        self.stream = stream
        self.published = None


class Directory:
    """Borrow an open directory for a transaction. The owner closes its fd."""

    def __init__(self, fd, path):
        self.fd = fd
        self.path = Path(path).absolute()
        self.original = inode(os.fstat(fd))

    def check(self):
        try:
            observed = _walk(self.path)
        except FileNotFoundError as error:
            raise Changed(f'Directory changed: {self.path}') from error
        try:
            if inode(os.fstat(observed)) != self.original or inode(os.fstat(self.fd)) != self.original:
                raise Changed(f'Directory changed: {self.path}')
        finally:
            os.close(observed)

    @contextmanager
    def child(self, name, *, create=False, exclusive=False):
        fd = _open_dir(self.fd, name, os.O_RDONLY, create, exclusive)
        try:
            child = Directory(fd, self.path / name)
            child.check()
            yield child
        finally:
            os.close(fd)

    def info(self, name):
        return info_at(self.fd, name)

    def verify(self, name, expected):
        require(name, expected, self.info(name))

    def read(self, name, limit=None, *, expected=_ANY, single=True):
        with regular(self.fd, name, expected=expected, single=single) as (handle, info):
            if limit is not None and info.st_size > limit:
                raise ValueError(f'File exceeds size limit: {name}')
            data = handle.read(info.st_size + 1)
            if len(data) != info.st_size:
                raise Changed(f'File size changed: {name}')
        self.check()
        return data

    @contextmanager
    def writer(self, name, *, expected, mode=None, check=None, digest=None, validate=None, prefix='.pending-'):
        """Write privately, then commit against the caller's original observation."""
        self.check()
        with _prior(self.fd, name, expected) as (old, original_digest):
            temporary = _leaf(prefix + secrets.token_hex(16) + '.partial')
            flags = _FILE | os.O_RDWR | os.O_CREAT | os.O_EXCL
            fd = os.open(temporary, flags, 0o600, dir_fd=self.fd)
            with os.fdopen(fd, 'w+b') as output:
                retain = False
                try:
                    pending = _Pending(output)
                    yield pending
                    output.flush()
                    if mode is not None:
                        os.fchmod(fd, mode)
                    written = os.fstat(fd)
                    self.verify(temporary, written)
                    _regular(temporary, written)
                    if validate is not None:
                        validate(output, written.st_size)
                        require(temporary, written, os.fstat(fd))
                    os.fsync(fd)
                    staged = fingerprint(fd, written.st_size)
                    if digest is not None and staged != digest:
                        raise Changed(f'{name} changed during staging')
                    if check is not None:
                        check()
                    self.check()
                    self.verify(name, expected)
                    require(temporary, written, os.fstat(fd))
                    self.verify(temporary, written)
                    rename(self.fd, temporary, self.fd, name, NOREPLACE if old is None else EXCHANGE)
                    displaced = None
                    try:
                        displaced = self.info(temporary)
                        if check is not None:
                            check()
                        self.check()
                        after = _check_moved(self.fd, name, fd, written, staged)
                        if old is not None:
                            previous = _check_moved(self.fd, temporary, old, expected, original_digest)
                        self.verify(name, after)
                    except BaseException as change:
                        try:
                            _undo(self.fd, name, temporary, fd, written, staged, displaced, old is not None)
                        except BaseException as rollback:
                            retain = True
                            raise Changed(f'Inspect {self.path / name} and {self.path / temporary}. '
                                          f'Publication changed: {change}. Undo failed: {rollback}') from change
                        raise
                except BaseException as primary:
                    if retain:
                        raise
                    try:
                        info = self.info(temporary)
                        if info is not None:
                            require(temporary, os.fstat(fd), info)
                            os.unlink(temporary, dir_fd=self.fd)
                    except BaseException as cleanup:
                        primary.add_note(f'Check retained {self.path / temporary}. Cleanup failed: {cleanup}')
                    raise
                try:
                    if old is not None:
                        self.verify(temporary, previous)
                        os.unlink(temporary, dir_fd=self.fd)
                    os.fsync(self.fd)
                    self.check()
                    self.verify(name, after)
                    pending.published = after
                except (OSError, ValueError) as error:
                    raise PublicationUncertain(getattr(error, 'errno', None) or errno.EIO,
                                               f'Publication of {name} needs readback: {error}', name) from error

    def write(self, name, data, *, expected, **kwargs):
        with self.writer(name, expected=expected, digest=sha256(data).digest(), **kwargs) as pending:
            if pending.stream.write(data) != len(data):
                raise OSError(f'Incomplete write: {name}')
        return pending.published


@contextmanager
def directory(path, *, create=False, lock=None):
    path = Path(path).absolute()
    fd = _walk(path, create)
    try:
        if lock is not None:
            fcntl.flock(fd, lock | fcntl.LOCK_NB)
        folder = Directory(fd, path)
        folder.check()
        yield folder
    finally:
        os.close(fd)


def read(path, limit=None, *, single=True):
    path = Path(path)
    with directory(path.parent) as parent:
        return parent.read(path.name, limit, single=single)


class Snapshot:
    """One optional local document. Hold its observed version across an edit."""

    def __init__(self, path):
        self.path = Path(path).absolute()
        self.parent = self.entry = self.data = None
        with ExitStack() as held:
            try:
                folder = held.enter_context(directory(self.path.parent))
            except FileNotFoundError:
                return
            self.parent = folder.original
            self.entry = folder.info(self.path.name)
            if self.entry is not None:
                self.data = folder.read(self.path.name, expected=self.entry)

    def publish(self, data, *, backup=None):
        name = self.path.name
        with directory(self.path.parent, lock=fcntl.LOCK_EX, create=self.parent is None) as folder:
            if self.parent is not None and self.parent != folder.original:
                raise Changed(f'Folder changed since reading {self.path}')

            def original():
                folder.verify(name, self.entry)

            original()
            check = None
            if backup is not None and self.data is not None:
                saved = folder.info(backup)
                if saved is None:
                    saved = folder.write(backup, self.data, expected=None, check=original)
                else:
                    # Keep the first pre-migration copy across subsequent edits.
                    _regular(backup, saved)

                def check():
                    folder.verify(backup, saved)

            return folder.write(name, data, expected=self.entry, check=check)


def scan(fd, visit=None, *, limit=100_000):
    """Collect a no-follow tree snapshot. Scan and stat errors are fatal."""
    pins = {'.': os.fstat(fd)}

    def descend(parent, prefix, before):
        with os.scandir(parent) as entries:
            for entry in entries:
                relative = prefix + entry.name
                if len(pins) >= limit or relative in pins:
                    raise ValueError('Inventory entry limit exceeded or repeated entry')
                info = os.stat(entry.name, dir_fd=parent, follow_symlinks=False)
                pins[relative] = info
                if visit is not None:
                    visit(parent, entry.name, relative, info)
                if stat.S_ISDIR(info.st_mode):
                    child = _open_dir(parent, entry.name, os.O_RDONLY)
                    try:
                        require(relative, info, os.fstat(child))
                        descend(child, relative + '/', info)
                    finally:
                        os.close(child)
                require(relative, info, info_at(parent, entry.name))
        require(prefix or '.', before, os.fstat(parent))

    descend(fd, '', pins['.'])
    return pins


def verify_tree(fd, pins, *, moved=False):
    """Recheck every name, including entries visited early in a long scan."""
    actual = scan(fd, limit=len(pins) + 1)
    if actual.keys() != pins.keys():
        raise Changed('Directory inventory changed')
    for name, before in pins.items():
        require(name, before, actual[name], moved=moved and name == '.')


def populate(folder, files):
    """Populate an inactive, empty directory. Never reopen a leaf to write it."""
    tree = {}
    pins = {}
    for path, payload in files.items():
        parts = path.split('/')
        branch = tree
        for part in parts[:-1]:
            branch = branch.setdefault(_leaf(part), {})
            if not isinstance(branch, dict):
                raise ValueError(f'Conflicting file and directory: {path}')
        if _leaf(parts[-1]) in branch:
            raise ValueError(f'Conflicting destination: {path}')
        branch[parts[-1]] = payload

    def fill(parent, children, prefix):
        if os.listdir(parent.fd):
            raise Changed('New installation directory is not empty')
        for name, item in children.items():
            if isinstance(item, dict):
                with parent.child(name, create=True, exclusive=True) as child:
                    fill(child, item, prefix + name + '/')
                    child.check()
                    pins[prefix + name] = os.fstat(child.fd)
                continue
            flags = _FILE | os.O_RDWR | os.O_EXCL | os.O_CREAT
            with os.fdopen(os.open(name, flags, 0o600, dir_fd=parent.fd), 'w+b') as output:
                if output.write(item) != len(item):
                    raise OSError(f'Incomplete installation write: {name}')
                output.flush()
                fd = output.fileno()
                info = _regular(name, os.fstat(fd))
                os.fsync(fd)
                _check_moved(parent.fd, name, fd, info, sha256(item).digest())
                parent.verify(name, info)
                pins[prefix + name] = info
        if set(os.listdir(parent.fd)) != children.keys():
            raise Changed('Unexpected entries in new installation')
        os.fsync(parent.fd)

    folder.check()
    fill(folder, tree, '')
    pins['.'] = os.fstat(folder.fd)
    verify_tree(folder.fd, pins)
    folder.check()
    return pins


def remove_tree(parent, name, pins, *, check=None):
    """Remove only the checked set, never an unlisted addition or a redirect."""
    def remove(fd, component, relative):
        expected = pins[relative]
        with detached(fd, component, expected) as (temporary, moved):
            if stat.S_ISDIR(expected.st_mode):
                child = _open_dir(fd, temporary, os.O_RDONLY)
                try:
                    require(relative, moved, os.fstat(child))
                    if relative == '.':
                        verify_tree(child, pins, moved=True)
                        if check is not None:
                            check()
                    for leaf in os.listdir(child):
                        key = leaf if relative == '.' else relative + '/' + leaf
                        if key not in pins:
                            raise Changed(f'Unexpected entry during removal: {key}')
                        remove(child, leaf, key)
                    require(relative, os.fstat(child), info_at(fd, temporary))
                    os.rmdir(temporary, dir_fd=fd)
                finally:
                    os.close(child)
            else:
                require(relative, moved, info_at(fd, temporary))
                os.unlink(temporary, dir_fd=fd)

    parent.check()
    remove(parent.fd, name, '.')
    os.fsync(parent.fd)
