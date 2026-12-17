"""Enforcement probes for a disposable D1 worker and its private save mount."""

from contextlib import ExitStack
import errno
import mmap
import os
import resource
import stat

from .models import Limits


_SAVE_NAMES = ('.d1-resource-limit-a', '.d1-resource-limit-b')


def _address_space(memory_bytes: int) -> dict:
    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    if (soft, hard) != (memory_bytes, memory_bytes):
        raise ValueError('Fixture address-space limits do not match the plan.')

    # PROT_NONE requests an address range without faulting in resident pages.
    try:
        unexpected = mmap.mmap(-1, memory_bytes + mmap.PAGESIZE,
                               flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS, prot=0)
    except OSError as exc:
        if exc.errno != errno.ENOMEM:
            raise
        denied = exc.errno
    else:
        unexpected.close()
        raise ValueError('Fixture accepted a mapping larger than RLIMIT_AS.')
    return {
        'address_space_soft_bytes': soft,
        'address_space_hard_bytes': hard,
        'address_space_overlimit_errno': denied,
    }


def _save_mount(storage_bytes: int) -> dict:
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    with ExitStack() as handles:
        private = os.open('/d1', directory_flags)
        handles.callback(os.close, private)
        save = os.open('save', directory_flags, dir_fd=private)
        handles.callback(os.close, save)
        before = os.fstatvfs(save)
        capacity = before.f_blocks * before.f_frsize
        available = before.f_bavail * before.f_frsize
        per_file = storage_bytes // len(_SAVE_NAMES)
        if (os.fstat(save).st_dev == os.fstat(private).st_dev
                or before.f_flag & os.ST_RDONLY or before.f_frsize != mmap.PAGESIZE
                or per_file % before.f_frsize
                or capacity != storage_bytes or available != storage_bytes):
            raise ValueError('Fixture requires an empty, separate writable save mount at the exact limit.')

        file_flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        descriptors = []
        with ExitStack() as files:
            for name in _SAVE_NAMES:
                fd = os.open(name, file_flags, 0o600, dir_fd=save)
                files.callback(os.unlink, name, dir_fd=save)
                files.callback(os.close, fd)
                os.posix_fallocate(fd, 0, per_file)
                descriptors.append(fd)
            full = os.fstatvfs(save)
            if full.f_bavail != 0:
                raise ValueError('Aggregate fixture files did not fill the save mount.')
            try:
                os.posix_fallocate(descriptors[-1], per_file, full.f_frsize)
            except OSError as exc:
                if exc.errno != errno.ENOSPC:
                    raise
                denied = exc.errno
            else:
                raise ValueError('The save mount accepted allocation beyond its capacity.')

            allocated = []
            for fd in descriptors:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_size != per_file
                        or info.st_blocks * 512 != per_file):
                    raise ValueError('Fixture save allocation or length differed from the expected share.')
                allocated.append(info.st_blocks * 512)

        after = os.fstatvfs(save)
        reclaimed = after.f_bavail * after.f_frsize
        if after.f_blocks * after.f_frsize != capacity or reclaimed != available:
            raise ValueError('Fixture save mount did not recover its initial capacity.')
        for name in _SAVE_NAMES:
            try:
                os.stat(name, dir_fd=save, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise ValueError('A fixture save file survived cleanup.')

    return {
        'save_capacity_bytes': capacity,
        'save_available_before_bytes': available,
        'save_allocated_file_bytes': allocated,
        'save_available_at_limit_bytes': full.f_bavail * full.f_frsize,
        'save_overlimit_errno': denied,
        'save_available_after_bytes': reclaimed,
        'save_probe_files_removed': True,
    }


def measure_limits(*, memory_bytes: int, storage_bytes: int) -> dict:
    """Measure per-process address space and aggregate private save allocation."""
    limits = Limits()
    if (type(memory_bytes) is not int or memory_bytes != limits.memory_bytes
            or type(storage_bytes) is not int or storage_bytes != limits.storage_bytes):
        raise ValueError('Fixture requires the exact D1 memory and storage budgets.')
    if os.getpid() != 1 or not os.statvfs('/').f_flag & os.ST_RDONLY:
        raise ValueError('Resource fixture requires PID 1 and a read-only private root.')

    return _address_space(memory_bytes) | _save_mount(storage_bytes)
