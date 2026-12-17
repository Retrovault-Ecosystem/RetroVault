"""Local pre-admission messages for the managed Library stream.

The GUI never selects a service, executable, core path or worker. The installed
manager owns the approved catalog, independent staging, ticket and supervision.
After the ticket exchange the same connection carries the existing D1 protocol.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import PurePosixPath
import socket
import struct

from .core_acquisition import PinnedCoreArtifact
from .core_profiles import CoreBuildPin, core_profile_for
from .launch_boundary import hex_digest
from .library_admission import CartridgeTemplate, LibraryTicket, MAX_TEMPLATE, canonical, document
from .library_stream import LibraryStream, remaining
from .models import Limits


_HEADER = struct.Struct('!I')
_CREDENTIALS = struct.Struct('3i')
_CAP = MAX_TEMPLATE + 4096
_PLATFORMS = ('platform.nintendo.nes', 'platform.nintendo.snes')


def peer_credentials(connection):
    if connection.family != socket.AF_UNIX or connection.type != socket.SOCK_STREAM:
        raise ValueError('Expected a local Library stream.')
    raw = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _CREDENTIALS.size)
    pid, uid, gid = _CREDENTIALS.unpack(raw)
    if pid <= 0 or uid < 0 or gid < 0:
        raise PermissionError('Unknown local Library peer.')
    return pid, uid, gid


def _read(connection, count, deadline):
    data = bytearray()
    while len(data) < count:
        connection.settimeout(remaining(deadline))
        block = connection.recv(min(65536, count - len(data)))
        if not block:
            raise ConnectionError('The managed Library connection closed early.')
        data.extend(block)
    remaining(deadline)
    return bytes(data)


def receive(connection, deadline):
    size, = _HEADER.unpack(_read(connection, _HEADER.size, deadline))
    if not 0 < size <= _CAP:
        raise ValueError('Invalid desktop message size.')
    return document(_read(connection, size, deadline), _CAP)


def send(connection, record, deadline, payload=None):
    raw = canonical(record)
    if len(raw) > _CAP:
        raise ValueError('Desktop message is too large.')
    connection.settimeout(remaining(deadline))
    connection.sendall(_HEADER.pack(len(raw)) + raw)
    if payload is not None:
        connection.settimeout(remaining(deadline))
        connection.sendall(payload)
    remaining(deadline)


def platform_profile(platform):
    if platform not in _PLATFORMS:
        raise ValueError('The managed Libretro runtime is unavailable for this console.')
    return core_profile_for(platform)


@dataclass(frozen=True)
class CoreStatus:
    platform: str
    state: str
    build: CoreBuildPin | None

    def __post_init__(self):
        profile = platform_profile(self.platform)
        if self.state == 'unavailable' and self.build is None:
            return
        if self.state not in ('offered', 'pending', 'ready') or type(self.build) is not CoreBuildPin:
            raise ValueError('Invalid managed core status.')
        profile.verify_build(self.build.artifact, self.build)

    @classmethod
    def decode(cls, row, platform):
        try:
            build = row['build']
            if build is not None:
                build = CoreBuildPin(PinnedCoreArtifact(**build['artifact']), build['source_commit'],
                                     build['manifest_sha256'])
            result = cls(platform, row['state'], build)
        except (TypeError, KeyError) as exc:
            raise ValueError('Malformed managed core offer.') from exc
        if canonical(row) != canonical(asdict(result)):
            raise ValueError('The approved core does not match this console.')
        return result


@dataclass(frozen=True)
class Cartridge:
    """Opaque candidate identity and bounded bytes. No host pathname crosses the socket."""
    candidate_sha256: str
    suffix: str
    data: bytes

    def metadata(self):
        return dict(candidate=self.candidate_sha256, suffix=self.suffix,
                    size=len(self.data), sha256=sha256(self.data).hexdigest())

    def verify(self, status, ticket, template):
        if type(ticket) is not LibraryTicket or type(template) is not CartridgeTemplate:
            raise ValueError('Missing installed Library admission.')
        ticket.verify_template(template)
        request = template.request
        if (status.state != 'ready' or request.platform_id != status.platform
                or request.approved_build != status.build or ticket.candidate_sha256 != self.candidate_sha256
                or PurePosixPath(request.content_path).suffix.lower() != self.suffix
                or template.content_bytes != len(self.data)
                or request.content_sha256 != sha256(self.data).hexdigest()):
            raise ValueError('The manager approved a different build or cartridge.')


def request(operation, platform, **fields):
    platform_profile(platform)
    return dict(version=1, operation=operation, platform=platform, **fields)


def exchange(connection, message, deadline, payload=None):
    send(connection, message, deadline, payload)
    reply = receive(connection, deadline)
    if reply.keys() != {'request', 'result'} or reply['request'] != sha256(canonical(message)).hexdigest():
        raise ValueError('Unrelated managed Library response.')
    if reply['result'] is None:
        raise ValueError('The manager declined this request. Check core availability in Settings.')
    return reply['result']


def serve_connection(connection, manager, deadline):
    """Manager-side adapter for one already accepted local connection.

    The caller owns the connection, access policy, independently verified builds
    and held installation. prepare() is a context manager. It must clean up even
    on disconnect and must not start the core before the D1 admission exchange.
    """
    peer = peer_credentials(connection)
    if manager.authorized(peer) is not True:
        raise PermissionError('The desktop peer is not authorized.')
    row = receive(connection, deadline)
    op = row.get('operation')
    platform = row.get('platform')
    profile = platform_profile(platform)
    key = sha256(canonical(row)).hexdigest()

    def reply(result):
        send(connection, dict(request=key, result=result), deadline)

    current = manager.status(peer, platform)
    if type(current) is not CoreStatus or current.platform != platform:
        raise ValueError('Unexpected installed catalog entry.')
    if op == 'status' and canonical(row) == canonical(request(op, platform)):
        return reply(asdict(current))
    if current.build is None:
        return reply(None)
    expected = request(op, platform, build=asdict(current.build))
    if op == 'download' and current.state == 'offered' and canonical(row) == canonical(expected):
        if manager.request_download(peer, current) is True:
            return reply(asdict(CoreStatus(platform, 'pending', current.build)))
        return reply(None)
    meta = row.get('cartridge')
    if (op != 'play' or current.state != 'ready' or type(meta) is not dict
            or canonical(row) != canonical(dict(expected, cartridge=meta))
            or meta.keys() != {'candidate', 'suffix', 'size', 'sha256'}
            or not hex_digest(meta['candidate']) or not hex_digest(meta['sha256'])
            or type(meta['suffix']) is not str or meta['suffix'] not in profile.content_suffixes
            or type(meta['size']) is not int or not 0 < meta['size'] <= Limits().rom_bytes):
        return reply(None)
    cart = Cartridge(meta['candidate'], meta['suffix'], _read(connection, meta['size'], deadline))
    if cart.metadata() != meta:
        return reply(None)
    with manager.prepare(peer, current, cart, deadline) as held:
        cart.verify(current, held.ticket, held.template)
        reply(dict(ticket=asdict(held.ticket), template=document(held.template.raw)))
        fd = connection.fileno()
        stream = LibraryStream(fd, fd, held.ticket.sha256, manager=True)
        _, fields, _ = stream.receive({'RESERVE'}, deadline)
        if fields != {'candidate_sha256': cart.candidate_sha256}:
            raise ValueError('Unexpected desktop reservation.')
        return held.serve(stream, deadline)
