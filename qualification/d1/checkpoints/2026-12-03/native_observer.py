"""Native diagnostic exchange for the independently verified D1 observer.

This module has no launch entry point. The managed runner must supply the
held gate's live authority, one accepted seqpacket and root-owned evidence.
"""

from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from functools import partial
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import select
import socket
import struct
import time

from services.libretro_runtime.launch_boundary import LaunchPlan
from services.libretro_runtime.protocol import Decoder, Transcript, encode

from native_authorization import ConsumptionReceipt, LaunchBinding, consume_grant
from native_capture import CaptureFailure, observe
from private_media import MediaCloseFailure, MediaEvidenceDeliveryFailure


CORE = '11813e035cf5b2055025762677a1ce87424856f3784a5dbbdb51e825fa3a6e54'
CONTENT = '40d1330b4d62921d543db5e57a2d3ba96f36453968b7a29b652425c1e39fa291'
OPTIONS = '4fc963e20a98b208615dde5e9cba35fe7f2d0976371eac2ea18178bbb55e6afc'
FRAME_LIMIT = 4096
TRANSCRIPT_LIMIT = 65536
WORKLOAD_ID = 60321


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def canonical_value(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def check_plan(binding, plan):
    require(type(binding) is LaunchBinding and type(plan) is LaunchPlan, 'Exact binding and plan required')
    plan.validate()
    request = plan.request
    require(plan.sha256 == binding.plan_sha256
            and plan.runtime_tree_sha256 == binding.runtime_sha256
            and request.build_manifest_sha256 == binding.manifest_sha256
            and request.run_id == binding.run_id
            and request.core_path == '/d1/core/fceumm_libretro.so'
            and request.content_path == '/d1/content/fixture.nes'
            and request.core_sha256 == binding.core_sha256 == CORE
            and request.content_sha256 == binding.content_sha256 == CONTENT
            and request.absent_options == (),
            'Launch plan differs from the authority-bound diagnostic')


def check_ready(ready):
    options = ready['options']
    require(len(options) == 43 and sha256(canonical_value(options)).hexdigest() == OPTIONS
            and ready['width'] == 256 and ready['height'] == 224
            and ready['sample_rate'] == 48000 and ready['fps'] == 1008307711 / 16777215,
            'Native READY differs from the frozen full option map or AV contract')


class Seqpacket:
    """Reuse the held worker's accepted socket, pidfd and watchdog connection."""

    def __init__(self, channel, watchdog, pidfd, *, monotonic=time.monotonic):
        require(channel.family == socket.AF_UNIX
                and channel.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) == socket.SOCK_SEQPACKET,
                'Native worker channel is not AF_UNIX/SOCK_SEQPACKET')
        self.channel, self.watchdog, self.pidfd = channel, watchdog, pidfd
        self.monotonic = monotonic

    def confirm(self, binding):
        peer = self.channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        require(struct.unpack('=iii', peer) == (binding.worker_pid, WORKLOAD_ID, WORKLOAD_ID),
                'Accepted peer differs from the verified held worker')
        with Path(f'/proc/self/fdinfo/{self.pidfd}').open('rb') as fdinfo:
            raw = fdinfo.read(4097)
        pids = [line.split() for line in raw.splitlines() if line.startswith(b'Pid:')]
        require(len(raw) <= 4096 and pids == [[b'Pid:', str(binding.worker_pid).encode()]],
                'pidfd does not identify the accepted worker')
        require(not select.select([self.watchdog,self.pidfd], [], [], 0)[0],
                'Independent termination ready before native admission')

    def _wait(self, deadline, *, sending):
        remaining = deadline-self.monotonic()
        require(remaining > 0, 'Managed worker deadline elapsed')
        readers = [self.watchdog,self.pidfd]
        if not sending:
            readers.append(self.channel)
        ready, writable, _ = select.select(readers,[self.channel] if sending else [],[],remaining)
        require(self.monotonic() < deadline, 'Worker deadline crossed during readiness wait')
        require(self.watchdog not in ready, 'Watchdog requested termination')
        if sending:
            require(self.pidfd not in ready and self.channel in writable, 'Worker exited or cannot receive')
        else:
            # A completed worker can become readable with its final packet.
            require(self.channel in ready, 'Worker exited before its next packet or deadline elapsed')

    def send(self, wire, deadline, *, handoff=None):
        self._wait(deadline,sending=True)
        with handoff(deadline) if handoff is not None else nullcontext():
            require(self.monotonic() < deadline
                    and not select.select([self.watchdog, self.pidfd], [], [], 0)[0],
                    'Worker exited or independent termination began before native send')
            require(self.channel.send(wire, socket.MSG_DONTWAIT) == len(wire), 'Short native packet write')

    def receive(self, deadline):
        self._wait(deadline,sending=False)
        wire, ancillary, flags, _ = self.channel.recvmsg(FRAME_LIMIT,0,socket.MSG_DONTWAIT)
        require(wire and not ancillary and not flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC),
                'Malformed, truncated, or closed worker channel')
        return wire


