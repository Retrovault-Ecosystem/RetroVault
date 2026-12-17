"""Fixed disposable D1 probe. It only reads data and checks the startup wire."""

from collections import deque
from dataclasses import asdict
import json
import os
import sys
import time

from .containment_limits import measure_limits
from .containment_probe import ContainmentChallenge, DESCENDANT_SCENARIOS, measure_containment
from .models import LaunchRequest, Limits
from .protocol import Decoder, encode
from .worker_artifact_paths import observe_worker_path


CORE_FIXTURE = b'D1 harmless probe: synthetic core bytes\n'
CONTENT_FIXTURE = b'D1 harmless probe: synthetic NES bytes\n'
RELEASE = b'R'


def probe(run_id: str, core_path: str, content_path: str, challenge_json: str | None = None,
          *, worker_request: LaunchRequest | None = None) -> None:
    if os.getpid() != 1:
        raise RuntimeError('Expected the harmless probe to own its PID namespace.')
    namespace = os.readlink('/proc/self/ns/mnt')
    challenge = None
    if challenge_json is not None:
        challenge = ContainmentChallenge(**json.loads(challenge_json))
        challenge.validate()
        if challenge.scenario == 'setup-stall':
            time.sleep(30)
            raise RuntimeError('Setup-stall fixture outlived its deadline.')
    try:
        artifacts = tuple(observe_worker_path(path) for path in (core_path, content_path))
        report = {'namespace': namespace, 'artifacts': [asdict(artifact) for artifact in artifacts]}
        if challenge is not None:
            report['containment'] = measure_containment(challenge)
            if challenge.scenario == 'resource-limits':
                limits = Limits()
                report['limits'] = measure_limits(memory_bytes=limits.memory_bytes,
                                                  storage_bytes=limits.storage_bytes)
            if challenge.scenario in DESCENDANT_SCENARIOS:
                descendant = os.fork()
                if descendant == 0:
                    for fd in (0, 1, 2):
                        os.close(fd)
                    time.sleep(30)
                    os._exit(1)
                report['descendant_local_pid'] = descendant
    except (OSError, ValueError) as exc:
        # Keep the failed probe available for observation and owned cleanup.
        print(json.dumps({'namespace': namespace, 'error': str(exc)[:384]}), flush=True)
        os.read(0, 1)
        raise SystemExit(1)
    print(json.dumps(report), flush=True)
    if os.read(0, 1) != RELEASE:
        raise RuntimeError('Harmless probe received no release.')

    if worker_request is not None:
        if ((worker_request.core_sha256, worker_request.content_sha256)
                != tuple(info.sha256 for info in artifacts)):
            raise ValueError('Worker request differs from gated fixture digests.')
        sys.addaudithook(_refuse_native_load)
        from .worker import run_harmless_worker
        raise SystemExit(run_harmless_worker(_FixturePipes(), worker_request))

    decoder = Decoder()
    message = None
    while decoder.total < 4096 and message is None:
        data = os.read(0, 4096 - decoder.total)
        if not data:
            break
        decoded = decoder.feed(data)
        if decoded:
            if len(decoded) != 1 or decoder.buffer:
                raise ValueError('Expected exactly one harmless probe CONFIGURE frame.')
            message = decoded[0]
    if (message is None or message['run_id'] != run_id
            or message['type'] != 'CONFIGURE' or message['sequence'] != 1):
        raise ValueError('Wrong harmless probe CONFIGURE envelope.')
    request = message['payload']['request']
    if ((request['core_path'], request['core_sha256']) != (core_path, artifacts[0].sha256)
            or (request['content_path'], request['content_sha256']) != (content_path, artifacts[1].sha256)):
        raise ValueError('Harmless probe configuration differs from the observed artifacts.')
    if challenge is not None and challenge.scenario in DESCENDANT_SCENARIOS:
        time.sleep(30)
        raise RuntimeError('Workload-stall fixture outlived its deadline.')
    terminal = encode({
        'version': 1, 'run_id': run_id, 'sequence': 1, 'type': 'TERMINAL',
        'payload': {'primary': 'STOPPED', 'cleanup': [], 'frames': 0},
    })
    sys.stdout.buffer.write(terminal)
    sys.stdout.buffer.flush()


def _refuse_native_load(event, _args):
    if event in ('ctypes.dlopen', 'ctypes.dlsym'):
        raise RuntimeError('Native library loading is disabled for the harmless worker.')


class _FixturePipes:
    def __init__(self):
        self.decoder = Decoder()
        self.pending = deque()
        os.set_blocking(0, False)
        os.set_blocking(1, False)

    def receive(self):
        if not self.pending:
            try:
                chunk = os.read(0, 4096)
            except BlockingIOError:
                return None
            if not chunk:
                self.decoder.eof()
                raise BrokenPipeError('Supervisor input closed before STOP.')
            self.pending.extend(self.decoder.feed(chunk))
            if self.decoder.total > 3 * 4096:
                raise ValueError('Harmless worker input exceeded its budget.')
        return self.pending.popleft() if self.pending else None

    def send(self, message):
        frame = encode(message)
        if len(frame) > 4096 or os.write(1, frame) != len(frame):
            raise OSError('Short or oversized harmless worker output.')


def worker_probe(request_json: str) -> None:
    request = json.loads(request_json)
    request['absent_options'] = tuple(request['absent_options'])
    expected = LaunchRequest(**request)
    expected.validate()
    probe(expected.run_id, expected.core_path, expected.content_path, worker_request=expected)
