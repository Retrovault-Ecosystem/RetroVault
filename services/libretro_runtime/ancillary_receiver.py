"""Single-message FD-provider policy over an injected owning recvmsg port.

No socket or native ancillary parser. Port receive(max_bytes,max_fds,deadline)
must bound kernel buffers, retain all allocations on exception, use CLOEXEC at
receipt, and return exclusively owned descriptors. discard(packet) must release
all allocations even for malformed/truncated packets, without guessed closes.
Packet framing requires a dedicated message-oriented authenticated FD channel;
it is not the length-prefixed control stream.
"""
from dataclasses import dataclass,asdict
import math
from .metadata_codec import TransferMetadata
from .authenticated_channel import bounded
from .receiver_adoption import ReceivedBundle
from .cleanup_diagnostics import CleanupDiagnostic,read_cleanup

@dataclass(frozen=True)
class AncillaryPacket:
    payload: bytes
    descriptors: tuple
    peer_binding: str
    truncated: bool

class AncillaryReceiver:
    def __init__(self,port,peer_binding,clock):
        from .launch_boundary import hex_digest
        if not hex_digest(peer_binding):raise ValueError('Pinned peer binding required')
        self.port=port;self.peer_binding=peer_binding;self.clock=clock
        self.used=False;self.bundle=None;self.packet=None;self.discarded=False;self.cleanup=[]

    def receive(self,metadata):
        if self.used:raise RuntimeError('Single-use FD receiver')
        self.used=True
        if type(metadata) is not TransferMetadata or metadata.roles!=('stdin','stdout','stderr'):
            raise ValueError('Exact verified transfer metadata required')
        expected=bounded(asdict(metadata));start=self.clock()
        if type(start) not in (int,float) or not math.isfinite(start) or start<0:raise ValueError('Invalid clock')
        packet=None
        try:
            packet=self.port.receive(4096,16,start+1.)
            now=self.clock()
            if type(now) not in (int,float) or not math.isfinite(now) or not start<=now<start+1.:
                raise RuntimeError('Receive deadline')
            if (type(packet) is not AncillaryPacket or packet.truncated is not False or
                type(packet.payload) is not bytes or packet.payload!=expected or
                packet.peer_binding!=self.peer_binding or type(packet.descriptors) is not tuple or
                len(packet.descriptors)!=3 or any(type(fd) is not int or fd<3 for fd in packet.descriptors) or
                len(set(packet.descriptors))!=3):raise ValueError('Invalid ancillary transfer')
            for fd,access in zip(packet.descriptors,('write','read','read')):
                if (self.port.get_blocking(fd) is not False or self.port.get_inheritable(fd) is not False or
                    self.port.access(fd)!=access):raise ValueError('Descriptor flags/role mismatch')
            self.packet=packet
            self.bundle=ReceivedBundle(metadata.identity,metadata.transfer_id,packet.descriptors,metadata.proof_digest)
            return self.bundle
        except Exception:
            if packet is not None:self._discard(packet)
            raise

    def _discard(self,packet):
        if self.discarded:return
        self.discarded=True
        try:self.port.discard(packet)
        except Exception as exc:self.cleanup.append(type(exc).__name__)

    def discard(self,bundle):
        # CodecReceiver calls this only before adoption; after adoption the
        # DescriptorTransfer/transport owner must close, never this provider.
        if bundle is not self.bundle or self.packet is None:raise ValueError('Foreign bundle')
        self._discard(self.packet)

    def cleanup_diagnostic(self):
        errors=tuple(self.cleanup)+tuple('port: '+x for x in read_cleanup(self.port))
        return CleanupDiagnostic(tuple(x[:256] for x in errors[:7])+
                                 (('Additional cleanup diagnostics omitted',) if len(errors)>7 else ()))
