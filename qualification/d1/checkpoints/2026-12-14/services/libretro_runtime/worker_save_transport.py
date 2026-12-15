"""Binary save exchange over an externally admitted Linux peer socket."""

import array
import fcntl
import json
import os
import select
import socket
import stat
import struct
import time

from .core import MAX_SRAM_BYTES, MAX_STATE_BYTES
from .local_syscall_shim import SocketIO
from .worker_persistence import (
    SaveBinding, SavePayload, SaveResult, StartupSram, StartupSramReceipt, StateCommand,
)


PACKET_BYTES = 1024
_SEALS = fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL
_FD_BYTES = array.array('i').itemsize
_WORKLOAD_ID = 60321
_FIELDS = {
    'STARTUP': set(),
    'STARTUP_ACK': {'status', 'restored_sram_sha256', 'receipt_sha256'},
    'COMMAND': {'sequence', 'operation', 'slot'},
    'RESULT': {'sequence', 'operation', 'slot', 'status', 'request_sha256'},
    'ACK': {'receipt_sha256'},
}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def _cap(kind, fields):
    return MAX_SRAM_BYTES if kind == 'STARTUP' or fields.get('operation') == 'FINAL_SRAM' else MAX_STATE_BYTES


class SaveSocketTransport(SocketIO):
    """Own one connected nonblocking socket and validate its kernel peer.

    The caller independently authenticates the exact managed peer, pidfd, and
    run before handoff. This adapter checks the supplied kernel credentials
    and send/receive bindings. It never opens, connects, or reconnects a socket.
    """

    def __init__(self, sock, binding: SaveBinding, expected_peer: tuple[int, int, int], *, role='local'):
        super().__init__(sock, os_api=os, socket_api=socket, select_api=select, clock=time.monotonic)
        _require(type(binding) is SaveBinding and type(expected_peer) is tuple and len(expected_peer) == 3
                 and all(type(value) is int and value >= 0 for value in expected_peer)
                 and type(role) is str and role in ('local', 'worker', 'supervisor'),
                 'Expected an admitted save binding and exact peer credentials.')
        if role == 'worker':
            _require(expected_peer == (0, 0, 0) and os.getresuid() == os.getresgid() == (_WORKLOAD_ID,) * 3
                     and os.getgroups() == [], 'Managed save worker credentials differ.')
        else:
            _require(expected_peer[0] > 0, 'The save supervisor requires a positive peer PID.')
            if role == 'supervisor':
                _require(expected_peer[1:] == (_WORKLOAD_ID, _WORKLOAD_ID)
                         and os.getresuid() == os.getresgid() == (0, 0, 0),
                         'Managed save supervisor credentials differ.')
        _require(sock.family == socket.AF_UNIX
                 and sock.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) == socket.SOCK_SEQPACKET,
                 'Expected a connected UNIX sequenced-packet save socket.')
        self.binding = binding
        self.expected_peer = expected_peer
        self.role = role
        self.failed = False
        self._check_peer()

    def _check_peer(self):
        _require(not self.failed and not self.closed, 'Save transport is unavailable.')
        observed = struct.unpack('3i', self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        _require(observed == self.expected_peer, 'Save transport peer credentials differ.')

    def send_packet(self, kind, fields, payload=None):
        handle = None
        try:
            self._check_peer()
            _require(fields.keys() == _FIELDS[kind], 'Save packet fields differ.')
            if payload is not None:
                _require(type(payload) is SavePayload and kind not in ('ACK', 'STARTUP_ACK'),
                         'Unexpected save packet payload.')
                payload.validate(_cap(kind, fields))
            header = _canonical({
                'version': 1, 'kind': kind, 'run_id': self.binding.run_id, 'plan_sha256': self.binding.plan_sha256,
                'size': 0 if payload is None else payload.size,
                'payload_sha256': None if payload is None else payload.sha256, **fields,
            })
            _require(0 < len(header) <= PACKET_BYTES, 'Save packet exceeds its metadata limit.')
            ancillary = []
            if payload is not None:
                handle = os.memfd_create('retrovault-d1-save', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
                data = memoryview(payload.data)
                offset = 0
                while offset < len(data):
                    sent = os.write(handle, data[offset:offset + 65536])
                    _require(sent == min(65536, len(data) - offset), 'Incomplete save descriptor write.')
                    offset += sent
                fcntl.fcntl(handle, fcntl.F_ADD_SEALS, _SEALS)
                ancillary = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', [handle]))]
            sent = self.sock.sendmsg([header], ancillary, socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL)
            _require(sent == len(header), 'Incomplete save control packet send.')
        except BaseException:
            self.failed = True
            raise
        finally:
            if handle is not None:
                try:
                    os.close(handle)
                except OSError:
                    self.failed = True
                    raise

    def receive_packet(self):
        try:
            self._check_peer()
            try:
                raw, ancillary, flags, _ = self.sock.recvmsg(
                    PACKET_BYTES, socket.CMSG_SPACE(_FD_BYTES * 4), socket.MSG_CMSG_CLOEXEC | socket.MSG_DONTWAIT,
                )
            except BlockingIOError:
                return None
            owned = self._rights(ancillary)
            try:
                _require(raw and not flags & ~socket.MSG_CMSG_CLOEXEC, 'Empty or truncated save control packet.')
                header = json.loads(raw)
                _require(type(header) is dict and _canonical(header) == raw, 'Noncanonical save control packet.')
                kind = header.pop('kind')
                version = header.pop('version')
                _require(type(version) is int and version == 1
                         and header.pop('run_id') == self.binding.run_id
                         and header.pop('plan_sha256') == self.binding.plan_sha256, 'Save control binding differs.')
                size, checksum = header.pop('size'), header.pop('payload_sha256')
                _require(type(size) is int and 0 <= size <= _cap(kind, header)
                         and header.keys() == _FIELDS[kind], 'Save metadata size or fields differ.')
                if size == 0:
                    _require(not ancillary and checksum is None, 'Unexpected descriptor on an empty save packet.')
                    return kind, header, None
                _require(kind not in ('ACK', 'STARTUP_ACK') and len(owned) == len(ancillary) == 1
                         and ancillary[0][:2] == (socket.SOL_SOCKET, socket.SCM_RIGHTS)
                         and len(ancillary[0][2]) == _FD_BYTES, 'Expected one exact save descriptor.')
                fd, = owned
                info = os.fstat(fd)
                _require(fd >= 3 and not os.get_inheritable(fd) and stat.S_ISREG(info.st_mode)
                         and info.st_nlink == 0 and info.st_size == size
                         and fcntl.fcntl(fd, fcntl.F_GET_SEALS) & _SEALS == _SEALS,
                         'Save descriptor does not identify sealed bytes.')
                data = bytearray()
                while len(data) < size:
                    count = min(65536, size - len(data))
                    part = os.pread(fd, count, len(data))
                    _require(len(part) == count, 'Incomplete save descriptor read.')
                    data.extend(part)
                payload = SavePayload(bytes(data), size, checksum)
                payload.validate(_cap(kind, header))
                return kind, header, payload
            finally:
                self._close_owned(owned)
        except BaseException:
            self.failed = True
            raise


class WorkerSocketSavePort:
    """Worker-side port with one pending command or result at a time."""

    def __init__(self, transport: SaveSocketTransport):
        _require(transport.role in ('worker', 'local'), 'Expected the worker save socket.')
        self._transport = transport
        self._startup = None
        self._startup_confirmed = False
        self._command = self._pending = None
        self._final = False

    def _check(self, binding):
        _require(type(binding) is SaveBinding and binding == self._transport.binding and not self._final,
                 'Save port binding or lifecycle differs.')

    def startup_sram(self, binding):
        self._check(binding)
        _require(self._startup is None, 'Startup save packet is single-use.')
        packet = self._transport.receive_packet()
        _require(packet is not None and packet[0] == 'STARTUP', 'Startup save is missing or out of order.')
        record = StartupSram(binding, packet[2])
        self._startup = StartupSramReceipt.from_record(record)
        return record

    def publish_startup(self, receipt):
        _require(type(receipt) is StartupSramReceipt, 'Expected an exact startup SRAM receipt.')
        self._check(receipt.binding)
        _require(self._startup is not None and not self._startup_confirmed
                 and receipt == self._startup, 'Startup SRAM receipt differs from the offered save.')
        checksum = receipt.sha256
        self._transport.send_packet('STARTUP_ACK', {
            'status': receipt.status, 'restored_sram_sha256': receipt.restored_sram_sha256,
            'receipt_sha256': checksum,
        })
        self._startup_confirmed = True
        return checksum

    def _acknowledged(self):
        if self._pending is None:
            return True
        checksum, deadline = self._pending
        _require(time.monotonic() < deadline, 'Save result acknowledgment expired.')
        packet = self._transport.receive_packet()
        if packet is None:
            return False
        _require(packet == ('ACK', {'receipt_sha256': checksum}, None), 'Save result acknowledgment differs.')
        self._pending = None
        return True

    def receive_state(self, binding):
        self._check(binding)
        _require(self._startup_confirmed and self._command is None, 'Save command phase differs.')
        if not self._acknowledged():
            return None
        packet = self._transport.receive_packet()
        if packet is None:
            return None
        kind, fields, payload = packet
        _require(kind == 'COMMAND', 'Unexpected save command packet.')
        command = StateCommand(binding, payload=payload, **fields)
        command.validate()
        self._command = command
        return command

    def publish_save(self, result):
        self._check(result.binding)
        _require(self._startup_confirmed and self._acknowledged(), 'Prior save result remains unacknowledged.')
        if result.operation == 'FINAL_SRAM':
            _require(self._command is None, 'Cannot finalize with a save command outstanding.')
        else:
            command = self._command
            _require(command is not None and (result.operation, result.slot, result.sequence, result.request_sha256)
                     == (command.operation, command.slot, command.sequence, command.sha256), 'Save result differs from its command.')
        checksum = result.sha256
        fields = {key: getattr(result, key) for key in _FIELDS['RESULT']}
        self._transport.send_packet('RESULT', fields, result.payload)
        self._command = None
        self._final = result.operation == 'FINAL_SRAM'
        if not self._final:
            self._pending = (checksum, time.monotonic() + 0.25)
        return checksum  # Local kernel handoff only. Host confirmation is separate.


class SupervisorSocketSavePort:
    """Supervisor-side exchange. The caller owns deadlines and durable storage."""

    def __init__(self, transport: SaveSocketTransport):
        _require(transport.role in ('supervisor', 'local'), 'Expected the supervisor save socket.')
        self._transport = transport
        self._startup = None
        self._started = self._final = False
        self._sequence = 0
        self._pending = None

    def send_startup(self, message):
        _require(type(message) is StartupSram and message.binding == self._transport.binding
                 and self._startup is None, 'Startup save binding or phase differs.')
        receipt = StartupSramReceipt.from_record(message)
        self._transport.send_packet('STARTUP', {}, message.payload)
        self._startup = receipt

    def receive_startup(self):
        _require(self._startup is not None and not self._started, 'Startup receipt phase differs.')
        try:
            packet = self._transport.receive_packet()
            if packet is None:
                return None
            kind, fields, payload = packet
            _require(kind == 'STARTUP_ACK' and payload is None, 'Expected a startup SRAM receipt.')
            checksum = fields.pop('receipt_sha256')
            receipt = StartupSramReceipt(self._transport.binding, **fields)
            _require(receipt == self._startup and receipt.sha256 == checksum, 'Startup SRAM receipt differs.')
            self._started = True
            return receipt
        except BaseException:
            self._transport.failed = True
            raise

    def send_state(self, command):
        _require(type(command) is StateCommand and command.binding == self._transport.binding and self._started
                 and not self._final and self._pending is None and command.sequence == self._sequence + 1,
                 'Save command binding, sequence, or phase differs.')
        command.validate()
        self._transport.send_packet('COMMAND', {key: getattr(command, key) for key in _FIELDS['COMMAND']}, command.payload)
        self._pending = command

    def receive_result(self):
        try:
            return self._receive_result()
        except BaseException:
            self._transport.failed = True
            raise

    def _receive_result(self):
        _require(self._started and not self._final, 'Save result phase differs.')
        packet = self._transport.receive_packet()
        if packet is None:
            return None
        kind, fields, payload = packet
        _require(kind == 'RESULT', 'Unexpected save result packet.')
        result = SaveResult(self._transport.binding, payload=payload, **fields)
        checksum = result.sha256
        _require(result.sequence == self._sequence + 1, 'Save result sequence differs.')
        if result.operation == 'FINAL_SRAM':
            _require(self._pending is None, 'Unexpected final SRAM while a state command is outstanding.')
            self._final = True
        else:
            expected = self._pending
            _require(expected is not None and (result.operation, result.slot, result.request_sha256)
                     == (expected.operation, expected.slot, expected.sha256), 'Save result differs from its exact command.')
            self._transport.send_packet('ACK', {'receipt_sha256': checksum})
            self._pending = None
        self._sequence = result.sequence
        return result
