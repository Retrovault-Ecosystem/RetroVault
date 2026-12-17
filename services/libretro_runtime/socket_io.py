"""Reusable descriptor ownership for the authenticated local transports."""
import array
import math

from .cleanup_diagnostics import CleanupDiagnostic


class SocketIO:
    def __init__(self,sock,*,os_api,socket_api,select_api,clock,on_allocation=None,close_socket=None):
        self.sock=sock;self.os=os_api;self.api=socket_api;self.select=select_api;self.clock=clock
        self.fd=sock.fileno();self.closed=False;self.cleanup=[];self.last=None
        self.on_allocation=on_allocation
        self.close_socket=close_socket
        self.allocations=();self.received_payload=None;self.received_flags=None;self.policy_flags=None
        if self.fd<3 or self.os.get_blocking(self.fd) or self.os.get_inheritable(self.fd):
            raise ValueError('Nonblocking non-inheritable socket required')
    def _fd(self,fd):
        if self.closed or fd!=self.fd:raise ValueError('Foreign/closed socket')
    def get_blocking(self,fd):self._fd(fd);return self.os.get_blocking(fd)
    def get_inheritable(self,fd):self._fd(fd);return self.os.get_inheritable(fd)
    def send(self,fd,data):self._fd(fd);return self.sock.send(data)
    def wait(self,fd,event,deadline):
        self._fd(fd)
        if event not in ('read','write'):raise ValueError('Unknown readiness event')
        now=self.clock()
        if (type(now) not in (int,float) or not math.isfinite(now) or
            (self.last is not None and now<self.last) or not math.isfinite(deadline) or now>=deadline):
            raise TimeoutError('Socket deadline')
        self.last=now
        r,w,_=self.select.select([self.sock] if event=='read' else [],[self.sock] if event=='write' else [],[],deadline-now)
        if not r and not w:raise TimeoutError('Socket readiness deadline')
    def _rights(self,anc):
        # Inventory ALL surfaced SCM_RIGHTS before policy rejection, including
        # controls the parser will reject. Integers originate only from kernel IO.
        owned=[]
        for level,kind,data in anc:
            if level==self.api.SOL_SOCKET and kind==self.api.SCM_RIGHTS:
                ints=array.array('i');ints.frombytes(data[:len(data)-len(data)%ints.itemsize])
                owned.extend(ints)
        result=tuple(owned)
        return result
    def _register(self,owned):
        # Retain the whole kernel allocation set before any fallible callback.
        self.allocations=owned
        try:
            if self.on_allocation is not None:self.on_allocation(owned)
        except Exception:
            try:self._close_owned(owned)
            except Exception:pass
            raise
    def _close_owned(self,owned):
        errors=[]
        for fd in dict.fromkeys(owned):
            try:self.os.close(fd)
            except Exception as exc:errors.append(type(exc).__name__)
        self.cleanup.extend(errors)
        if errors:raise RuntimeError('Received descriptor cleanup uncertain')
    def cleanup_diagnostic(self):
        return CleanupDiagnostic(tuple(self.cleanup[:7])+('additional cleanup errors',) if len(self.cleanup)>7 else tuple(self.cleanup))
    def recv(self,fd,size):
        self._fd(fd)
        data,anc,flags,_=self.sock.recvmsg(size,self.api.CMSG_SPACE(16*array.array('i').itemsize),self.api.MSG_CMSG_CLOEXEC)
        self.received_payload=data;self.received_flags=flags
        self.policy_flags=flags & ~self.api.MSG_CMSG_CLOEXEC
        owned=self._rights(anc)
        self._register(owned)
        if anc or self.policy_flags:
            try:self._close_owned(owned)
            finally:raise RuntimeError('Ancillary data/flags on control stream')
        return data
    def close(self,fd):
        self._fd(fd);self.closed=True # Never retry ambiguous close.
        if self.close_socket is None:self.sock.close()
        else:self.close_socket(fd)
