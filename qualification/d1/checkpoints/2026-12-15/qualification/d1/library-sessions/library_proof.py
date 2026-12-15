"""Diagnostic actions and checkpoints. The host only chooses before or after.

No arbitrary shell, file, key, or worker address is accepted on this port.
"""
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
import os
from pathlib import Path
import select
import socket
import time

from library_profile import buttons, video_metrics, audio_metrics, validate_sram, INPUT_MASKS, NES, GX
from native_stage import read_record, ROOT, TEMPLATE
from services.libretro_runtime.library_admission import LibraryTicket, canonical, document
from services.libretro_runtime.library_pins import PLATFORM
from services.libretro_runtime.library_stream import LibraryStream
from services.libretro_runtime.library_supervisor import LibrarySupervisor, result_record
from services.libretro_runtime.profiled_plan_context import read_template

CONTROL = Path('/var/lib/retrovault-d1-permits/d1-managed-fceumm-32')
HELD = b'D1_HELD '
LIMIT_NS = 66_556_000
SLOT = 3


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def ns(deadline):
    return int(deadline * 1e9)


def installed(pin):
    raw = read_record(CONTROL / 'library.json', 8192)
    row = document(raw)
    require(sha256(raw).hexdigest() == pin and row.keys() == {'ticket', 'previous'}, 'Unpinned session policy')
    ticket = LibraryTicket(**row['ticket'])
    control = read_record(CONTROL / 'launch-controls.json', 4096)
    require(sha256(control).hexdigest() == ticket.controls_sha256, 'Library controls differ')
    template = read_template(read_record(ROOT / TEMPLATE[4:], 65536))
    ticket.verify_template(template)
    return ticket, template, row['previous']


def passed_fds():
    fds = tuple(int(os.environ[key]) for key in ('D1_READER', 'D1_WRITER'))
    require(min(fds) >= 3 and fds[0] != fds[1], 'Missing private launcher descriptors')
    return fds


@contextmanager
def accept_saves(listener, transport, binding, plan, startup, cleanup):
    from native_observer import Seqpacket
    guards = (transport.watchdog, transport.pidfd)
    require(select.select([listener, *guards], [], [], max(0, startup-time.monotonic()))[0] == [listener]
            and time.monotonic() < startup, 'Save peer absent before the gate deadline')
    conn, _ = listener.accept()
    try:
        conn.setblocking(False)
        peer = Seqpacket(conn, *guards)
        def confirm():
            transport.confirm(binding)
            peer.confirm(binding)
            require(not select.select([listener], [], [], 0)[0], 'Additional worker connection')
        confirm()
        ticket, template, prior = installed(os.environ['D1_LIBRARY'])
        stream = LibraryStream(*passed_fds(), ticket.sha256, manager=True)
        stream.received = 1  # The same root manager consumed RESERVE before starting the service.
        bridge = LibrarySupervisor(stream, ticket, template, binding, plan, conn,
                                   verify_peer=confirm, guards=guards)
        yield Proof(bridge, prior)
    finally:
        try:
            conn.close()
        except OSError as error:
            cleanup.append('Library save peer close: ' + str(error)[:240])


