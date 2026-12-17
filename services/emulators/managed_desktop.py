"""Socket client for deployments with a separate system-owned Library manager."""

from dataclasses import asdict
from hashlib import sha256
import os
from pathlib import Path
import socket
import stat
from time import monotonic_ns

from config.paths import data_home
from services.libretro_runtime.desktop_link import (
    Cartridge, CoreStatus, exchange, peer_credentials, platform_profile, request,
)
from services.libretro_runtime.library_admission import CartridgeTemplate, LibraryTicket, canonical
from services.libretro_runtime.library_lease import EditionLease
from services.libretro_runtime.library_manager import AdmittedLibraryAuthority
from services.libretro_runtime.library_runtime import ManagedLibraryRuntime
from services.libretro_runtime.library_stream import LibraryStream, remaining
from services.libretro_runtime.linux_backing_store import _open_regular_source, _source_identity
from services.libretro_runtime.models import Limits
from services.libretro_runtime.save_storage import DirectSaveStore


_SOCKET = Path('/run/retrovault/library.sock')
_OFFLINE = ('The managed Libretro runtime is unavailable. '
            'The desktop manager must be installed and running.')


def _manager_connection(deadline):
    """Only the system-owned local manager can supply an installation ticket."""
    try:
        directory = _SOCKET.parent.lstat()
        endpoint = _SOCKET.lstat()
        if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != 0 or directory.st_mode & 0o022
                or not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != 0):
            raise ValueError('The managed Libretro socket is not trusted.')
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            connection.settimeout(remaining(deadline))
            connection.connect(str(_SOCKET))
            if (peer_credentials(connection)[1] != 0 or not os.path.samestat(endpoint, _SOCKET.lstat())
                    or not os.path.samestat(directory, _SOCKET.parent.lstat())):
                raise ValueError('The managed Libretro peer changed or is not trusted.')
            return connection
        except BaseException:
            connection.close()
            raise
    except OSError as exc:
        raise ValueError(_OFFLINE) from exc


def _private_tree(root):
    """Create only missing components. Never follow links or change existing permissions."""
    if root.anchor != '/' or '..' in root.parts:
        raise ValueError('Use an absolute local data directory for direct saves.')
    flags = os.O_DIRECTORY | os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open('/', flags)
    uid = os.geteuid()
    try:
        for part in root.parts[1:]:
            parent = os.fstat(fd)
            sticky = parent.st_uid == 0 and parent.st_mode & stat.S_ISVTX
            if parent.st_uid not in (0, uid) or (parent.st_mode & 0o022 and not sticky):
                raise PermissionError('Untrusted direct-save parent directory.')
            try:
                os.mkdir(part, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
            previous, fd = fd, os.open(part, flags, dir_fd=fd)
            os.close(previous)
        info = os.fstat(fd)
        if info.st_uid != uid or info.st_mode & 0o077:
            raise PermissionError('Direct saves need a private user-owned directory.')
    finally:
        os.close(fd)


def _cartridge(candidate):
    with _open_regular_source(candidate.content.path) as (fd, initial):
        if not 0 < initial.st_size <= Limits().rom_bytes:
            raise ValueError('Cartridge size is outside the managed runtime limit.')
        data = os.pread(fd, initial.st_size, 0)
        if (len(data) != initial.st_size or sha256(data).hexdigest() != candidate.content.sha256
                or _source_identity(initial) != _source_identity(os.fstat(fd))):
            raise ValueError('The selected cartridge changed before admission.')
    return Cartridge(candidate.sha256, Path(candidate.content.path).suffix.lower(), data)


class _DesktopAuthority:
    def __init__(self, root, connect):
        self.root = root
        self.connect = connect
        self.offers = {}
        self.connection = None

    def status(self, platform):
        self.offers.pop(platform, None)
        message = request('status', platform)
        deadline = monotonic_ns() + 250_000_000
        with self.connect(deadline) as channel:
            current = CoreStatus.decode(exchange(channel, message, deadline), platform)
        self.offers[platform] = current
        return current

    def approved_core(self, platform_id):
        status = self.status(platform_id)
        if status.state != 'ready':
            raise ValueError(_description(status))
        return status.build.artifact

    def reserve(self, candidate, deadline_ns):
        platform = candidate.platform_id
        status = self.offers.get(platform)
        if (self.connection is not None or status is None or status.state != 'ready'
                or status.build.artifact != candidate.core or candidate.content.archive_member):
            raise ValueError('No current managed admission for this cartridge.')
        cart = _cartridge(candidate)
        for path in (self.root, self.root/'saves', self.root/'leases'):
            _private_tree(path)
        message = request('play', platform, build=asdict(status.build), cartridge=cart.metadata())
        channel = self.connect(deadline_ns)
        try:
            reply = exchange(channel, message, deadline_ns, cart.data)
            if type(reply) is not dict or reply.keys() != {'ticket', 'template'}:
                raise ValueError('Incomplete desktop admission.')
            try:
                ticket = LibraryTicket(**reply['ticket'])
                template = CartridgeTemplate.decode(canonical(reply['template']), ticket.template_sha256)
            except (TypeError, KeyError, AttributeError) as exc:
                raise ValueError('Invalid desktop admission.') from exc
            cart.verify(status, ticket, template)

            def attach(held, deadline):
                remaining(deadline)
                if held != ticket:
                    raise ValueError('The approved Library ticket changed.')
                return LibraryStream(channel.fileno(), channel.fileno(), ticket.sha256)

            authority = AdmittedLibraryAuthority(ticket, template, connect=attach,
                                                 lease=EditionLease(self.root/'leases'))
            run = authority.reserve(candidate, deadline_ns)
            self.connection = channel  # LibraryStream borrows the authenticated socket.
            return run
        except BaseException:
            channel.close()
            raise


def _description(status):
    name = platform_profile(status.platform).library_name
    return {
        'ready': f'{name} is installed and verified by the manager.',
        'offered': f'Download {name} in Managed Libretro settings before playing.',
        'pending': f'{name} was requested. Check availability again after installation.',
        'unavailable': f'The manager has no approved {name} build.',
    }[status.state]


class DesktopLibraryRuntime(ManagedLibraryRuntime):
    """Reuse a persistent private store and a fresh authority per managed Play."""

    def __init__(self):
        root = data_home()/'retrovault'/'libretro'
        self._desktop = _DesktopAuthority(root, _manager_connection)
        super().__init__(self._desktop, save_store=DirectSaveStore(root/'saves'))

    def desktop_status(self, platform):
        status = self._desktop.status(platform)
        return status.state == 'ready', _description(status)

    def can_request_core(self, platform):
        offer = self._desktop.offers.get(platform)
        return offer is not None and offer.state == 'offered'

    def request_core(self, platform):
        if not self.can_request_core(platform):
            raise ValueError('Check the current download offer first.')
        offer = self._desktop.offers.pop(platform)
        message = request('download', platform, build=asdict(offer.build))
        deadline = monotonic_ns() + 1_000_000_000
        with self._desktop.connect(deadline) as channel:
            reply = CoreStatus.decode(exchange(channel, message, deadline), platform)
        if reply.build != offer.build or reply.state != 'pending':
            raise ValueError('The requested download could not be confirmed.')
        return _description(reply)

    def process_running(self):
        with self._lock:
            active = super().process_running()
            if not active and self._desktop.connection is not None:
                self._desktop.connection.close()
                self._desktop.connection = None
            return active
