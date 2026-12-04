"""Guest-side controller source for one separately approved inert relay rehearsal."""

from argparse import ArgumentParser
from dataclasses import asdict
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import socket
import stat
import struct
import sys
import time
from types import SimpleNamespace


RUNNER = Path('/run/retrovault-d1-qualification/runner')
RUNTIME = Path('/var/lib/retrovault-d1-stage/d1-managed-fceumm-32/runtime')
CORE_PATH = 'core/fceumm_libretro.so'
CONTENT_PATH = 'content/fixture.nes'
INERT_CORE = '494a389edb03e8d5557b1f4a6dca7ba8998df5185085e99fafb2c847bf5c9f3f'
INERT_CONTENT = '2cf70e14c021395e90b9334096a4bdbe5fa8eb67b3147f2f0b8bf3079ec4c128'
RUNTIME_WATCHED = (CORE_PATH, CONTENT_PATH, 'sdk/managed_qt.py',
                   'lib/ld-linux-x86-64.so.2', 'bin/python3.14')
CALLBACK = {
    'schema_version': 1, 'scope': 'ctypes-callback-only',
    'signature': 'int32(int32,int32)', 'trampoline': 'separate-ctypes-callable-from-callback-address',
    'calls': [[7, -3, 105], [-11, 5, -177], [0, 0, -5]], 'main_image_bootstrap_opens': 1,
    'synthetic_policy_denials': ['named-library', 'repeated-bootstrap', 'symbol', 'raw-handle-symbol'],
}
RECORD_NAMES = {'endpoint-readiness.json', 'inert-intent.json', 'inert-preflight.json',
                'inert-exchange.json', 'native-pulse-relay.json'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                      allow_nan=False).encode('ascii') + b'\n'