class Proof:
    def __init__(self, bridge, prior):
        self.bridge = bridge
        self.stream = bridge.stream
        self.prior = prior
        self.second = prior is not None
        self.input = None
        self.receipts, self.holds, self.markers = [], [], []
        self.saves = {'second': self.second, 'previous': prior, 'markers': self.markers}
        self.plan = buttons(PLATFORM, self.second)
        self.first_stop = None
        self.primary = None

    def report(self):
        return {'steps': list(self.plan), 'failure': self.primary, 'completed': len(self.receipts)}

    def reserve(self, startup):
        record = self.bridge.reserve(ns(startup))
        require(self.second == (record.payload is not None), 'Startup save presence differs from sealed history')
        if self.second:
            require(self.prior.keys() == {'sram_sha256', 'state_sha256', 'verdict_sha256'}
                    and record.payload.sha256 == self.prior['sram_sha256'], 'Cartridge save differs from session one')
            validate_sram(PLATFORM, record.payload.data)
        self.bridge.queue_startup()

    def startup(self, cutoff, retain):
        receipt = self.bridge.startup_receipt(cutoff)
        self.saves['startup'] = {**asdict(receipt), 'receipt_sha256': receipt.sha256}
        self.saves['startup_evidence'] = retain('library-startup.json', self.saves['startup'])
        self.receipt = receipt

    def playing(self, cutoff):
        self.bridge.playing(self.receipt, self.saves['startup_evidence']['sha256'], ns(cutoff))

    def _expected(self, phase):
        return {**self.bridge.identity, 'phase': phase}

    def _checkpoint(self, phase, deadline):
        _, fields, _ = self.stream.receive({'CHECKPOINT'}, ns(deadline))
        require(canonical(fields) == canonical(self._expected(phase)), 'Missing ordered Library checkpoint')

    def _acknowledge(self, phase, deadline, retain):
        proof = {**self._expected(phase), 'markers': self.markers, 'second': self.second,
                 'observation_ns': time.monotonic_ns()}
        receipt = retain('library-' + phase + '.json', proof)
        self.saves[phase] = receipt
        self.stream.send('OBSERVED', {**self._expected(phase), 'evidence_sha256': receipt['sha256']},
                         ns(deadline))

    def initial_video(self, raw, viewport):
        return video_metrics(PLATFORM, raw, viewport, 0, 1 if self.second else None)

    def pcm(self, raw):
        return audio_metrics(PLATFORM, raw)

    def _status(self, deadline):
        status = self.receive(deadline)
        require(status['type'] == 'STATUS', 'Unexpected worker response during persistence check')
        return status

    def _drain(self):
        for _ in range(48):
            if not select.select([self.transport.channel], [], [], 0)[0]:
                return
            self._status(self.deadline)
        raise ValueError('Unbounded pending status records')

    def _observe(self, volatile, saved, label):
        # Wait for at least six neutral frames and two fresh, distinct Qt updates.
        self._drain()
        began = time.monotonic()
        samples = []
        for index in range(5):
            status = self._status(self.deadline)
            if time.monotonic() - began < .115:
                continue
            self.bridge.confirm()
            current = self.media.capture_video(self.deadline)
            require(self.media.window_id == self.input.window_id, 'Window changed during save verification')
            name = f'library-{label}-{len(samples)}.xwd'
            receipt = self.media.retain(name, current['raw'])
            sample = {'capture': receipt, 'status': status, 'captured_at': current['captured_at']}
            samples.append(sample)
            sample['metrics'] = video_metrics(PLATFORM, current['raw'], current['viewport'], volatile, saved)
            if len(samples) == 2:
                require(samples[0]['status']['payload']['video_frames'] < status['payload']['video_frames']
                        and samples[0]['captured_at'] < current['captured_at'], 'Repeated callback observation')
                self.markers.append({'label': label, 'volatile': volatile, 'saved': saved, 'samples': samples})
                return
        raise TimeoutError('Two fresh save-marker samples were not available')

    def _button(self, volatile, saved, label):
        self._drain()
        down, up = self.plan[len(self.receipts):len(self.receipts)+2]
        try:
            # Bracket each pair with the full manager check. Both individual
            # transitions still check the pinned live peer inside their budget.
            self.input.verify_live(self.deadline)
            self.receipts.append(self.input.advance(down, self.deadline))
            # A fresh held-frame signal is required. Never duplicate a key event
            # when its receipt, the X reply or the worker observation is missing.
            deadline = min(self.deadline, time.monotonic() + 0.6)
            for _ in range(16):
                self.transport._wait(deadline, sending=False)
                first = self.transport.channel.recv(len(HELD), socket.MSG_DONTWAIT | socket.MSG_PEEK)
                if first == HELD:
                    break
                self._status(deadline)
            else:
                raise ValueError('Missing six-frame input fence')
            event = document(self.transport.receive(deadline)[len(HELD):], 512)
            remaining = event['deadline_ns'] - time.monotonic_ns()
            require(event.keys() == {'plan', 'edge', 'frames', 'callback', 'mask', 'deadline_ns'}
                    and event['plan'] == self.bridge.binding.plan_sha256
                    and event['edge'] == len(self.receipts)+1 and event['mask'] == INPUT_MASKS[down[0]]
                    and all(type(event[k]) is int and 0 < event[k] <= 480 for k in ('frames','callback'))
                    and type(event['deadline_ns']) is int and 0 < remaining <= LIMIT_NS,
                    'Expired or unbound input release')
            self.holds.append(event)
            self.receipts.append(self.input.advance(up, min(self.deadline, event['deadline_ns']/1e9)))
            self.input.verify_live(self.deadline)
        except Exception as error:
            self.primary = {'error': str(error)[:256], 'incomplete': getattr(error, 'receipt', None)}
            raise
        self._observe(volatile, saved, label)

    def verify(self, media, capture, transport, receive, open_input, retain, deadline):
        self.transport, self.receive, self.deadline, self.media = transport, receive, deadline, media
        self._checkpoint('before', deadline)
        self.input = open_input(deadline)
        self.input.bind(self.plan)
        require(self.input.window_id == media.window_id, 'Input and captured window differ')
        self.saves['initial_video'] = capture['presentation_receipt']
        if not self.second:
            self._button(1, None, 'advanced')
            self._button(1, 1, 'committed')
            self._button(2, 1, 'snapshot')
        self._acknowledge('before', deadline, retain)
        request = self.bridge.receive_command(ns(deadline))
        require(request.slot == SLOT and request.operation == ('LOAD_STATE' if self.second else 'SAVE_STATE')
                and (not self.second or request.payload.sha256 == self.prior['state_sha256']),
                'Unapproved state operation, slot or input bytes')
        result = self.bridge.dispatch(request, min(deadline, time.monotonic()+3))
        require(result.status == 'OK', 'State operation unavailable')
        data = request.payload if self.second else result.payload
        require(data is not None and 16 <= data.size <= (1_000_000 if PLATFORM == NES else 3*1024*1024),
                'Unexpected fixture state size')
        self.saves['state'] = {**result_record(result), 'size': data.size, 'sha256': data.sha256,
                               'data': media.retain('library-state.bin', data.data),
                               'completed_ns': time.monotonic_ns()}
        self.bridge.publish(result, ns(deadline))
        self._checkpoint('after', deadline)
        if self.second:
            self._observe(2, 1, 'restored')
        self._button(3, 1, 'changed')
        require(len(self.receipts) == len(self.plan), 'Missing input events')
        self._acknowledge('after', deadline, retain)
        self.bridge.request_stop(ns(deadline))
        self.first_stop = time.monotonic()

    def final(self, retain):
        result = self.bridge.final_sram(self.first_stop + 3)
        require(result.status == 'OK' and result.payload is not None, 'No final battery save')
        receipt = retain('library-sram.bin', result.payload.data)
        self.saves['final'] = {**result_record(result), 'data': receipt}
        validate_sram(PLATFORM, result.payload.data)
        if self.second:
            require(result.payload.sha256 == self.prior['sram_sha256'], 'Battery save changed during restore')
        self.saves['wire'] = [self.stream.received, self.stream.sent]
        require(self.saves['wire'] == [6, 6], 'Incomplete Library exchange')
