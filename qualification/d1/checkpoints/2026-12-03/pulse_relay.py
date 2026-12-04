"""Linux pathname-only Pulse relay owned by the verified root observer."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
import errno
import math
import os
from pathlib import Path
import re
import select
import socket
import stat
import struct
import threading
import time


FRONTEND = Path("/run/retrovault-d1-qt32/io/pulse.sock")
BACKEND = Path("/run/retrovault-d1-pulse32/native")
PULSE = Path("/usr/bin/pulseaudio")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
WORKER_ID = 60321
DYNAMIC_IDS = range(61184, 65520)
MAX_LIVE = 4
MAX_ACCEPTS = 8
MAX_BUFFER = 64 * 1024
MAX_CHUNK = 16 * 1024
MAX_BYTES = 16 * 1024 * 1024
MAX_POLL = 0.025
CLOSE_TIMEOUT = 1.0
_UCRED = struct.Struct("=iII")
_FD = struct.Struct("=i")
_CONTROL_BYTES = socket.CMSG_SPACE(_UCRED.size) + socket.CMSG_SPACE(16 * _FD.size)


def _identity(info):
    return info.st_dev, info.st_ino


def _peer(stream):
    return _UCRED.unpack(stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _UCRED.size))


def _exited(pidfd):
    return bool(select.select([pidfd], [], [], 0)[0])


def _verify_pidfd(pidfd, pid):
    if type(pidfd) is not int or pidfd < 0 or os.readlink(f"/proc/self/fd/{pidfd}") != "anon_inode:[pidfd]":
        raise ValueError("Expected a Linux process descriptor")
    with open(f"/proc/self/fdinfo/{pidfd}", "rb") as stream:
        raw = stream.read(4097)
    rows = re.findall(rb"^Pid:[ \t]+(-?[0-9]+)$", raw, re.M)
    if len(raw) > 4096 or rows != [str(pid).encode("ascii")] or _exited(pidfd):
        raise ValueError("Pulse relay process descriptor does not bind the live PID")


def _receive(stream, capacity, expected_peer):
    data, ancillary, flags, _ = stream.recvmsg(capacity, _CONTROL_BYTES, socket.MSG_CMSG_CLOEXEC)
    rejected = bool(flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC | socket.MSG_OOB))
    credentials = []
    close_failed = False
    for level, kind, value in ancillary:
        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
            rejected = True
            whole = len(value) - len(value) % _FD.size
            for fd, in _FD.iter_unpack(value[:whole]):
                try:
                    os.close(fd)
                except OSError:
                    close_failed = True
        elif (expected_peer is not None and level == socket.SOL_SOCKET
              and kind == socket.SCM_CREDENTIALS and len(value) == _UCRED.size):
            credentials.append(_UCRED.unpack(value))
        else:
            rejected = True
    if close_failed:
        raise RuntimeError("Pulse relay rejected a transferred descriptor and could not confirm close")
    if rejected or (expected_peer is not None and data and credentials != [expected_peer]):
        raise ValueError("Pulse relay rejected truncated data, ancillary data, or foreign credentials")
    return data


@dataclass
class _Connection:
    number: int
    worker: socket.socket
    daemon: socket.socket
    connecting: bool
    to_daemon: bytearray = field(default_factory=bytearray)
    to_worker: bytearray = field(default_factory=bytearray)
    worker_eof: bool = False
    daemon_eof: bool = False
    worker_write_closed: bool = False
    daemon_write_closed: bool = False
    worker_forwarded: int = 0
    return_refused: bool = False


class PulseRelay:
    """Forward only credential-checked worker bytes to one pinned daemon."""

    def __init__(self, frontend_path, backend, *, deadline):
        if Path(frontend_path) != FRONTEND or type(backend) is not dict:
            raise ValueError("Pulse relay requires the fixed frontend and a pinned backend")
        if set(backend) != {"path", "device", "inode", "pid", "uid", "gid"} or backend["path"] != str(BACKEND):
            raise ValueError("Pulse relay backend declaration differs")
        if (any(type(backend[key]) is not int or backend[key] < 0
                for key in ("device", "inode", "pid", "uid", "gid"))
                or backend["inode"] == 0 or backend["pid"] <= 1
                or any(backend[key] not in DYNAMIC_IDS for key in ("uid", "gid"))
                or type(deadline) not in (int, float) or not math.isfinite(deadline)):
            raise ValueError("Pulse relay backend identity or deadline is invalid")
        self._backend = dict(backend)
        self._deadline = deadline
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._listener = None
        self._frontend_identity = None
        self._backend_directory_identity = None
        self._backend_fd = None
        self._worker = None
        self._worker_fd = None
        self._configure_phase = "NOT_ATTEMPTED"
        self._configure_error = None
        self._thread = None
        self._connections = {}
        self._accepted = 0
        self._received = 0
        self._worker_bytes = 0
        self._daemon_bytes = 0
        self._stop_sequence = None
        self._terminal_sequence = None
        self._shutdown_deadline = None
        self._worker_exited = False
        self._backend_epipe_connections = []
        self._backend_discarded_bytes = 0
        self._worker_pending_bytes = 0
        self._backend_pending_bytes = 0
        self._failure = None
        self._cleanup = []
        self._reason = None
        self._closed = None

    def _remaining(self, deadline):
        if type(deadline) not in (int, float) or not math.isfinite(deadline):
            raise ValueError("Invalid Pulse relay deadline")
        remaining = min(deadline, self._deadline) - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Pulse relay deadline elapsed")
        return remaining

    def _frontend_directory(self):
        for parent in (FRONTEND.parent.parent, FRONTEND.parent.parent.parent):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_gid != 0 or info.st_mode & 0o022:
                raise ValueError("Pulse frontend ancestor is not protected")
        info = FRONTEND.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o3775:
            raise ValueError("Pulse frontend does not have the pinned root-owned sticky directory")

    def _check_frontend(self):
        self._frontend_directory()
        info = FRONTEND.lstat()
        if (not stat.S_ISSOCK(info.st_mode) or (info.st_uid, info.st_gid) != (0, WORKER_ID)
                or stat.S_IMODE(info.st_mode) != 0o660 or _identity(info) != self._frontend_identity):
            raise ValueError("Pulse frontend socket identity or access policy changed")

    def _check_backend(self):
        parent = BACKEND.parent.lstat()
        uid, gid = self._backend["uid"], self._backend["gid"]
        if (not stat.S_ISDIR(parent.st_mode) or (parent.st_uid, parent.st_gid) != (uid, gid)
                or stat.S_IMODE(parent.st_mode) != 0o700
                or (self._backend_directory_identity is not None
                    and _identity(parent) != self._backend_directory_identity)):
            raise ValueError("Pulse daemon RuntimeDirectory identity or access policy changed")
        info = BACKEND.lstat()
        process = Path("/proc") / str(self._backend["pid"])
        executable = process / "exe"
        if (not stat.S_ISSOCK(info.st_mode) or (info.st_uid, info.st_gid) != (uid, gid)
                or stat.S_IMODE(info.st_mode) != 0o600
                or _identity(info) != (self._backend["device"], self._backend["inode"])
                or (process.stat().st_uid, process.stat().st_gid) != (uid, gid)
                or os.readlink(executable) != str(PULSE)
                or _identity(executable.stat()) != _identity(PULSE.stat())
                or _exited(self._backend_fd)):
            raise ValueError("Pulse daemon socket, executable, or process identity changed")
        return _identity(parent)

    def start(self):
        if (os.getresuid() != (0, 0, 0) or os.getresgid() != (0, 0, 0)
                or self._listener is not None or self._closed is not None):
            raise RuntimeError("Pulse relay requires a fresh root observer")
        self._remaining(self._deadline)
        self._frontend_directory()
        try:
            self._backend_fd = os.pidfd_open(self._backend["pid"])
            _verify_pidfd(self._backend_fd, self._backend["pid"])
            self._backend_directory_identity = self._check_backend()
            self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC | socket.SOCK_NONBLOCK)
            # Binding first prevents Linux SO_PASSCRED from abstract-autobinding
            # an unbound socket. No connections can queue before listen.
            self._listener.bind(str(FRONTEND))
            created = FRONTEND.lstat()
            if not stat.S_ISSOCK(created.st_mode) or created.st_uid != 0:
                raise ValueError("Pulse relay did not create its own pathname socket")
            self._frontend_identity = _identity(created)
            os.chown(FRONTEND, 0, WORKER_ID, follow_symlinks=False)
            os.chmod(FRONTEND, 0o660)
            self._check_frontend()
            self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            self._listener.listen(MAX_LIVE)
            self._remaining(self._deadline)
            return self
        except BaseException as primary:
            self._failure = f"{type(primary).__name__}: {str(primary)[:256]}"
            receipt = self.close()
            for problem in receipt["cleanup_failures"]:
                primary.add_note(problem)
            raise

    def __enter__(self):
        return self.start()

    def __exit__(self, kind, error, traceback):
        receipt = self.close()
        if receipt["status"] != "CLOSED":
            detail = f"Pulse relay did not close cleanly: {receipt}"
            if error is None:
                raise RuntimeError(detail)
            error.add_note(detail)

    def bind_worker(self, pid, uid, gid, pidfd, *, boot_id, invocation, run_id):
        with self._lock:
            if (self._listener is None or self._worker is not None or self._thread is not None
                    or self._stop.is_set() or self._closed is not None):
                raise RuntimeError("Pulse relay worker binding is unavailable")
            if (type(pid) is not int or pid <= 1 or type(uid) is not int or type(gid) is not int
                    or (uid, gid) != (WORKER_ID, WORKER_ID) or pid == self._backend["pid"]
                    or type(boot_id) is not str or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot_id)
                    or any(type(value) is not str or not re.fullmatch(r"[0-9a-f]{32}", value)
                           or not int(value, 16) for value in (invocation, run_id))):
                raise ValueError("Invalid exact Pulse worker binding")
            self._remaining(self._deadline)
            _verify_pidfd(pidfd, pid)
            owned = os.dup(pidfd)
            try:
                _verify_pidfd(owned, pid)
                self._check_boot(boot_id)
            except BaseException:
                os.close(owned)
                raise
            self._worker_fd = owned
            self._worker = {
                "pid": pid, "uid": uid, "gid": gid,
                "boot_id": boot_id, "invocation": invocation, "run_id": run_id,
            }

    def _check_boot(self, boot_id):
        with BOOT_ID.open("rb") as stream:
            if stream.read(38) != boot_id.encode("ascii") + b"\n":
                raise ValueError("Pulse relay boot identity changed")

    def _binding(self, deadline):
        self._remaining(deadline)
        if (self._failure is not None or self._closed is not None or self._stop.is_set()
                or self._worker is None or self._listener is None or self._listener.fileno() < 0):
            raise RuntimeError(self._failure or "Pulse relay is not available")
        _verify_pidfd(self._worker_fd, self._worker["pid"])
        self._check_boot(self._worker["boot_id"])
        self._check_frontend()
        self._check_backend()
        if self._listener.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) != 1:
            raise ValueError("Pulse relay listener lost credential delivery")
        self._remaining(deadline)
        return {
            "worker": dict(self._worker),
            "frontend": {"path": str(FRONTEND), "device": self._frontend_identity[0],
                         "inode": self._frontend_identity[1]},
            "backend": {**self._backend, "directory_device": self._backend_directory_identity[0],
                        "directory_inode": self._backend_directory_identity[1]},
        }

    def preflight(self, deadline):
        """Return stable authority before the caller opens forwarding."""
        with self._lock:
            record = self._binding(deadline)
            if self._thread is not None or select.select([self._listener], [], [], 0)[0]:
                raise RuntimeError("Pulse relay is armed or has a queued pre-CONFIGURE connection")
            return record

    @contextmanager
    def configure_handoff(self, deadline):
        """Enable forwarding after the observer completes its exact CONFIGURE send."""
        with self._lock:
            try:
                if self._configure_phase != "NOT_ATTEMPTED":
                    raise RuntimeError("Pulse relay CONFIGURE handoff is single-use")
                self._configure_phase = "PREFLIGHT_REFUSED"
                self.preflight(deadline)
                # The observer checks the complete nonblocking packet write
                # within this body. An exception leaves delivery unconfirmed.
                self._configure_phase = "SEND_UNCONFIRMED"
                yield
                self._configure_phase = "SEND_CONFIRMED"
                self._binding(deadline)
                thread = threading.Thread(target=self._pump, name="retrovault-pulse-relay", daemon=True)
                try:
                    thread.start()
                finally:
                    # An interrupt during start may follow native thread creation.
                    if thread.ident is not None:
                        self._thread = thread
                self._remaining(deadline)
                if self._stop.is_set():
                    raise RuntimeError("Pulse relay was stopped before forwarding could begin")
                self._configure_phase = "FORWARDING_ENABLED"
            except BaseException as primary:
                self._stop.set()
                if self._failure is None:
                    self._configure_error = type(primary).__name__[:64]
                    self._failure = f"{self._configure_error}: {str(primary)[:256]}"
                    self._reason = "configure-handoff-refused"
                raise

    def capture_identity(self, deadline):
        """Bind a capture cut to active authenticated connections, not byte counts."""
        if not self._lock.acquire(timeout=self._remaining(deadline)):
            raise TimeoutError("Pulse relay did not expose a capture identity before the deadline")
        try:
            record = self._binding(deadline)
            if self._thread is None or not self._thread.is_alive() or not self._connections:
                raise RuntimeError("No live authenticated Pulse relay connection")
            if any(route.connecting or not route.worker_forwarded or route.worker_eof or route.daemon_eof
                   for route in self._connections.values()):
                raise RuntimeError("Pulse relay has an incomplete, unproven, or closing connection")
            return {**record, "connection_epoch": self._accepted,
                    "active_connections": sorted(self._connections)}
        finally:
            self._lock.release()

    @contextmanager
    def stop_handoff(self, deadline, *, worker, sequence):
        """Record one exact STOP only after the observer completes its socket write."""
        if not self._lock.acquire(timeout=self._remaining(deadline)):
            raise TimeoutError("Pulse relay STOP handoff lock timed out")
        try:
            if (self._shutdown_deadline is not None or self._configure_phase != "FORWARDING_ENABLED"
                    or type(worker) is not dict or worker != self._worker
                    or type(sequence) is not int or not 1 <= sequence <= 100000):
                raise ValueError("Pulse relay STOP authority differs")
            self._binding(deadline)
            self._shutdown_deadline = min(deadline, self._deadline)
            yield
            self._stop_sequence = sequence
        finally:
            self._lock.release()

    def confirm_worker_terminal(self, message, *, worker):
        """Accept the clean terminal read from the authenticated control transcript."""
        if self._stop_sequence is None or not self._lock.acquire(timeout=self._remaining(self._shutdown_deadline)):
            raise RuntimeError("Pulse relay has no timely confirmed STOP")
        try:
            if (self._terminal_sequence is not None or self._closed is not None
                    or type(worker) is not dict or worker != self._worker
                    or type(message) is not dict or set(message) != {"version", "run_id", "sequence", "type", "payload"}
                    or type(message["version"]) is not int or message["version"] != 1
                    or message["run_id"] != worker["run_id"] or message["type"] != "TERMINAL"
                    or type(message["sequence"]) is not int or not 1 <= message["sequence"] <= 100000):
                raise ValueError("Pulse relay terminal authority differs")
            terminal = message["payload"]
            if (type(terminal) is not dict or set(terminal) != {"primary", "cleanup", "frames"}
                    or terminal["primary"] != "STOPPED" or terminal["cleanup"] != []
                    or type(terminal["frames"]) is not int or not 1 <= terminal["frames"] <= 480):
                raise ValueError("Pulse relay requires a clean worker STOPPED terminal")
            self._check_boot(worker["boot_id"])
            self._check_frontend()
            self._check_backend()
            self._remaining(self._shutdown_deadline)
            self._terminal_sequence = message["sequence"]
        finally:
            self._lock.release()

    def _backend_peer(self):
        return tuple(self._backend[key] for key in ("pid", "uid", "gid"))

    def _worker_peer(self):
        return tuple(self._worker[key] for key in ("pid", "uid", "gid"))

    def _accept(self):
        try:
            worker, _ = self._listener.accept()
        except BlockingIOError:
            return
        daemon = None
        try:
            worker.setblocking(False)
            if (worker.getsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED) != 1
                    or _peer(worker) != self._worker_peer()):
                raise ValueError("Unverified Pulse connection or missing inherited credentials")
            if len(self._connections) >= MAX_LIVE or self._accepted >= MAX_ACCEPTS:
                raise RuntimeError("Pulse relay connection budget exceeded")
            self._check_backend()
            daemon = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC | socket.SOCK_NONBLOCK)
            state = daemon.connect_ex(str(BACKEND))
            if state not in (0, errno.EINPROGRESS):
                raise OSError(state, "Cannot connect the pinned Pulse daemon")
            if state == 0 and _peer(daemon) != self._backend_peer():
                raise ValueError("Pulse backend peer differs")
            self._accepted += 1
            route = _Connection(self._accepted, worker, daemon, state != 0)
            self._connections[route.number] = route
        except BaseException:
            self._cleanup_call(worker.close)
            if daemon is not None:
                self._cleanup_call(daemon.close)
            raise

    def _read(self, stream, target, peer):
        count = min(MAX_CHUNK, MAX_BUFFER - len(target))
        try:
            data = _receive(stream, count, peer)
        except BlockingIOError:
            return False
        if data:
            if self._received + len(data) > MAX_BYTES:
                raise RuntimeError("Pulse relay byte budget exceeded")
            self._received += len(data)
            target.extend(data)
        return not data

    def _write(self, stream, pending):
        try:
            wrote = stream.send(pending)
        except BlockingIOError:
            return 0
        if not wrote:
            raise RuntimeError("Pulse relay made no progress writing")
        del pending[:wrote]
        return wrote

    def _half_close(self, stream):
        try:
            stream.shutdown(socket.SHUT_WR)
        except OSError as error:
            if error.errno not in (errno.ENOTCONN, errno.EPIPE):
                raise

    def _service(self, route, reads, writes):
        if route.connecting:
            if route.daemon not in writes:
                return
            error = route.daemon.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if error or _peer(route.daemon) != self._backend_peer():
                raise ValueError("Pulse backend did not finish connecting to the pinned peer")
            route.connecting = False
        if route.worker in reads:
            route.worker_eof = self._read(route.worker, route.to_daemon, self._worker_peer())
        if route.daemon in reads:
            route.daemon_eof = self._read(route.daemon, route.to_worker, None)
        if self._stop.is_set():
            return
        if _exited(self._worker_fd) and self._stop_sequence is None:
            self._reason = "worker-exited"
            self._stop.set()
            return
        if route.daemon in writes and route.to_daemon:
            self._remaining(self._deadline)
            wrote = self._write(route.daemon, route.to_daemon)
            route.worker_forwarded += wrote
            self._worker_bytes += wrote
        if route.worker in writes and route.to_worker:
            self._remaining(self._deadline)
            try:
                self._daemon_bytes += self._write(route.worker, route.to_worker)
            except OSError as error:
                if error.errno != errno.EPIPE or self._stop_sequence is None:
                    raise
                self._remaining(self._shutdown_deadline)
                if _peer(route.worker) != self._worker_peer() or _peer(route.daemon) != self._backend_peer():
                    raise ValueError("Pulse shutdown route peer differs") from error
                self._backend_epipe_connections.append(route.number)
                self._backend_discarded_bytes += len(route.to_worker)
                route.to_worker.clear()
                route.worker_write_closed = route.return_refused = True

        if route.worker_eof and (route.daemon_eof or route.return_refused) and not (route.to_daemon or route.to_worker):
            self._close_route(route)
            del self._connections[route.number]
            return
        if route.worker_eof and not route.to_daemon and not route.daemon_write_closed:
            self._half_close(route.daemon)
            route.daemon_write_closed = True
        if route.daemon_eof and not route.to_worker and not route.worker_write_closed:
            self._half_close(route.worker)
            route.worker_write_closed = True
        if route.daemon_write_closed and route.worker_write_closed:
            self._close_route(route)
            del self._connections[route.number]

    def _poll_sets(self):
        reads = [self._backend_fd]
        if self._stop_sequence is None:
            reads.append(self._listener)
        if not self._worker_exited:
            reads.append(self._worker_fd)
        writes = []
        for route in self._connections.values():
            if route.connecting:
                writes.append(route.daemon)
                continue
            if not route.worker_eof and len(route.to_daemon) < MAX_BUFFER:
                reads.append(route.worker)
            if not route.daemon_eof and not route.return_refused and len(route.to_worker) < MAX_BUFFER:
                reads.append(route.daemon)
            if route.to_daemon:
                writes.append(route.daemon)
            if route.to_worker:
                writes.append(route.worker)
        return reads, writes

    def _pump(self):
        try:
            while not self._stop.is_set():
                with self._lock:
                    if self._stop.is_set() or self._configure_phase != "FORWARDING_ENABLED":
                        break
                    reads, writes = self._poll_sets()
                    deadline = self._shutdown_deadline if self._stop_sequence is not None else self._deadline
                ready, writable, _ = select.select(reads, writes, [], min(MAX_POLL, self._remaining(deadline)))
                if self._stop.is_set():
                    break
                with self._lock:
                    if self._stop.is_set():
                        break
                    if not self._worker_exited and (self._worker_fd in ready or _exited(self._worker_fd)):
                        self._reason = "worker-exited"
                        if self._stop_sequence is None:
                            break
                        self._worker_exited = True
                    if self._worker_exited and not self._connections:
                        break
                    deadline = self._shutdown_deadline if self._stop_sequence is not None else self._deadline
                    self._remaining(deadline)
                    self._check_frontend()
                    self._check_backend()
                    # Process existing routes before accepting sockets whose
                    # descriptors were absent from this select observation.
                    for route in list(self._connections.values()):
                        self._service(route, ready, writable)
                        if self._stop.is_set():
                            break
                    if self._stop_sequence is None and self._listener in ready and not self._stop.is_set():
                        self._accept()
        except BaseException as error:
            with self._lock:
                if self._failure is None:
                    self._failure = f"{type(error).__name__}: {str(error)[:256]}"
        finally:
            with self._lock:
                self._stop.set()
                for route in self._connections.values():
                    self._close_route(route)
                self._connections.clear()
                if self._listener is not None:
                    self._cleanup_call(self._listener.close)

    def _cleanup_call(self, operation):
        try:
            operation()
        except OSError as error:
            self._cleanup.append(f"{type(error).__name__}: {str(error)[:256]}")

    def _close_route(self, route):
        self._worker_pending_bytes += len(route.to_daemon)
        self._backend_pending_bytes += len(route.to_worker)
        self._cleanup_call(route.worker.close)
        self._cleanup_call(route.daemon.close)

    def _remove_frontend(self):
        self._frontend_directory()
        info = FRONTEND.lstat()
        if not stat.S_ISSOCK(info.st_mode) or _identity(info) != self._frontend_identity:
            raise OSError("Pulse relay refuses to remove a replaced frontend pathname")
        FRONTEND.unlink()

    def close(self):
        """Stop the pump and release only its owned sockets and process handles."""
        if self._closed is not None:
            return deepcopy(self._closed)
        if self._stop_sequence is None:
            self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(CLOSE_TIMEOUT)
        handoff = {"outcome": self._configure_phase, "error_type": self._configure_error}
        if thread is not None and thread.is_alive():
            self._stop.set()
            self._closed = {
                "status": "INCOMPLETE", "reason": "pump-close-timeout", "failure": self._failure,
                "cleanup_failures": ["Pulse relay pump did not stop within its close deadline"],
                "configure_handoff": handoff,
            }
            return deepcopy(self._closed)

        with self._lock:
            if self._configure_phase == "FORWARDING_ENABLED" and self._terminal_sequence is None and self._failure is None:
                self._failure = "Pulse relay shutdown lacks a confirmed clean worker terminal"
            if (self._worker_pending_bytes or self._backend_pending_bytes
                    or self._received != self._worker_bytes + self._daemon_bytes + self._backend_discarded_bytes):
                self._cleanup.append("Pulse relay shutdown retained undelivered bytes")
            if self._listener is not None:
                self._cleanup_call(self._listener.close)
                self._listener = None
            if self._frontend_identity is not None:
                try:
                    self._remove_frontend()
                except (OSError, ValueError) as error:
                    self._cleanup.append(f"{type(error).__name__}: {str(error)[:256]}")
            for pidfd in (self._worker_fd, self._backend_fd):
                if pidfd is not None:
                    self._cleanup_call(lambda: os.close(pidfd))
            self._worker_fd = self._backend_fd = None
            self._closed = {
                "status": "FAILED" if self._failure or self._cleanup else "CLOSED",
                "reason": self._reason or "observer-close",
                "worker": None if self._worker is None else dict(self._worker),
                "frontend": {"path": str(FRONTEND), "identity": self._frontend_identity},
                "backend": dict(self._backend),
                "accepted_connections": self._accepted,
                "received_bytes": self._received,
                "worker_bytes": self._worker_bytes,
                "backend_bytes": self._daemon_bytes,
                "configure_handoff": handoff,
                "shutdown": {
                    "stop_sequence": self._stop_sequence,
                    "terminal_sequence": self._terminal_sequence,
                    "backend_epipe_connections": sorted(self._backend_epipe_connections),
                    "backend_discarded_bytes": self._backend_discarded_bytes,
                    "worker_pending_bytes": self._worker_pending_bytes,
                    "backend_pending_bytes": self._backend_pending_bytes,
                },
                "failure": self._failure,
                "cleanup_failures": list(self._cleanup),
            }
            return deepcopy(self._closed)
