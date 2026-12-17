"""Policy parser over an injected owning recvmsg result, never a real syscall.
Ancillary tuples already have native cmsghdr headers decoded by the IO shim.
ABI constants/byte order are explicit configuration, not host verification.
IO owns every kernel allocation until transfer; discard(message) uses its own
allocation registry, never numbers guessed from malformed ancillary bytes.
"""
from dataclasses import dataclass
import math
from .ancillary_receiver import AncillaryPacket
from .cleanup_diagnostics import CleanupDiagnostic
from .launch_boundary import hex_digest

@dataclass(frozen=True)
class NativeMessage:
    payload: bytes
    ancillary: tuple
    flags: int
    peer_binding: str
    owned_fds: tuple

class OwningAncillaryPort:
    def __init__(self,io,*,rights_level,rights_type,byteorder):
        if type(rights_level) is not int or type(rights_type) is not int or byteorder not in ('little','big'):
            raise ValueError('Explicit ABI configuration required')
        self.io=io;self.level=rights_level;self.kind=rights_type;self.order=byteorder
        self.used=False;self.message=None;self.packet=None;self.discarded=False;self.cleanup=[]

    def receive(self,max_bytes,max_fds,deadline):
        if self.used:raise RuntimeError('Single-use owning receive')
        self.used=True
        if (type(max_bytes) is not int or not 0<max_bytes<=4096 or type(max_fds) is not int or
            not 0<max_fds<=16 or type(deadline) not in (int,float) or not math.isfinite(deadline)):
            raise ValueError('Invalid receive limits')
        message=None
        try:
            # Shim must enforce kernel limits/CLOEXEC/deadline before returning.
            message=self.io.receive_owned(max_bytes,max_fds,deadline)
            self.message=message
            if (type(message) is not NativeMessage or type(message.payload) is not bytes or
                not 0<len(message.payload)<=max_bytes or type(message.flags) is not int or message.flags!=0 or
                not hex_digest(message.peer_binding) or type(message.ancillary) is not tuple or len(message.ancillary)!=1):
                raise ValueError('Invalid/truncated ancillary message')
            c=message.ancillary[0]
            if (type(c) is not tuple or len(c)!=3 or type(c[0]) is not int or type(c[1]) is not int or
                c[:2]!=(self.level,self.kind) or type(c[2]) is not bytes or
                not 0<len(c[2])<=max_fds*4 or len(c[2])%4):raise ValueError('Invalid rights control data')
            fds=tuple(int.from_bytes(c[2][n:n+4],self.order,signed=True) for n in range(0,len(c[2]),4))
            if (any(fd<3 for fd in fds) or len(set(fds))!=len(fds) or
                type(message.owned_fds) is not tuple or any(type(fd) is not int for fd in message.owned_fds) or
                message.owned_fds!=fds):raise ValueError('Descriptor allocation mismatch')
            self.packet=AncillaryPacket(message.payload,fds,message.peer_binding,False)
            return self.packet
        except Exception:
            if message is not None:self._discard()
            raise

    def _discard(self):
        if self.discarded:return
        self.discarded=True
        try:self.io.discard(self.message)
        except Exception as exc:self.cleanup.append(type(exc).__name__)

    def discard(self,packet):
        if self.packet is None or packet is not self.packet:raise ValueError('Foreign packet cleanup')
        self._discard()
    def _owned(self,fd):
        if self.discarded or self.packet is None or fd not in self.packet.descriptors:raise ValueError('Unowned descriptor query')
    def get_blocking(self,fd):self._owned(fd);return self.io.get_blocking(fd)
    def get_inheritable(self,fd):self._owned(fd);return self.io.get_inheritable(fd)
    def access(self,fd):self._owned(fd);return self.io.access(fd)
    def cleanup_diagnostic(self):return CleanupDiagnostic(tuple(self.cleanup))