class HarmlessRun:
    def __init__(self, approval, readiness, evidence):
        from private_media import expected_endpoints

        self.approval = approval
        self.fields = approval['binding']
        self.evidence = evidence
        self.readiness = readiness
        self.endpoints = expected_endpoints(readiness)
        self.relay = None
        self.original_worker = None

    def retain(self, name, raw):
        require(name in RECORD_NAMES and type(raw) is bytes and 0 < len(raw) <= 512 * 1024,
                'Unexpected rehearsal evidence')
        directory = os.open(self.evidence, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            parent = os.fstat(directory)
            require(parent.st_uid == parent.st_gid == 0 and stat.S_IMODE(parent.st_mode) == 0o700
                    and os.path.samestat(parent, self.evidence.lstat()), 'Evidence directory changed')
            fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                         0o600, dir_fd=directory)
            with os.fdopen(fd, 'w+b') as stream:
                require(stream.write(raw) == len(raw), 'Short rehearsal evidence write')
                stream.flush()
                os.fsync(stream.fileno())
                stream.seek(0)
                require(stream.read(len(raw) + 1) == raw, 'Rehearsal evidence readback differs')
                recorded = os.fstat(stream.fileno())
                named = os.stat(name, dir_fd=directory, follow_symlinks=False)
                require(os.path.samestat(recorded, named) and named.st_nlink == 1,
                        'Rehearsal evidence pathname changed')
            os.fsync(directory)
            require(os.path.samestat(parent, self.evidence.lstat()), 'Evidence directory replaced')
        finally:
            os.close(directory)
        return {'path': name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}

    def record(self, name, value):
        return self.retain(name, canonical(value))

    def verify_inventory(self, deadline):
        from native_stage import digest_file, protected, read_record

        raw = read_record(RUNTIME / 'RUNTIME-SHA256.json', 524288)
        require(sha256(raw).hexdigest() == self.approval['runtime_sha256'],
                'Staged runtime does not match the archived inert index')
        contents = json.loads(raw)
        require(type(contents) is dict and len(contents) == 693
                and 'sdk/services/libretro_runtime/core.py' not in contents
                and contents[CORE_PATH] == {'sha256': INERT_CORE, 'size': 40, 'mode': 0o444}
                and contents[CONTENT_PATH] == {'sha256': INERT_CONTENT, 'size': 39, 'mode': 0o444},
                'Inert-only inventory differs')
        seen = set()
        watched = {}
        for base, folders, files in os.walk(RUNTIME, followlinks=False):
            for folder in folders:
                protected(Path(base) / folder, directory=True)
            for file in files:
                path = Path(base) / file
                name = path.relative_to(RUNTIME).as_posix()
                if name == 'RUNTIME-SHA256.json':
                    continue
                require(name in contents, 'Unexpected inert runtime file: ' + name)
                evidence = digest_file(path, contents[name], deadline)
                seen.add(name)
                if name in RUNTIME_WATCHED:
                    watched[name] = evidence
        require(seen == contents.keys() and watched.keys() == set(RUNTIME_WATCHED),
                'Incomplete inert runtime inventory')
        return watched

    def start_relay(self, deadline):
        from inert_inputs import check_guest
        from pulse_relay import FRONTEND, PulseRelay

        check_guest(self.fields)
        pulse = self.endpoints['pulse']
        backend = {**pulse['socket'], 'pid': pulse['pid'], 'uid': pulse['uid'], 'gid': pulse['gid']}
        require(self.relay is None, 'Relay start already attempted')
        self.relay = PulseRelay(FRONTEND, backend, deadline=deadline)
        self.relay.start()

    def close_relay(self):
        return self.relay.close() if self.relay is not None else None

    def backend_absence(self, pid):
        backend = Path(self.endpoints['pulse']['socket']['path']).relative_to('/')
        try:
            (Path('/proc') / str(pid) / 'root' / backend).lstat()
        except FileNotFoundError:
            return
        raise ValueError('Worker sees a route to the private Pulse backend')

    def held(self, invocation, pid, pidfd):
        self.backend_absence(pid)
        require(self.original_worker is None, 'Held worker already bound')
        self.original_worker = (invocation, pid, pidfd)

    def check_terminal(self, telemetry):
        from managed_qt import verify_diagnostics

        proof = {'run_id': self.fields['run_id'], 'callback': CALLBACK}
        prefix = b'D1_CTYPES_CALLBACK '
        rows = telemetry.splitlines()
        require([row for row in rows if row.startswith(prefix)] == [prefix + canonical(proof).rstrip(b'\n')],
                'Missing or duplicate exact inert callback evidence')
        verify_diagnostics(b'\n'.join(row for row in rows if not row.startswith(prefix)))
        return proof

    def exchange(self, listener, watchdog, pidfd, observe_live, startup, whole, *, socket_cleanup):
        from managed_native import owned_socket

        remaining = startup - time.monotonic()
        require(remaining > 0 and select.select([listener, watchdog, pidfd], [], [], remaining)[0] == [listener],
                'Worker channel unavailable or independent termination begun')
        require(time.monotonic() < startup, 'Worker channel startup expired')
        listener.setblocking(False)
        channel, _ = listener.accept()
        with owned_socket(channel, socket_cleanup, 'accepted inert worker socket'):
            return self._exchange(channel, watchdog, pidfd, observe_live, startup, whole)

    def _exchange(self, channel, watchdog, pidfd, observe_live, startup, whole):
        from inert_inputs import check_guest
        from managed_worker import request_for
        from native_observer import ExchangeFailure, Seqpacket, error_text
        from private_media import MediaCloseFailure
        from private_x11 import ViewportObserver
        from pulse_producer import AttributedMedia
        from services.libretro_runtime.models import OVERRIDES
        from services.libretro_runtime.protocol import Decoder, Transcript, encode

        invocation, pid, original_pidfd = self.original_worker
        require(pidfd == original_pidfd, 'Inert worker pidfd changed')
        run_id = self.fields['run_id']
        link = Seqpacket(channel, watchdog, pidfd)
        identity = SimpleNamespace(worker_pid=pid)
        transcript = Transcript(run_id)
        records = []
        total_bytes = 0
        primary = cleanup = delivery = capture = terminal = media = None
        worker_failure = None
        stop_confirmed = False
        clean_capture = False
        stop_delivery_error = None
        relay_worker = {'pid': pid, 'uid': 60321, 'gid': 60321, 'boot_id': self.fields['boot_id'],
                        'invocation': invocation, 'run_id': run_id}
        media_delivery = []

        def check_capacity(wire):
            require(len(records) < 64 and total_bytes + len(wire) <= 65536,
                    'Inert transcript exceeded its bound')

        def record(direction, message, wire):
            nonlocal total_bytes
            check_capacity(wire)
            transcript.observe(direction, message)
            total_bytes += len(wire)
            records.append({'direction': direction, 'wire_hex': wire.hex(), 'message': message})

        def send(kind, body, deadline, handoff=None):
            message = {'version': 1, 'run_id': run_id, 'sequence': transcript.seq['parent'] + 1,
                       'type': kind, 'payload': body}
            wire = encode(message)
            if kind == 'STOP':
                check_capacity(wire)
                if clean_capture and primary is None:
                    handoff = partial(self.relay.stop_handoff, worker=relay_worker, sequence=message['sequence'])
                link.send(wire, deadline, handoff=handoff)
                record('parent', message, wire)
                return
            record('parent', message, wire)
            link.send(wire, deadline, handoff=handoff)

        def receive(deadline, *, draining=False):
            nonlocal primary, worker_failure, terminal
            wire = link.receive(deadline)
            decoder = Decoder()
            messages = decoder.feed(wire)
            decoder.eof()
            require(len(messages) == 1, 'Expected one inert frame per packet')
            message = messages[0]
            record('worker', message, wire)
            if message['type'] == 'FAILURE':
                if worker_failure is None:
                    worker_failure = message['payload']['error']
                    if primary is None:
                        primary = f'Inert worker failed: {worker_failure}'
                if not draining:
                    raise RuntimeError(primary)
            elif message['type'] == 'TERMINAL':
                terminal = message['payload']
            return message

        try:
            check_guest(self.fields)
            observe_live(startup)
            link.confirm(identity)
            kernel_peer = struct.unpack('=iii', channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            self.backend_absence(pid)
            self.relay.bind_worker(pidfd=pidfd, **relay_worker)
            viewport = ViewportObserver(self.endpoints)
            x11 = viewport.preflight(startup)
            media = AttributedMedia(self.evidence, channel, watchdog, pidfd, self.readiness, viewport,
                                    pid, deadline=whole, relay=self.relay)
            endpoints, idle = media.preconfigure(startup)
            require(endpoints == self.endpoints and viewport.preflight(startup) == x11,
                    'Endpoint changed during inert preflight')
            self.record('inert-preflight.json', {
                'binding': self.fields, 'worker_peer': dict(zip(('pid', 'uid', 'gid'), kernel_peer)),
                'worker_pidfd_pid': pid, 'frontend': idle['frontend'], 'backend': idle['backend'],
                'backend_absent_in_worker': True, 'idle_verified': True,
            })
            request = asdict(request_for(run_id, self.approval['payload_sha256']))
            request['absent_options'] = list(request['absent_options'])
            require(request['core_sha256'] == INERT_CORE and request['content_sha256'] == INERT_CONTENT,
                    'Request would name non-inert artifacts')
            observe_live(startup)
            self.backend_absence(pid)
            link.confirm(identity)
            send('CONFIGURE', {'request': request}, startup, self.relay.configure_handoff)
            ready = receive(startup)
            require(ready['type'] == 'READY' and ready['payload'] == {
                'options': dict(OVERRIDES), 'fps': 60.0, 'sample_rate': 48000, 'width': 64, 'height': 48,
            }, 'Inert READY differs')
            send('START', {}, startup)
            started = receive(startup)
            require(started['type'] == 'STARTED' and started['payload'] == {'frames': 1},
                    'Inert STARTED differs')
            media.deadline = min(whole, time.monotonic() + 5)
            with media:
                capture = self.capture_pcm(media, receive, media_delivery)
            clean_capture = not (media.cleanup_failures or media_delivery or media.stderr
                                 or media.stderr_delivery_failure)
        except Exception as error:
            if primary is None and not isinstance(error, MediaCloseFailure):
                primary = error_text(error)
        finally:
            if transcript.state not in ('NEW', 'TERMINAL'):
                deadline = min(whole, time.monotonic() + 3)
                try:
                    if not select.select([pidfd], [], [], 0)[0]:
                        send('STOP', {}, deadline)
                        stop_confirmed = True
                except Exception as error:
                    stop_delivery_error = error_text(error)
                # A failed worker can queue its terminal and exit before STOP.
                try:
                    while terminal is None:
                        message = receive(deadline, draining=True)
                        if (message['type'] == 'TERMINAL' and clean_capture and primary is None
                                and stop_confirmed and terminal['primary'] == 'STOPPED'
                                and terminal['cleanup'] == [] and 1 <= terminal['frames'] <= 480):
                            require(time.monotonic() < deadline, 'Inert STOP terminal crossed its deadline')
                            self.relay.confirm_worker_terminal(message, worker=relay_worker)
                except Exception as error:
                    cleanup = error_text(error)
            if terminal is not None:
                if terminal['cleanup']:
                    count = len(terminal['cleanup'])
                    first = terminal['cleanup'][0][:400]
                    cleanup = f'Worker terminal reported {count} cleanup failure(s): {first}'
                elif primary is None and capture is not None and not (
                    stop_confirmed and terminal['primary'] == 'STOPPED' and 1 <= terminal['frames'] <= 480
                ):
                    cleanup = 'Inert worker did not stop normally'
            if stop_delivery_error is not None and cleanup is None and (
                worker_failure is None or terminal is None or terminal['primary'] != 'FAILED'
            ):
                cleanup = f'STOP delivery unconfirmed: {stop_delivery_error}'
        recorder_stderr = bool(media and media.stderr)
        media_cleanup = media.cleanup_failures if media else ()
        stderr_delivery = media.stderr_delivery_failure if media else None
        if stderr_delivery is not None:
            media_delivery.insert(0, f'{stderr_delivery.path}: {stderr_delivery.reason}')
        result = {'binding': self.fields, 'invocation': invocation, 'transcript': records,
                  'capture': capture, 'terminal': terminal, 'recorder_stderr_observed': recorder_stderr}
        if worker_failure is not None:
            result['worker_failure'] = worker_failure
        if stop_delivery_error is not None:
            result['stop_delivery_error'] = stop_delivery_error
        try:
            self.record('inert-exchange.json', result)
        except Exception as error:
            delivery = f'inert-exchange.json: {error_text(error)}'
        if primary or cleanup or delivery or media_cleanup or media_delivery:
            failure = ExchangeFailure(primary, cleanup, delivery, media_cleanup=media_cleanup,
                                      media_delivery=media_delivery, recorder_stderr_observed=recorder_stderr)
            failure.worker_failure = worker_failure
            failure.stop_delivery_error = stop_delivery_error
            raise failure
        return result

    def capture_pcm(self, media, receive, media_delivery):
        from qt_capture import pcm_metrics

        raw = bytearray()
        progress = False
        retained = False
        before = media.sample_playback(media.deadline)
        try:
            while len(raw) < 1024 * 1024:
                media.remaining(media.deadline)
                events = media.poll(media.deadline)
                require('watchdog' not in events, 'Watchdog ended during capture')
                if 'status' in events:
                    message = receive(media.deadline)
                    require(message['type'] == 'STATUS', 'Unexpected inert capture message')
                    progress = message['payload']['audio_frames'] > 0 and message['payload']['video_frames'] > 0
                require('worker' not in events, 'Worker ended during capture')
                if 'pcm' in events:
                    raw.extend(media.read_pcm(1024 * 1024 - len(raw), media.deadline))
                if not progress or not raw:
                    continue
                try:
                    pcm_metrics(bytes(raw))
                except ValueError:
                    continue
                try:
                    receipt = media.retain('inert-monitor.pcm', bytes(raw))
                except Exception as error:
                    media_delivery.append(f'inert-monitor.pcm: {type(error).__name__}: {error}'[:512])
                    return None
                retained = True
                after = media.sample_playback(media.deadline)
                require(before == after, 'Inert PCM is not bound to a stable playback observation')
                return {'result': 'PASS', 'pcm': receipt, 'before': before, 'after': after}
            raise ValueError('Inert PCM did not match the oracle within the byte bound')
        except Exception:
            if raw and not retained:
                try:
                    media.retain('inert-partial-monitor.pcm', bytes(raw))
                except Exception as error:
                    media_delivery.append(f'inert-partial-monitor.pcm: {type(error).__name__}: {error}'[:512])
            raise

def main():
    require(sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
            and Path(__file__).absolute() == RUNNER / 'inert_controller.py'
            and Path(__file__).resolve() == Path(__file__).absolute(),
            'Use the independently pinned installed controller with -I -S -B')
    parser = ArgumentParser(description=__doc__)
    for option in ('approval', 'runner-manifest', 'endpoint-receipt', 'evidence'):
        parser.add_argument('--' + option, type=Path, required=True)
    parser.add_argument('--approval-sha256', required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(RUNNER))
    from inert_inputs import admit

    approval, readiness, readiness_raw = admit(args.approval, args.approval_sha256, args.evidence,
                                               args.runner_manifest, args.endpoint_receipt)
    from managed_run import run_inert

    one = HarmlessRun(approval, readiness, args.evidence)
    one.record('inert-intent.json', {'binding': approval['binding'], 'approval_sha256': args.approval_sha256,
                                    'scope': 'd1-pulse-relay-harmless'})
    one.retain('endpoint-readiness.json', readiness_raw)
    return run_inert(args.evidence / 'run.json', approval['payload_sha256'], one)


if __name__ == '__main__':
    raise SystemExit(main())
