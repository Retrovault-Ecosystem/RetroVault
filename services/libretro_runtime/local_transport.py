"""Length-prefixed control stream with injected IO only; no socket creation.

Caller owns fd until construction succeeds. io must provide nonblocking send/
recv and deadline-bounded wait, descriptor flag queries and close. recv must
reject/clean ancillary data: FD transfer is a separate, unimplemented adapter.
Session binding is supplied by a trusted peer verifier, not authenticated here.
"""
import math
from .authenticated_channel import PeerSession

class LocalTransport:
    MAX_FRAME=65536
    MAX_STEPS=4096
    def __init__(self,fd,session,io,clock):
        if type(fd) is not int or fd<3 or type(session) is not PeerSession:
            raise ValueError('Owned descriptor and verified session required')
        if io.get_blocking(fd) is not False or io.get_inheritable(fd) is not False:
            raise ValueError('Nonblocking close-on-exec descriptor required')
        self.fd=fd;self.session=session;self.io=io;self.clock=clock
        self.closed=False;self.failed=False;self.busy=False;self.last=None
        self.close_errors=[];self.steps=0

    def check(self,deadline):
        t=self.clock()
        if type(t) not in (int,float) or not math.isfinite(t) or t<0 or (self.last is not None and t<self.last):
            raise RuntimeError('Invalid monotonic clock')
        self.last=t;self.steps+=1
        if t>=deadline or self.steps>self.MAX_STEPS:raise RuntimeError('Transport budget exceeded')

    def exchange(self,session,raw,deadline):
        if self.closed or self.failed or self.busy:raise RuntimeError('Transport unavailable')
        self.busy=True;self.steps=0
        try:
            if (type(session) is not PeerSession or session!=self.session or type(raw) is not bytes or
                not 0<len(raw)<=self.MAX_FRAME or type(deadline) not in (int,float) or not math.isfinite(deadline)):
                raise ValueError('Invalid exchange binding or frame')
            self.check(deadline)
            frame=len(raw).to_bytes(4,'big')+raw;offset=0
            while offset<len(frame):
                self.check(deadline)
                try:n=self.io.send(self.fd,frame[offset:offset+4096])
                except (BlockingIOError,InterruptedError):
                    self.io.wait(self.fd,'write',deadline);continue
                if type(n) is not int or not 0<n<=min(4096,len(frame)-offset):raise RuntimeError('Invalid send progress')
                offset+=n
            header=self._read(4,deadline);size=int.from_bytes(header,'big')
            if not 0<size<=self.MAX_FRAME:raise RuntimeError('Invalid response length')
            response=self._read(size,deadline);self.check(deadline)
            return response
        except Exception:
            self.failed=True;self.close();raise
        finally:self.busy=False

    def _read(self,size,deadline):
        result=bytearray()
        while len(result)<size:
            self.check(deadline);limit=min(4096,size-len(result))
            try:part=self.io.recv(self.fd,limit)
            except (BlockingIOError,InterruptedError):
                self.io.wait(self.fd,'read',deadline);continue
            if type(part) is not bytes or not 0<len(part)<=limit:raise RuntimeError('EOF or invalid read')
            result.extend(part)
        return bytes(result)

    def close(self):
        if not self.closed:
            self.closed=True # Never retry close; descriptor may have been reused.
            try:self.io.close(self.fd)
            except Exception as exc:self.close_errors.append(type(exc).__name__)
        return tuple(self.close_errors)
