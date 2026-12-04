"""Native fixture handoff inside the existing managed gate and watchdog."""

from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import select
import stat
import time

import launch_authority as authority
from native_authorization import LaunchBinding
from native_observer import Seqpacket, check_evidence_receipt, controller_exchange, require
from native_stage import CONTENT, CORE, make_plan, read_record
from private_media import PULSE_FRONTEND, expected_endpoints
from private_x11 import ViewportObserver
from pulse_producer import AttributedMedia
from pulse_relay import PulseRelay


EVIDENCE = Path('/var/lib/retrovault-d1-evidence/d1-managed-fceumm-32')
STAGE = Path('/var/lib/retrovault-d1-stage/d1-managed-fceumm-32')
RELEASE = Path('/run/retrovault-d1-qualification/release')
PERMIT_DIRECTORY = Path('/var/lib/retrovault-d1-permits/d1-managed-fceumm-32')
FIELDS = ('vm_uuid', 'dmi', 'boot_id', 'manifest_sha256', 'runtime_sha256', 'archive_sha256',
          'core_sha256', 'content_sha256', 'run_id')
CONTROL_FIELDS = {*FIELDS, 'version', 'permit_directory_identity', 'permit_sha256',
                  'endpoint_receipt_sha256', 'relay_qualification_sha256', 'mac'}
SIDE_FIELDS = ('run_id', 'manifest_sha256', 'runtime_sha256', 'plan_sha256', 'boot_id', 'invocation')
DIGEST = re.compile(r'[0-9a-f]{64}')
PULSE_PACKAGE_BINARIES = {
    'pulseaudio': '6a67e8162ca4d26c509c36681f34284308c7280aa66ee7a261faa01020cd4ca2',
    'pactl': '36b7dd2546c9beb6b45d6ed70f26268dc908ab047b18c55014bb51eb74b951eb',
    'parec': 'bc5d5853a18939d7d0ce9696e43ea4d095fa189d5c6bec4f73bdbcefdcb6a625',
}
NATIVE_RECORD_NAMES = frozenset((
    'native-run-reservation.json',
    'native-held-admission.json',
    'native-launch-plan.json',
    'native-x11-preflight.json',
    'native-pulse-preflight.json',
    'native-pulse-relay.json',
    'native-grant-issue.json',
    'native-grant-consumption.json',
    'native-exchange.json',
))


def canonical(value):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'),
                       allow_nan=False) + '\n').encode('ascii')


def _live_guest(fields):
    require(Path('/proc/sys/kernel/random/boot_id').read_text().strip() == fields['boot_id']
            and Path('/sys/class/dmi/id/product_uuid').read_text().strip() == fields['dmi']
            and Path('/sys/class/net/enp0s3/address').read_text().strip() == fields['mac'],
            'Approved boot, DMI or MAC changed')


def _qualified_relay(expected_sha256, endpoints):
    """Require independently approved no-core evidence before reserving a live permit."""
    require(type(expected_sha256) is str and DIGEST.fullmatch(expected_sha256),
            'Reviewed harmless Pulse relay evidence is required')
    raw = read_record(STAGE / 'relay-qualification.json', 8192)
    require(sha256(raw).hexdigest() == expected_sha256, 'Harmless Pulse relay evidence pin differs')
    document = json.loads(raw)
    require(type(document) is dict and document.keys() == {
        'schema_version', 'scope', 'result', 'core_loaded', 'evidence_manifest_sha256',
        'observer_sources', 'endpoint_config', 'trusted_executables',
    } and raw == canonical(document)
        and type(document['schema_version']) is int and document['schema_version'] == 1
        and document['scope'] == 'd1-pulse-relay-harmless'
        and document['result'] == 'PASS' and document['core_loaded'] is False
        and type(document['evidence_manifest_sha256']) is str
        and DIGEST.fullmatch(document['evidence_manifest_sha256']),
        'Harmless Pulse relay evidence is invalid or incomplete')
    observer_names = ('managed_native.py', 'native_observer.py', 'native_capture.py',
                      'private_media.py', 'pulse_producer.py', 'pulse_relay.py')
    observed = {name: sha256(read_record(Path(__file__).absolute().with_name(name), 65536)).hexdigest()
                for name in observer_names}
    endpoints_policy = {name: endpoints['pulse_policy'][name]
                        for name in ('config_sha256', 'daemon_conf_sha256')}
    bin_dir = Path('/usr/bin')
    parec = bin_dir / 'parec'
    require(parec.is_symlink() and parec.lstat().st_uid == parec.lstat().st_gid == 0
            and os.readlink(parec) == 'pacat', 'Pinned Pulse recorder entry differs')
    trusted = {
        name: sha256(read_record(bin_dir / ('pacat' if name == 'parec' else name), 1024 * 1024)).hexdigest()
        for name in PULSE_PACKAGE_BINARIES
    }
    require(trusted == PULSE_PACKAGE_BINARIES, 'Installed Pulse executable bytes differ from the pinned package')
    require(document['observer_sources'] == observed and document['endpoint_config'] == endpoints_policy
            and document['trusted_executables'] == trusted,
            'Harmless Pulse relay evidence used a different implementation or endpoint policy')
    return document['evidence_manifest_sha256']