class ExchangeFailure(RuntimeError):
    def __init__(self, primary, cleanup, delivery, *, media_cleanup=(), media_delivery=(),
                 recorder_stderr_observed=False):
        super().__init__(primary or 'Native exchange did not complete cleanly')
        self.primary, self.cleanup, self.delivery = primary, cleanup, delivery
        self.media_cleanup = tuple(media_cleanup)
        self.media_delivery = tuple(media_delivery)
        self.recorder_stderr_observed = recorder_stderr_observed


def error_text(error):
    return (type(error).__name__+': '+str(error))[:512]


def check_evidence_receipt(receipt, name, encoded):
    require(type(receipt) is dict and receipt == {
        'path':name,'bytes':len(encoded),'sha256':sha256(encoded).hexdigest()},
        'Evidence receipt does not bind exact observer bytes')


def controller_exchange(transport, binding, plan, *, grant_directory_fd, grant_sha256,
                        observe_binding, endpoints, verify_endpoints, before_configure, make_media, relay, retain,
                        startup_deadline, hard_deadline, monotonic=time.monotonic):
    """Drive one diagnostic. The outer watchdog still owns failure containment.

    observe_binding returns a freshly verified binding from the trusted runner.
    It does not read worker messages or the grant to establish live identities.
    make_media is the private capture context, always closed before STOP.
    """
    check_plan(binding,plan)
    now = monotonic()
    require(isfinite(startup_deadline) and isfinite(hard_deadline)
            and now < startup_deadline <= hard_deadline and startup_deadline-now <= 15,
            'Invalid manager-bound startup deadline')
    require(type(endpoints) is dict and bool(endpoints),'Missing pinned private endpoints')
    transcript = Transcript(binding.run_id)
    relay_worker = {'pid': binding.worker_pid, 'uid': WORKLOAD_ID, 'gid': WORKLOAD_ID, 'boot_id': binding.boot_id,
                    'invocation': binding.invocation, 'run_id': binding.run_id}
    records = []
    total = 0
    configure_attempted = False
    stop_attempted = False
    receipt = None
    capture = None
    media_port = None
    media_cleanup = []
    media_delivery = []

    def record(direction, message, wire):
        nonlocal total
        total += len(wire)
        require(0 < len(wire) <= FRAME_LIMIT and total <= TRANSCRIPT_LIMIT,
                'Native exchange transcript exceeded bounds')
        transcript.observe(direction,message)
        records.append({'direction':direction,'wire_hex':wire.hex(),'message':message})

    def send(kind, sequence, payload, deadline, *, handoff=None):
        nonlocal configure_attempted
        message = {'version':1,'run_id':binding.run_id,'sequence':sequence,'type':kind,'payload':payload}
        wire = encode(message)
        record('parent',message,wire)
        entry = records[-1]
        entry['delivery'] = 'uncertain'
        if kind == 'CONFIGURE':
            configure_attempted = True

            @contextmanager
            def record_handoff(cutoff):
                with before_configure(cutoff):
                    yield
                    # The exact write returned. The relay can still refuse
                    # forwarding after this point, without changing delivery.
                    entry['delivery'] = 'confirmed'

            transport.send(wire, deadline, handoff=record_handoff)
        else:
            transport.send(wire, deadline, handoff=handoff)
        entry['delivery'] = 'confirmed'

    def receive(deadline, *, during_stop=False):
        wire = transport.receive(deadline)
        require(type(wire) is bytes and 0 < len(wire) <= FRAME_LIMIT, 'Worker frame exceeds bound')
        decoder = Decoder()
        messages = decoder.feed(wire)
        decoder.eof()
        require(len(messages) == 1, 'Expected exactly one worker message per packet')
        message = messages[0]
        record('worker',message,wire)
        if message['type']=='FAILURE' and not during_stop:
            raise ValueError('Managed worker failed: '+message['payload']['error'])
        return message

    def confirm():
        require(monotonic() < startup_deadline, 'Startup deadline elapsed')
        require(observe_binding(startup_deadline) == binding,
                'Held invocation, boot, artifacts or approval context changed')
        transport.confirm(binding)
        require(verify_endpoints(startup_deadline) == endpoints,
                'Held worker private endpoints changed before CONFIGURE')
        require(monotonic() < startup_deadline, 'Startup deadline elapsed during verification')

    def stop(*, relay_shutdown=False):
        nonlocal stop_attempted, terminal
        stop_attempted = True
        deadline = min(hard_deadline,monotonic()+3)
        sequence = transcript.seq['parent']+1
        handoff = partial(relay.stop_handoff, worker=relay_worker, sequence=sequence) if relay_shutdown else None
        send('STOP',sequence,{},deadline,handoff=handoff)
        while True:
            message = receive(deadline,during_stop=True)
            if message['type'] == 'TERMINAL':
                terminal = message['payload']
                if primary is None:
                    require(terminal['primary']=='STOPPED' and terminal['cleanup']==[]
                            and 1 <= terminal['frames'] <= 480, 'Worker terminal outcome differs')
                else:
                    require(terminal['cleanup']==[], 'Worker reported cleanup failures after STOP')
                if relay_shutdown:
                    require(monotonic() < deadline, 'Native STOP terminal crossed its deadline')
                    relay.confirm_worker_terminal(message, worker=relay_worker)
                return terminal

    def retain_record(name, report):
        encoded = canonical_value(report)+b'\n'
        check_evidence_receipt(retain(name,encoded),name,encoded)

    primary = None
    cleanup = None
    terminal = None
    try:
        confirm()
        consumed = consume_grant(grant_directory_fd,grant_sha256,binding)
        require(type(consumed) is ConsumptionReceipt and consumed.binding == binding
                and consumed.grant_sha256 == grant_sha256,
                'Consumption receipt differs from the exact launch grant')
        receipt = asdict(consumed)
        retain_record('native-grant-consumption.json',receipt)
        confirm()
        configure = asdict(plan.request)
        configure['absent_options'] = []
        send('CONFIGURE',1,{'request':configure},startup_deadline)
        ready = receive(startup_deadline)
        require(ready['type']=='READY', 'Expected native READY before START')
        check_ready(ready['payload'])
        start_at = monotonic()
        media_deadline = start_at+5
        require(start_at < startup_deadline and media_deadline <= hard_deadline, 'No bounded capture time')
        send('START',2,{},startup_deadline)
        started = receive(min(media_deadline,startup_deadline))
        require(started['type']=='STARTED' and started['payload']=={'frames':1},
                'Expected the diagnostic first frame')
        media_binding = {'run_id':binding.run_id,'invocation':binding.invocation,
                         'boot_id':binding.boot_id,'payload_sha256':binding.manifest_sha256,
                         'worker_pid':binding.worker_pid,'endpoints':endpoints}
        media_port = make_media(media_binding,media_deadline)
        with media_port as media:
            capture = observe(media, media_binding, start_at, lambda:receive(media_deadline))
        require(monotonic() <= media_deadline,'Private media path exceeded its deadline')
        relay_shutdown = not (media_port.cleanup_failures or media_port.stderr
                              or media_port.stderr_delivery_failure)
        terminal = stop(relay_shutdown=relay_shutdown)
    except Exception as error:
        if not isinstance(error, MediaCloseFailure):
            primary = error_text(error)
        media_cleanup.extend(str(note)[:512] for note in getattr(error,'__notes__',[])[:8])
        if isinstance(error,CaptureFailure):
            capture = {'result':'FAIL','report':error.failure,'receipt':error.receipt}
            delivery_failure = error.failure['failed_retention']
            if delivery_failure is not None:
                media_delivery.append(f"{delivery_failure['path']}: {delivery_failure['reason']}")
            media_delivery.extend(error.failure['retention_errors'][:8])
        if configure_attempted and not stop_attempted and transcript.state != 'TERMINAL':
            try:
                terminal = stop()
            except Exception as stopping:
                cleanup = error_text(stopping)
    media_cleanup.extend(getattr(media_port, 'cleanup_failures', ()))
    recorder_stderr_observed = bool(getattr(media_port, 'stderr', None))
    stderr_delivery = getattr(media_port, 'stderr_delivery_failure', None)
    if type(stderr_delivery) is MediaEvidenceDeliveryFailure:
        media_delivery.insert(0, f'{stderr_delivery.path}: {stderr_delivery.reason}')
    result = {'binding':asdict(binding),'grant':receipt,'transcript':records,'capture':capture,
              'terminal':terminal,'primary':primary,'cleanup_failure':cleanup,
              'private_media_cleanup_diagnostics':media_cleanup, 'private_media_delivery_failures':media_delivery,
              'recorder_stderr_observed':recorder_stderr_observed}
    try:
        retain_record('native-exchange.json',result)
    except Exception as error:
        delivery = error_text(error)
        raise ExchangeFailure(primary, cleanup, delivery, media_cleanup=media_cleanup,
                              media_delivery=media_delivery, recorder_stderr_observed=recorder_stderr_observed) from error
    if primary is not None or cleanup is not None or media_cleanup or media_delivery:
        raise ExchangeFailure(primary, cleanup, None, media_cleanup=media_cleanup,
                              media_delivery=media_delivery, recorder_stderr_observed=recorder_stderr_observed)
    return result
