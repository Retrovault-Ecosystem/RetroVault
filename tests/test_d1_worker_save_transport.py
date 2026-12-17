import array
from hashlib import sha256
import json
import os
import socket
import struct
from unittest.mock import Mock

import pytest

from services.libretro_runtime.worker_persistence import (
    SaveBinding, SavePayload, StartupSram, StartupSramReceipt, StateCommand, WorkerSaveSession,
)
from services.libretro_runtime.worker_save_transport import (
    PACKET_BYTES, SaveSocketTransport, SupervisorSocketSavePort, WorkerSocketSavePort,
)


BINDING = SaveBinding('native-library', 'a' * 64)
CREDS = (os.getpid(), os.getuid(), os.getgid())


@pytest.fixture
def ports():
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_NONBLOCK)
    with left, right:
        a = SaveSocketTransport(left, BINDING, CREDS)
        b = SaveSocketTransport(right, BINDING, CREDS)
        yield a, b, WorkerSocketSavePort(a), SupervisorSocketSavePort(b)


def test_sealed_descriptor_round_trip_exceeds_control_packet_limit(ports):
    _, _, port, supervisor = ports
    core = Mock(phase='prepared', frames=0)
    core.serialize_state.return_value = b'checkpoint' * 3000
    core.snapshot_sram.return_value = b'final SRAM' * 900
    saved_sram = b'initial SRAM' * 900
    supervisor.send_startup(StartupSram(BINDING, SavePayload.from_bytes(saved_sram)))
    assert supervisor.receive_startup() is None
    worker = WorkerSaveSession(BINDING, port)
    worker.start(core)
    core.restore_sram.assert_called_once_with(saved_sram)
    receipt = supervisor.receive_startup()
    assert receipt == StartupSramReceipt(BINDING, 'RESTORED', sha256(saved_sram).hexdigest())
    assert worker.service(core) is False

    save = StateCommand(BINDING, 1, 'SAVE_STATE', 7, None)
    supervisor.send_state(save)
    with pytest.raises(ValueError, match='sequence, or phase'):
        supervisor.send_state(save)
    assert worker.service(core)
    assert worker.service(core) is False
    saved = supervisor.receive_result()
    assert (saved.request_sha256, saved.payload.data) == (save.sha256, core.serialize_state.return_value)
    assert len(saved.payload.data) > PACKET_BYTES

    load = StateCommand(BINDING, 2, 'LOAD_STATE', 7, saved.payload)
    supervisor.send_state(load)
    assert worker.service(core)
    core.unserialize_state.assert_called_once_with(saved.payload.data)
    loaded = supervisor.receive_result()
    assert (loaded.request_sha256, loaded.payload) == (load.sha256, None)
    worker.finish(core)
    final = supervisor.receive_result()
    assert (final.sequence, final.operation, final.payload.data) == (3, 'FINAL_SRAM', core.snapshot_sram.return_value)
    with pytest.raises(ValueError, match='phase'):
        supervisor.receive_result()


def test_foreign_kernel_peer_is_rejected_at_construction():
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_NONBLOCK)
    with left, right, pytest.raises(ValueError, match='peer credentials'):
        SaveSocketTransport(left, BINDING, (CREDS[0] + 1, *CREDS[1:]))


def test_zero_pid_root_peer_is_specific_to_the_managed_worker_role(monkeypatch):
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_NONBLOCK)
    with left, right:
        managed = Mock(wraps=left)
        managed.family = socket.AF_UNIX
        managed.getsockopt.side_effect = lambda level, opt, *args: (
            struct.pack('3i', 0, 0, 0) if opt == socket.SO_PEERCRED else left.getsockopt(level, opt, *args)
        )
        for role in ('local', 'supervisor'):
            with pytest.raises(ValueError, match='positive peer PID'):
                SaveSocketTransport(managed, BINDING, (0, 0, 0), role=role)
        workload = (60321, 60321, 60321)
        monkeypatch.setattr(os, 'getresuid', lambda: workload)
        monkeypatch.setattr(os, 'getresgid', lambda: workload)
        monkeypatch.setattr(os, 'getgroups', lambda: [])
        worker = SaveSocketTransport(managed, BINDING, (0, 0, 0), role='worker')
        WorkerSocketSavePort(worker)
        with pytest.raises(ValueError, match='supervisor save socket'):
            SupervisorSocketSavePort(worker)
        monkeypatch.setattr(os, 'getgroups', lambda: [60321])
        with pytest.raises(ValueError, match='worker credentials'):
            SaveSocketTransport(managed, BINDING, (0, 0, 0), role='worker')


def test_wrong_remote_ack_prevents_more_native_operations(ports):
    _, peer, port, supervisor = ports
    supervisor.send_startup(StartupSram(BINDING, None))
    core = Mock(phase='prepared', frames=0)
    core.serialize_state.return_value = b'checkpoint'
    worker = WorkerSaveSession(BINDING, port)
    worker.start(core)
    assert supervisor.receive_startup() == StartupSramReceipt(BINDING, 'ABSENT', None)
    supervisor.send_state(StateCommand(BINDING, 1, 'SAVE_STATE', 0, None))
    assert worker.service(core)
    peer.send_packet('ACK', {'receipt_sha256': '0' * 64})
    with pytest.raises(ValueError, match='acknowledgment differs'):
        worker.service(core)
    with pytest.raises(RuntimeError):
        worker.finish(core)
    core.snapshot_sram.assert_not_called()


def test_state_commands_remain_blocked_until_exact_startup_receipt(ports):
    worker, _, _, supervisor = ports
    supervisor.send_startup(StartupSram(BINDING, None))
    with pytest.raises(ValueError, match='phase'):
        supervisor.send_state(StateCommand(BINDING, 1, 'SAVE_STATE', 0, None))
    wrong = StartupSramReceipt(BINDING, 'RESTORED', 'b' * 64)
    worker.send_packet('STARTUP_ACK', {'status': wrong.status, 'restored_sram_sha256': wrong.restored_sram_sha256,
                                       'receipt_sha256': wrong.sha256})
    with pytest.raises(ValueError, match='receipt differs'):
        supervisor.receive_startup()


def test_unsealed_returned_descriptor_closes_and_channel_refuses_retry(ports):
    worker, peer, _, _ = ports
    descriptor = os.memfd_create('synthetic-unsealed', os.MFD_CLOEXEC)
    try:
        data = b'bytes'
        os.write(descriptor, data)
        header = {
            'version': 1, 'kind': 'STARTUP', 'run_id': BINDING.run_id, 'plan_sha256': BINDING.plan_sha256,
            'size': len(data), 'payload_sha256': sha256(data).hexdigest(),
        }
        raw = json.dumps(header, sort_keys=True, separators=(',', ':')).encode('ascii')
        peer.sock.sendmsg([raw], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array('i', [descriptor]))])
        before = set(os.listdir('/proc/self/fd'))
        with pytest.raises(ValueError, match='sealed bytes'):
            worker.receive_packet()
        assert set(os.listdir('/proc/self/fd')) == before
        with pytest.raises(ValueError, match='unavailable'):
            worker.receive_packet()
    finally:
        os.close(descriptor)


def test_truncated_metadata_is_rejected_before_parsing(ports):
    worker, peer, _, _ = ports
    peer.sock.send(b'x' * (PACKET_BYTES + 1))
    with pytest.raises(ValueError, match='truncated'):
        worker.receive_packet()
    assert worker.failed
