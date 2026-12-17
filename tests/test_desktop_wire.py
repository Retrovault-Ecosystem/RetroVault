"""Offline checks of the desktop worker's private, nonblocking pipe protocol."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import os
import struct
from time import monotonic_ns

import pytest

from services.libretro_runtime import desktop_wire as wire
from services.libretro_runtime.library_admission import canonical
from services.libretro_runtime.save_limits import MAX_SRAM_BYTES, MAX_STATE_BYTES


def deadline():
    return monotonic_ns() + 3_000_000_000


def test_failed_diagnostic_thread_start_still_closes_owned_pipes(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from services.libretro_runtime import desktop_sandbox as sandbox

    proc = Mock()
    proc.wait.return_value = 1
    box = sandbox.Sandbox.__new__(sandbox.Sandbox)
    box.proc, box.ticket = proc, SimpleNamespace(run_id='a'*32)
    box.closed = False
    box._reader = box.pidfd = box.invocation = None
    monkeypatch.setattr(sandbox, 'inactive', lambda run, cutoff: run == 'a'*32)
    assert box.close(deadline(), abort=True) == 1
    assert box.closed
    for pipe in (proc.stdin, proc.stderr, proc.stdout):
        assert pipe.close.called


def test_diagnostic_read_failure_keeps_partial_bytes_and_error():
    from unittest.mock import Mock
    from services.libretro_runtime.desktop_sandbox import Sandbox

    box = Sandbox.__new__(Sandbox)
    box.proc = Mock()
    box.proc.stderr.read.side_effect = [b'initial', OSError('Lost diagnostics')]
    box.stderr = bytearray()
    box._diagnostics()
    assert box.stderr == b'initial' and 'Lost diagnostics' in box.diagnostic_error
    box.proc.stderr.close.assert_called_once()


@pytest.fixture
def peers():
    with ExitStack() as files:
        def pipe():
            reader, writer = os.pipe()
            files.callback(os.close, reader)
            files.callback(os.close, writer)
            return reader, writer

        rx, tx = pipe()
        rx2, tx2 = pipe()
        yield wire.Wire(rx, tx2), wire.Wire(rx2, tx)


def packet(data=b'', **changes):
    fields = dict(kind='STATE', seq=1, fields={}, size=len(data), sha256=sha256(data).hexdigest())
    fields.update(changes)
    header = canonical(fields)
    return struct.pack('!I', len(header)) + header + data


def assert_spent(endpoint):
    assert endpoint.failed
    with pytest.raises(ValueError, match='spent'):
        endpoint.send('STOP', {}, deadline())
    with pytest.raises(ConnectionError, match='Spent'):
        endpoint.receive(deadline())


def test_bidirectional_frames_and_large_state_preserve_boundaries(peers):
    manager, worker = peers
    assert not manager.ready() and not worker.ready()
    for side in peers:
        assert not os.get_blocking(side.reader) and not os.get_blocking(side.writer)
    data = bytes(range(256)) * 8192
    fields = {'plan': 'd'*64}
    with ThreadPoolExecutor(max_workers=1) as pool:
        cutoff = deadline()
        sending = pool.submit(manager.send, 'STARTUP', fields, cutoff, data)
        assert worker.receive(cutoff) == ('STARTUP', fields, data)
        sending.result(timeout=3)
        worker.send('READY', {'x': 1}, deadline())
        assert manager.ready()
        assert manager.receive(deadline()) == ('READY', {'x': 1}, b'')
        manager.send('START', {}, deadline())
        manager.send('INPUT', {'buttons': 5}, deadline())
        assert worker.receive(deadline()) == ('START', {}, b'')
        assert worker.receive(deadline()) == ('INPUT', {'buttons': 5}, b'')
        cutoff = deadline()
        sending = pool.submit(worker.send, 'RESULT', {'slot': 3}, cutoff, data)
        assert manager.receive(cutoff) == ('RESULT', {'slot': 3}, data)
        sending.result(timeout=3)
    assert manager.sent == worker.received == 3
    assert manager.received == worker.sent == 2
    assert not manager.ready() and not worker.ready()


def test_replayed_sequence_poisoning_is_final(peers):
    manager, worker = peers
    first = packet(b'once')
    os.write(manager.writer, first + first + packet(b'later', seq=2))
    assert worker.receive(deadline()) == ('STATE', {}, b'once')
    with pytest.raises(ValueError, match='out-of-order'):
        worker.receive(deadline())
    assert worker.received == 1
    assert_spent(worker)


@pytest.mark.parametrize('raw', [
    packet(version=1), packet(extra=0), packet(seq=2), packet(seq=True), packet(seq=1.0),
    packet(kind='UNKNOWN'), packet(kind=[]), packet(fields=[]), packet(size=-1), packet(size=True),
    packet(size=1, kind='STOP'), packet(size=MAX_SRAM_BYTES + 1, kind='STARTUP'),
    packet(size=MAX_SRAM_BYTES + 1, kind='CLOSED'), packet(size=MAX_STATE_BYTES + 1, kind='RESULT'),
    packet(size=MAX_STATE_BYTES + 1), packet(size=3 * 1024 * 1024 + 48001, kind='FRAME'),
    struct.pack('!I', 0), struct.pack('!I', 8193), struct.pack('!I', 3) + b'[]\n',
    struct.pack('!I', 2) + b'{}', struct.pack('!I', 1) + b'\xff',
    packet(b'wrong', sha256=sha256(b'right').hexdigest()), packet(sha256=None),
])
def test_reject_unknown_version_malformed_or_unbound_messages(peers, raw):
    sender, receiver = peers
    os.write(sender.writer, raw)
    with pytest.raises(ValueError):
        receiver.receive(deadline())
    assert receiver.received == 0
    assert_spent(receiver)


@pytest.mark.parametrize('raw', [b'', b'\x00', packet()[:10], packet(b'missing')[:-1]])
def test_closed_pipe_during_length_header_or_body_fails_closed(raw):
    reader, writer = os.pipe()
    try:
        with os.fdopen(writer, 'wb', buffering=0) as source:
            endpoint = wire.Wire(reader, writer)
            source.write(raw)
        assert endpoint.ready()
        with pytest.raises(ConnectionError, match='prematurely'):
            endpoint.receive(deadline())
        assert endpoint.received == 0
        assert_spent(endpoint)
    finally:
        os.close(reader)


@pytest.mark.parametrize(('kind', 'fields', 'data'), [
    ('START', {}, b'unexpected'), ('STOP', [], b''), ('UNKNOWN', {}, b''),
    ('INPUT', {'oversized': 'x'*8192}, b''),
])
def test_outbound_rejection_before_first_byte(peers, kind, fields, data):
    sender, receiver = peers
    with pytest.raises(ValueError):
        sender.send(kind, fields, deadline(), data)
    assert not receiver.ready() and sender.sent == 0
    assert_spent(sender)


def test_partial_input_cannot_restart_expired_deadline(peers):
    sender, receiver = peers
    raw = packet(b'abc')
    os.write(sender.writer, raw[:-1])
    cutoff = monotonic_ns() + 15_000_000
    with pytest.raises(TimeoutError):
        receiver.receive(cutoff)
    assert monotonic_ns() >= cutoff
    os.write(sender.writer, raw[-1:])
    assert receiver.received == 0
    assert_spent(receiver)


def test_payload_and_header_share_one_absolute_deadline(peers, monkeypatch):
    sender, receiver = peers
    cutoff = deadline()
    checked = []
    remaining = wire.remaining

    def budget(observed):
        checked.append(observed)
        return remaining(observed)

    monkeypatch.setattr(wire, 'remaining', budget)
    sender.send('FRAME', {}, cutoff, b'pixels')
    assert receiver.receive(cutoff) == ('FRAME', {}, b'pixels')
    assert len(checked) >= 10 and set(checked) == {cutoff}


def test_expired_send_does_not_touch_pipe(peers):
    sender, receiver = peers
    with pytest.raises(TimeoutError):
        sender.send('START', {}, monotonic_ns())
    assert not receiver.ready() and sender.sent == 0
    assert_spent(sender)


@pytest.mark.parametrize('fail_after', ['prefix', 'header', 'payload'])
def test_ambiguous_send_does_not_resend_any_bytes(peers, fail_after, monkeypatch):
    sender, receiver = peers
    raw = packet(b'bytes')
    accepted = {'prefix': 2, 'header': len(raw) - 5, 'payload': len(raw)}[fail_after]
    pending = accepted
    write = wire.write_all

    def interrupted(fd, body, end):
        nonlocal pending
        write(fd, body[:pending], end)
        pending -= min(pending, len(body))
        if pending == 0:
            raise BrokenPipeError('ambiguous')

    monkeypatch.setattr(wire, 'write_all', interrupted)
    with pytest.raises(BrokenPipeError, match='ambiguous'):
        sender.send('STATE', {}, deadline(), b'bytes')
    assert sender.sent == 0
    assert_spent(sender)
    assert os.read(receiver.reader, 4096) == raw[:accepted]
    assert not receiver.ready()
