"""Read selected media in a short-lived, resource-limited helper.

The helper receives only a read-only file on stdin. It has no extraction directory,
does not follow links and never interprets archive member names as local paths.
Output is a JSON index or a bounded sequence of selected file bytes in index order.
"""
import ctypes as c
import json
import os
import resource
import stat
import sys

MAX_FILES = 20_000
MAX_INDEX = 12 * 1024 * 1024
MAX_BATCH = 512 * 1024 * 1024
MAX_MEMBER = 128 * 1024 * 1024
MAX_CONTENT = 32 * 1024**3
PACKS = {'.7z': ('7zip',), '.zip': ('zip_seekable',), '.rar': ('rar', 'rar5')}


def check_name(name):
    if (not isinstance(name, str) or not name or len(name.encode()) > 1024
            or not name.isprintable() or ':' in name or '\\' in name
            or any(part in ('', '.', '..') for part in name.split('/'))):
        raise ValueError('Unsafe filename in this collection.')


def _read(suffix, wanted):
    archive = c.CDLL('libarchive.so.13')
    ptr = c.c_void_p

    def function(name, result=c.c_int, *extra):
        fn = getattr(archive, 'archive_' + name)
        fn.argtypes = [ptr, *extra]
        fn.restype = result
        return fn

    archive.archive_read_new.argtypes = []
    archive.archive_read_new.restype = ptr
    open_fd = function('read_open_fd', c.c_int, c.c_int, c.c_size_t)
    next_header = function('read_next_header', c.c_int, c.POINTER(ptr))
    pathname = function('entry_pathname_utf8', c.c_char_p)
    filetype = function('entry_filetype', c.c_uint)
    hardlink = function('entry_hardlink', ptr)
    symlink = function('entry_symlink', ptr)
    encrypted = function('entry_is_encrypted')
    specified = function('entry_size_is_set')
    size = function('entry_size', c.c_int64)
    read = function('read_data', c.c_ssize_t, ptr, c.c_size_t)
    free = function('read_free')
    handle = archive.archive_read_new()
    if not handle:
        raise ValueError
    try:
        for kind in PACKS[suffix]:
            if function('read_support_format_' + kind)(handle):
                raise ValueError
        if open_fd(handle, 0, 65536):
            raise ValueError
        header = ptr()
        block = c.create_string_buffer(65536)
        seen, rows = set(), []
        total = sent = 0
        for n in range(MAX_FILES + 1):
            status = next_header(handle, c.byref(header))
            if status == 1:  # ARCHIVE_EOF
                break
            if status or n == MAX_FILES or not header or encrypted(header) or symlink(header) or hardlink(header):
                raise ValueError
            name = (pathname(header) or b'').decode('utf-8')
            kind = filetype(header)
            if kind == stat.S_IFDIR:
                check_name(name.removesuffix('/'))
                continue
            check_name(name)
            length = size(header)
            total += length
            if (kind != stat.S_IFREG or not specified(header) or length < 0 or total > MAX_CONTENT
                    or name in seen):
                raise ValueError
            seen.add(name)
            index = len(rows)
            rows.append((name, length))
            if index not in wanted:
                continue
            sent += length
            if sent > MAX_BATCH or not 0 < length <= MAX_MEMBER:
                raise ValueError
            remaining = length
            while remaining:
                count = read(handle, block, min(remaining, len(block)))
                if not 0 < count <= remaining:
                    raise ValueError
                sys.stdout.buffer.write(block.raw[:count])
                remaining -= count
            if read(handle, block, 1) != 0:
                raise ValueError
        if not rows or not wanted.issubset(range(len(rows))):
            raise ValueError
        if not wanted:
            data = json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()
            if len(data) > MAX_INDEX:
                raise ValueError
            sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    finally:
        free(handle)


def _main():
    if not stat.S_ISREG(os.fstat(0).st_mode):
        return 2
    for key, ceiling in ((resource.RLIMIT_CORE, 0), (resource.RLIMIT_CPU, 100),
                         (resource.RLIMIT_AS, 768 * 1024 * 1024), (resource.RLIMIT_FSIZE, MAX_BATCH),
                         (resource.RLIMIT_NOFILE, 32)):
        hard = resource.getrlimit(key)[1]
        value = min(ceiling, hard) if hard != resource.RLIM_INFINITY else ceiling
        resource.setrlimit(key, (value, value))
    try:
        _read(sys.argv[1], {int(n) for n in sys.argv[2:]})
    except (OSError, AttributeError):
        return 3
    except Exception:
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(_main())