def _directory_identity(fd):
    status = os.fstat(fd)
    return (status.st_dev, status.st_ino)


@contextmanager
def owned_socket(sock, cleanup, label):
    """Record an owned socket close failure while the body outcome propagates."""
    try:
        yield sock
    finally:
        try:
            sock.close()
        except OSError as error:
            cleanup.append(f'{label} close: {type(error).__name__}: {error}'[:256])


@contextmanager
def directory(path, *, release=False):
    require(path.is_absolute() and path == Path(os.path.normpath(path)), 'Noncanonical observer directory')
    # Resolve one component at a time. The worker cannot replace any ancestor.
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for index, item in enumerate(path.parts[1:], 2):
            new = os.open(item, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = new
            info = os.fstat(fd)
            if index < len(path.parts):
                require(info.st_uid == info.st_gid == 0 and not info.st_mode & 0o022,
                        'Unprotected observer directory ancestor')
            else:
                require(info.st_uid == 0 and info.st_gid == (60321 if release else 0)
                        and stat.S_IMODE(info.st_mode) == (0o750 if release else 0o700),
                        'Unexpected observer directory identity or permissions')
        yield fd
    finally:
        os.close(fd)


def retain(directory_fd, name, raw):
    require(type(name) is str and name in NATIVE_RECORD_NAMES
            and type(raw) is bytes and 0 < len(raw) <= 1024 * 1024,
            'Unexpected native observer record')
    flags = os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_RDWR
    fd = os.open(name, flags, 0o600, dir_fd=directory_fd)
    with os.fdopen(fd, 'w+b') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
        stream.seek(0)
        require(stream.read(len(raw)+1) == raw, 'Native evidence readback differs')
        opened = os.fstat(stream.fileno())
        named = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        require((opened.st_dev, opened.st_ino) == (named.st_dev, named.st_ino)
                and opened.st_nlink == named.st_nlink == 1, 'Native evidence entry was replaced')
    os.fsync(directory_fd)
    return {'path': name, 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}


@contextmanager
def reserved_run(control_path, expected_sha256, output, manifest_sha256):
    require(output == EVIDENCE / 'run.json' and control_path.is_absolute()
            and control_path == Path(os.path.normpath(control_path)),
            'Use the fixed durable run evidence and an absolute control path')
    require(type(expected_sha256) is str and DIGEST.fullmatch(expected_sha256), 'Missing control pin')
    raw = read_record(control_path, 4096)
    require(sha256(raw).hexdigest() == expected_sha256, 'Detached launch control digest differs')
    fields = json.loads(raw)
    require(type(fields) is dict and fields.keys() == CONTROL_FIELDS and raw == canonical(fields)
            and type(fields['version']) is int and fields['version'] == 2
            and fields['manifest_sha256'] == manifest_sha256
            and fields['core_sha256'] == CORE[2] and fields['content_sha256'] == CONTENT[2]
            and type(fields['permit_directory_identity']) is list
            and len(fields['permit_directory_identity']) == 2
            and all(type(value) is int and value > 0 for value in fields['permit_directory_identity'])
            and type(fields['mac']) is str and re.fullmatch(r'(?:[a-f0-9]{2}:){5}[a-f0-9]{2}', fields['mac']),
            'Detached launch controls differ from the fixed fixture')
    _live_guest(fields)
    # The externally approved control digest pins the exact readiness receipt
    # from this guest. Its live endpoints are verified again before any spend.
    endpoint_raw = read_record(STAGE / 'endpoint-readiness.json', 32768)
    require(sha256(endpoint_raw).hexdigest() == fields['endpoint_receipt_sha256'],
            'Independent endpoint receipt digest differs')
    endpoint_receipt = json.loads(endpoint_raw)
    endpoints = expected_endpoints(endpoint_receipt)
    require(endpoints['boot_id'] == fields['boot_id'], 'Endpoint receipt is from another boot')
    qualification = _qualified_relay(fields['relay_qualification_sha256'], endpoints)
    with directory(EVIDENCE) as evidence_fd, directory(PERMIT_DIRECTORY) as permit_fd, \
            directory(RELEASE, release=True) as release_fd:
        evidence_identity = _directory_identity(evidence_fd)
        permit_identity = tuple(fields['permit_directory_identity'])
        reservation = authority.reserve_permit(permit_fd, permit_identity, fields['permit_sha256'],
                                               {name: fields[name] for name in FIELDS}, evidence_identity)
        run = NativeRun(fields, endpoint_receipt, endpoints, evidence_fd, evidence_identity,
                        permit_fd, permit_identity, release_fd, reservation)
        run.record('native-run-reservation.json', {'controls_sha256': expected_sha256,
                    'permit_sha256': reservation.permit_sha256, 'permit': reservation.permit.record(),
                    'reservation': reservation.marker.record(), 'relay_evidence_manifest_sha256': qualification})
        yield run


class NativeRun:
    def __init__(self, fields, endpoint_receipt, endpoints, evidence_fd, evidence_identity,
                 permit_fd, permit_identity, release_fd, reservation):
        self.fields = fields
        self.endpoint_receipt = endpoint_receipt
        self.endpoints = endpoints
        self.evidence_fd = evidence_fd
        self.evidence_identity = evidence_identity
        self.permit_fd = permit_fd
        self.permit_identity = permit_identity
        self.release_fd = release_fd
        self.release_identity = _directory_identity(release_fd)
        self.reservation = reservation
        self.binding = self.plan = self.context = None
        self.relay = None

    def start_relay(self, deadline):
        require(self.relay is None, 'A relay already belongs to this run')
        pulse = self.endpoints['pulse']
        backend = {**pulse['socket'], 'pid': pulse['pid'], 'uid': pulse['uid'], 'gid': pulse['gid']}
        self.relay = PulseRelay(PULSE_FRONTEND, backend, deadline=deadline)
        self.relay.start()

    def close_relay(self):
        if self.relay is None:
            return None
        return self.relay.close()

    def record(self, name, value):
        raw = canonical(value)
        receipt = retain(self.evidence_fd, name, raw)
        check_evidence_receipt(receipt, name, raw)
        return receipt

    def held(self, invocation, worker_pid, admission, objects, startup_deadline_ns):
        require(self.binding is None and time.monotonic_ns() < startup_deadline_ns,
                'Held-worker handoff is unavailable or expired')
        _live_guest(self.fields)
        admitted = self.record('native-held-admission.json', {
            'identities': {name: self.fields[name] for name in FIELDS}, 'invocation': invocation,
            'worker_pid': worker_pid, 'observer_pid': os.getpid(), 'evidence': admission,
        })
        self.plan = make_plan(self.fields, admitted['sha256'], objects)
        self.binding = LaunchBinding(
            **{name: self.fields[name] for name in FIELDS}, plan_sha256=self.plan.sha256,
            invocation=invocation, worker_pid=worker_pid, observer_pid=os.getpid())
        subset = {name: getattr(self.binding, name) for name in SIDE_FIELDS}
        self.context, raw = authority.publish_worker_context(
            self.release_fd, self.release_identity, subset, self.plan.request, startup_deadline_ns)
        self.context_raw = raw
        authority.retain_worker_context(self.evidence_fd, self.evidence_identity, self.context, raw)
        self.record('native-launch-plan.json', {'binding': asdict(self.binding), 'plan': asdict(self.plan),
                                                'admission': admitted})

    def _confirm_context(self):
        fd = os.open(authority.CONTEXT_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                     dir_fd=self.release_fd)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            require((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    == self.context.identity and stat.S_ISREG(info.st_mode)
                    and info.st_uid == 0 and info.st_gid == 60321 and info.st_nlink == 1
                    and stat.S_IMODE(info.st_mode) == 0o440 and source.read(4097) == self.context_raw,
                    'Worker startup context changed after release')
            named = os.stat(authority.CONTEXT_NAME, dir_fd=self.release_fd, follow_symlinks=False)
            require((named.st_dev, named.st_ino, named.st_size, named.st_mtime_ns, named.st_ctime_ns)
                    == self.context.identity, 'Named worker startup context differs')

    def exchange(self, listener, watchdog, pidfd, observe_live, startup, whole, *, socket_cleanup):
        remaining = startup - time.monotonic()
        require(remaining > 0 and select.select([listener, watchdog, pidfd], [], [], remaining)[0] == [listener],
                'Managed worker connection is unavailable or independent termination began')
        require(time.monotonic() < startup, 'Worker connection crossed the startup deadline')
        listener.setblocking(False)
        connected, _ = listener.accept()
        with owned_socket(connected, socket_cleanup, 'accepted worker socket'):
            binding = self.binding
            transport = Seqpacket(connected, watchdog, pidfd)
            viewport = ViewportObserver(self.endpoints)
            media = AttributedMedia(EVIDENCE, connected, watchdog, pidfd, self.endpoint_receipt,
                                    viewport, binding.worker_pid, deadline=whole, relay=self.relay)

            def observe_current(deadline):
                require(time.monotonic() < deadline, 'Managed observer startup deadline expired')
                _live_guest(self.fields)
                observe_live(deadline)
                self._confirm_context()
                require(time.monotonic() < deadline, 'Live observation crossed startup deadline')
                return binding

            observe_current(startup)
            transport.confirm(binding)
            self.relay.bind_worker(binding.worker_pid, 60321, 60321, pidfd, boot_id=binding.boot_id,
                                   invocation=binding.invocation, run_id=binding.run_id)
            x11 = viewport.preflight(startup)
            self.record('native-x11-preflight.json', {'binding': asdict(binding), 'x11': x11})
            observed, pulse = media.preconfigure(startup)
            require(observed == self.endpoints and viewport.preflight(startup) == x11,
                    'Private media route changed during preflight')
            self.record('native-pulse-preflight.json', {'binding': asdict(binding), 'relay': pulse,
                        'endpoints': observed, 'qualification_sha256': self.fields['relay_qualification_sha256']})
            observe_current(startup)
            transport.confirm(binding)
            issued = authority.issue_grant(self.permit_fd, self.permit_identity, self.reservation,
                                           self.evidence_fd, self.evidence_identity, binding)
            self.record('native-grant-issue.json', {'binding': asdict(binding), 'grant': issued.grant.record(),
                        'permit_sha256': issued.permit_sha256, 'issue_intent': issued.issue_intent.record()})

            def verify_endpoints(deadline):
                observed, current = media.preconfigure(deadline)
                require(observed == self.endpoints and current == pulse and viewport.preflight(deadline) == x11,
                        'Private media route changed before CONFIGURE')
                return self.endpoints

            def open_media(media_binding, deadline):
                require(media_binding['endpoints'] == self.endpoints
                        and media_binding['run_id'] == binding.run_id
                        and media_binding['invocation'] == binding.invocation,
                        'Capture authority differs from the admitted diagnostic')
                media.deadline = deadline
                return media

            return controller_exchange(transport, binding, self.plan, grant_directory_fd=self.evidence_fd,
                grant_sha256=issued.grant.sha256, observe_binding=observe_current, endpoints=self.endpoints,
                verify_endpoints=verify_endpoints, before_configure=self.relay.configure_handoff, make_media=open_media,
                relay=self.relay, retain=lambda name, raw: retain(self.evidence_fd, name, raw),
                startup_deadline=startup, hard_deadline=whole)
