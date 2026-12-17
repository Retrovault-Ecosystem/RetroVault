"""Bounded nonblocking pipe adapter; never spawns, signals, or loads a core.

A trusted future broker must transfer owned, nonblocking pipe descriptors. This
adapter does not establish descriptor provenance, process ownership or isolation.
Construction checks flags only. Production launch does not wire this adapter.
"""
import os


class PipeTransport:
    MAX_QUEUE = 65540
    MAX_OUTPUT = 4 * 1024 * 1024
    CHUNK = 4096

    def __init__(self, stdin_fd, stdout_fd, stderr_fd, *, io=os):
        fds = (stdin_fd, stdout_fd, stderr_fd)
        if any(type(fd) is not int or fd < 3 for fd in fds) or len(set(fds)) != 3:
            raise ValueError('Three distinct owned descriptors required')
        if any(io.get_blocking(fd) for fd in fds):
            raise ValueError('Blocking descriptors prohibited')
        self.io = io
        self.fds = fds
        self.pending = b''
        self.total = 0
        self.eof = set()
        self.failed = False
        self.closed = False
        self.close_errors = []

    def enqueue(self, raw):
        if self.closed or self.failed:
            raise RuntimeError('Transport unavailable')
        if type(raw) is not bytes or not raw or len(raw) > self.MAX_QUEUE - len(self.pending):
            raise ValueError('Invalid or overflowing control queue')
        self.pending += raw

    def pump(self):
        """One bounded write and one read per output. No waits or drain loops.

        Returns raw stream events including b'' EOF. On an I/O failure, retains
        events already read in this cycle on the exception for evidence capture.
        Caller must pass each EOF to the supervisor and enforce its deadlines.
        """
        if self.closed or self.failed:
            raise RuntimeError('Transport unavailable')
        events = []
        try:
            if self.pending:
                try:
                    n = self.io.write(self.fds[0], self.pending[:self.CHUNK])
                except (BlockingIOError, InterruptedError):
                    n = None
                if n is not None:
                    if type(n) is not int or not 0 < n <= min(self.CHUNK, len(self.pending)):
                        raise RuntimeError('Invalid write progress')
                    self.pending = self.pending[n:]
            for stream, fd in zip(('stdout', 'stderr'), self.fds[1:]):
                if stream in self.eof:
                    continue
                try:
                    data = self.io.read(fd, min(self.CHUNK, self.MAX_OUTPUT - self.total + 1))
                except (BlockingIOError, InterruptedError):
                    continue
                if type(data) is not bytes or len(data) > min(self.CHUNK, self.MAX_OUTPUT - self.total + 1):
                    raise RuntimeError('Invalid read result')
                events.append((stream, data))
                self.total += len(data)
                if self.total > self.MAX_OUTPUT:
                    raise RuntimeError('Combined output limit exceeded')
                if not data:
                    self.eof.add(stream)
        except Exception as exc:
            self.failed = True
            error = RuntimeError('Pipe I/O failure: ' + type(exc).__name__)
            error.events = tuple(events)
            raise error from exc
        return tuple(events)

    def close(self):
        """Relinquish each descriptor once; never retry an ambiguous close."""
        if self.closed:
            return tuple(self.close_errors)
        self.closed = True
        for fd in self.fds:
            try:
                self.io.close(fd)
            except OSError as exc:
                self.close_errors.append((fd, type(exc).__name__))
        return tuple(self.close_errors)
