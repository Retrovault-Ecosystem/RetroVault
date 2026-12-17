"""Explicit socket adapters. Construction/operations require separate runtime approval.
No import-time sockets, credential probes or default production wiring.
"""
import array
from .socket_io import SocketIO
from .ancillary_port import NativeMessage
from .ancillary_port import OwningAncillaryPort
from .cleanup_diagnostics import CleanupDiagnostic, read_cleanup

class DiagnosticOwningPort(OwningAncillaryPort):
    """Preserve shim cleanup even when receive raises before a message exists."""
    def cleanup_diagnostic(self):
        errors=tuple(self.cleanup)+read_cleanup(self.io)
        return CleanupDiagnostic(errors[:7]+(('additional cleanup errors',) if len(errors)>7 else ()))

class OwnedRecvmsg(SocketIO):
    def __init__(self,sock,*,peer_binding,fcntl_api,**kwargs):
        super().__init__(sock,**kwargs)
        self.peer_binding=peer_binding;self.fcntl=fcntl_api;self.message=None
        self.allocations=();self.used=False;self.discarded=False
    def receive_owned(self,max_bytes,max_fds,deadline):
        if self.used:raise RuntimeError('Single receive required')
        self.used=True
        if array.array('i').itemsize!=4:raise RuntimeError('Unsupported native int ABI')
        for _ in range(4096):
            self.wait(self.fd,'read',deadline)
            try:
                data,anc,flags,_=self.sock.recvmsg(max_bytes,self.api.CMSG_SPACE(max_fds*4),self.api.MSG_CMSG_CLOEXEC)
                break
            except (BlockingIOError,InterruptedError):continue
        else:raise RuntimeError('Receive progress limit')
        self.received_payload=data;self.received_flags=flags
        self.policy_flags=flags & ~self.api.MSG_CMSG_CLOEXEC
        owned=self._rights(anc)
        try:self._register(owned)
        except Exception:
            self.discarded=True;raise
        try:
            if len(self.allocations)>max_fds:raise RuntimeError('Too many surfaced descriptors')
            for fd in self.allocations:
                if fd<3 or self.os.get_inheritable(fd):raise RuntimeError('Unsafe received descriptor')
            self.message=NativeMessage(data,tuple(anc),self.policy_flags,self.peer_binding,self.allocations)
            return self.message
        except Exception:
            self.discarded=True
            try:self._close_owned(self.allocations)
            except Exception:pass # Cleanup is retained separately; preserve primary.
            raise
    def discard(self,message):
        if message is not self.message or self.message is None:raise ValueError('Foreign allocation record')
        if not self.discarded:
            self.discarded=True;self._close_owned(self.allocations)
    def _owned(self,fd):
        if self.discarded or fd not in self.allocations:raise ValueError('Foreign received descriptor')
    def get_blocking(self,fd):self._owned(fd);return self.os.get_blocking(fd)
    def get_inheritable(self,fd):self._owned(fd);return self.os.get_inheritable(fd)
    def access(self,fd):
        self._owned(fd);mode=self.fcntl.fcntl(fd,self.fcntl.F_GETFL)&self.os.O_ACCMODE
        return 'read' if mode==self.os.O_RDONLY else 'write' if mode==self.os.O_WRONLY else 'readwrite'
