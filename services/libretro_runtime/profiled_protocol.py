"""Compact v2 profile binding over the worker's existing packet size budget."""

import json
import struct

from .launch_boundary import digest, hex_digest
from .pcm_resample import supported_rate
from .profiled_request import ProfiledWorkerPlan
from .protocol import Transcript, _validate_envelope, _validate_ready_av, pairs, validate as validate_v1


PACKET_BYTES = 4096
_READY_FIELDS = {'plan_sha256', 'options_sha256', 'source_sample_rate', 'sample_rate', 'fps', 'width', 'height'}


def _options_digest(options):
    return digest({'domain': 'retrovault-profiled-effective-options-v2', 'options': options})


def validate(message):
    _validate_envelope(message, 2)
    kind, payload = message['type'], message['payload']
    if type(kind) is not str or type(payload) is not dict:
        raise ValueError('Invalid profiled message type or payload')
    if kind == 'CONFIGURE':
        if payload.keys() != {'plan_sha256'} or not hex_digest(payload['plan_sha256']):
            raise ValueError('Profiled CONFIGURE requires only the frozen plan digest')
    elif kind == 'READY':
        if (payload.keys() != _READY_FIELDS or not hex_digest(payload['plan_sha256'])
                or not hex_digest(payload['options_sha256']) or not supported_rate(payload['source_sample_rate'])):
            raise ValueError('Invalid profiled READY bindings')
        _validate_ready_av(payload)
    else:
        validate_v1({**message, 'version': 1})
    return message


def encode(message):
    validate(message)
    body = json.dumps(message, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()
    if len(body) + 4 > PACKET_BYTES:
        raise ValueError('Profiled packet exceeds its byte budget')
    return struct.pack('!I', len(body)) + body


def decode(packet):
    if (type(packet) is not bytes or not 4 < len(packet) <= PACKET_BYTES
            or struct.unpack_from('!I', packet)[0] != len(packet) - 4):
        raise ValueError('Expected exactly one bounded profiled frame per packet')
    return validate(json.loads(packet[4:].decode('utf-8'), object_pairs_hook=pairs))


def _wire_diagnostic(value):
    limit = 400
    if len(json.dumps(value)) <= limit:
        return value
    remaining = limit - 5  # Quotes and ellipsis.
    for index, char in enumerate(value):
        remaining -= len(json.dumps(char)) - 2
        if remaining < 0:
            return value[:index] + '...'
    return value


def fit_diagnostics(kind, payload):
    """Keep every error entry in one packet, shortening oversized messages."""
    if kind == 'FAILURE':
        return {'error': _wire_diagnostic(payload['error'])}
    if kind == 'TERMINAL':
        return {**payload, 'cleanup': [_wire_diagnostic(error) for error in payload['cleanup']]}
    return payload


class ProfiledTranscript(Transcript):
    """Use the shared lifecycle with a distinct version and pinned plan."""

    def __init__(self, plan, expected_plan_sha256):
        if type(plan) is not ProfiledWorkerPlan:
            raise TypeError('Expected an exact profiled worker plan')
        if not hex_digest(expected_plan_sha256) or plan.sha256 != expected_plan_sha256:
            raise ValueError('Profiled worker plan differs from the private pin')
        super().__init__(plan.request.run_id)
        self.plan = plan
        self.plan_sha256 = expected_plan_sha256
        self._expected_options = dict(plan.request.expected_options)
        self._options_sha256 = _options_digest(self._expected_options)
        self._profile = plan.request.profile

    def observe(self, direction, message):
        validate(message)
        kind, payload = message['type'], message['payload']
        if kind == 'CONFIGURE' and payload['plan_sha256'] != self.plan_sha256:
            raise ValueError('Profiled CONFIGURE differs from the frozen worker plan')
        if kind == 'READY' and (payload['plan_sha256'] != self.plan_sha256
                                or payload['options_sha256'] != self._options_sha256
                                or payload['source_sample_rate'] != self._profile.audio_rate(payload['fps'])):
            raise ValueError('Profiled READY differs from the frozen plan and observations')
        self._observe_validated(direction, message)

    def ready_payload(self, *, options, source_rate, fps, width, height):
        if (type(options) is not dict or options != self._expected_options
                or source_rate != self._profile.audio_rate(fps)):
            raise ValueError('Profiled startup observations differ from the reviewed request')
        return {'plan_sha256': self.plan_sha256, 'options_sha256': _options_digest(options),
                'source_sample_rate': self._profile.audio_rate(fps), 'sample_rate': 48000,
                'fps': fps, 'width': width, 'height': height}
