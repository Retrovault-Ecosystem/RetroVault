"""Framed JSON contracts. No pipes opened and no external authority implemented."""
import json
import struct
from .models import LaunchRequest

FIELDS = {
    'CONFIGURE': {'request'}, 'START': set(), 'STOP': set(),
    'READY': {'options', 'fps', 'sample_rate', 'width', 'height'},
    'STARTED': {'frames'}, 'STATUS': {'frames', 'audio_frames', 'video_frames'},
    'FAILURE': {'error'}, 'TERMINAL': {'primary', 'cleanup', 'frames'},
}
PARENT = {'CONFIGURE', 'START', 'STOP'}


def bounded(value, depth=0, budget=None):
    if budget is None:
        budget = [0, 0]
    budget[0] += 1
    if depth > 8 or budget[0] > 4096:
        raise ValueError('Message structure limit')
    if type(value) is str:
        if len(value) > 8192:
            raise ValueError('Message string limit')
        budget[1] += len(value.encode('utf-8'))
        if budget[1] > 49152:
            raise ValueError('Message text limit')
    elif value is None or type(value) is bool:
        pass
    elif type(value) is int:
        if not -(1<<63) <= value < (1<<63):
            raise ValueError('Integer limit')
    elif type(value) is float:
        if not (-1e9 < value < 1e9):
            raise ValueError('Invalid numeric value')
    elif type(value) in (list, dict):
        if len(value) > 512:
            raise ValueError('Collection limit')
        if type(value) is dict:
            for key, item in value.items():
                if type(key) is not str:
                    raise ValueError('Non-text key')
                bounded(key, depth+1, budget)
                bounded(item, depth+1, budget)
        else:
            for item in value:
                bounded(item, depth+1, budget)
    else:
        raise ValueError('Unsupported message value')


def pairs(items):
    result = {}
    for key,value in items:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def _validate_envelope(message, version):
    bounded(message)
    if type(message) is not dict or set(message) != {'version','run_id','sequence','type','payload'}:
        raise ValueError('Invalid envelope')
    if type(message['version']) is not int or message['version'] != version:
        raise ValueError('Invalid version')
    run = message['run_id']
    if type(run) is not str or not 1 <= len(run) <= 64 or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in run):
        raise ValueError('Invalid run ID')
    if type(message['sequence']) is not int or not 1 <= message['sequence'] <= 100000:
        raise ValueError('Invalid sequence')


def _validate_ready_av(payload):
    if type(payload['fps']) not in (int,float) or not 20 <= payload['fps'] <= 120:
        raise ValueError('Invalid frame rate')
    if type(payload['sample_rate']) is not int or payload['sample_rate'] != 48000:
        raise ValueError('Invalid sample rate')
    for key in ('width','height'):
        if type(payload[key]) is not int or not 1 <= payload[key] <= 1024:
            raise ValueError('Invalid geometry')


def validate(message):
    _validate_envelope(message, 1)
    run = message['run_id']
    kind, payload = message['type'], message['payload']
    if type(kind) is not str or kind not in FIELDS or type(payload) is not dict or set(payload) != FIELDS[kind]:
        raise ValueError('Invalid message type/payload fields')
    if kind == 'CONFIGURE':
        request = payload['request']
        if type(request) is not dict or set(request) != set(LaunchRequest.__dataclass_fields__):
            raise ValueError('Invalid launch request fields')
        if type(request['absent_options']) is not list or any(type(x) is not str for x in request['absent_options']):
            raise ValueError('Invalid absent options')
        values = dict(request, absent_options=tuple(request['absent_options']))
        LaunchRequest(**values).validate()
        if request['run_id'] != run:
            raise ValueError('Request/run mismatch')
    elif kind == 'READY':
        if type(payload['options']) is not dict or any(type(k) is not str or type(v) is not str for k,v in payload['options'].items()):
            raise ValueError('Invalid effective options')
        _validate_ready_av(payload)
    elif kind in ('STATUS','STARTED'):
        if any(type(v) is not int or not 0 <= v <= 2147483647 for v in payload.values()):
            raise ValueError('Invalid counters')
    elif kind == 'FAILURE':
        if type(payload['error']) is not str or not 1 <= len(payload['error']) <= 1024:
            raise ValueError('Invalid failure')
    elif kind == 'TERMINAL':
        if payload['primary'] not in ('COMPLETED','STOPPED','FAILED','INCOMPLETE') or type(payload['cleanup']) is not list:
            raise ValueError('Invalid terminal outcomes')
        if len(payload['cleanup']) > 8 or any(type(e) is not str or len(e)>512 for e in payload['cleanup']):
            raise ValueError('Invalid cleanup errors')
        if type(payload['frames']) is not int or not 0 <= payload['frames'] <= 2147483647:
            raise ValueError('Invalid final frame count')
    return message


def encode(message):
    validate(message)
    body = json.dumps(message, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()
    if len(body) > 65536:
        raise ValueError('Message byte limit')
    return struct.pack('!I', len(body)) + body

class Decoder:
    """Caller supplies at most 4096 bytes per feed; pending frame memory is bounded."""
    def __init__(self):
        self.buffer = bytearray()
        self.total = 0

    def feed(self, chunk):
        if type(chunk) is not bytes or len(chunk)>4096:
            raise ValueError('Invalid collector chunk')
        self.total += len(chunk)
        if self.total > 4194304:
            raise ValueError('Total evidence capture exceeded')
        self.buffer.extend(chunk)
        result=[]
        while len(self.buffer)>=4:
            size=struct.unpack('!I',self.buffer[:4])[0]
            if not 1 <= size <= 65536:
                raise ValueError('Invalid frame size')
            if len(self.buffer)<size+4:
                break
            body=bytes(self.buffer[4:size+4]);del self.buffer[:size+4]
            message=json.loads(body.decode('utf-8'),object_pairs_hook=pairs,
                               parse_constant=lambda x: (_ for _ in ()).throw(ValueError('Non-finite JSON')))
            result.append(validate(message))
        return result

    def eof(self):
        if self.buffer:
            raise ValueError('Truncated protocol frame')

class Transcript:
    """Pure ordering model; no authentication, receipt publication or OS control."""
    def __init__(self, run_id):
        self.run_id=run_id;self.state='NEW';self.seq={'parent':0,'worker':0}
        self.failed = False
        self.cancelled = False
        self.start_issued = False
        self.ready_seen = False
        self.started_seen = False

    def observe(self, direction, message):
        validate(message)
        self._observe_validated(direction, message)

    def _observe_validated(self, direction, message):
        kind=message['type']
        if direction not in self.seq or (kind in PARENT)!=(direction=='parent'):
            raise ValueError('Wrong message direction')
        if message['run_id'] != self.run_id or message['sequence'] != self.seq[direction]+1:
            raise ValueError('Run/sequence mismatch')
        transitions={
            'CONFIGURE': {'NEW':'CONFIGURED'}, 'READY': {'CONFIGURED':'READY'},
            'START': {'READY':'STARTING'}, 'STARTED': {'STARTING':'RUNNING'},
            'STATUS': {'RUNNING':'RUNNING'},
            'STOP': {s:'STOPPING' for s in ('CONFIGURED','READY','STARTING','RUNNING','STOPPING','FAILED')},
            'FAILURE': {s:'FAILED' for s in ('CONFIGURED','READY','STARTING','RUNNING','STOPPING','FAILED')},
            'TERMINAL': {s:'TERMINAL' for s in ('CONFIGURED','READY','STARTING','RUNNING','STOPPING','FAILED')},
        }
        # A STOP in one pipe can cross already-emitted observations in the
        # other. Retain these with their original sequence, never undo STOP.
        crossing = self.cancelled and self.state in ('STOPPING', 'FAILED') and kind in ('READY', 'STARTED', 'STATUS')
        if crossing:
            if kind == 'READY' and self.ready_seen:
                raise ValueError('Duplicate READY after cancellation')
            if kind == 'STARTED' and (not self.start_issued or self.started_seen):
                raise ValueError('Uncaused or duplicate STARTED after cancellation')
            if kind == 'STATUS' and not self.started_seen:
                raise ValueError('STATUS before observed STARTED')
        elif self.state not in transitions[kind]:
            raise ValueError('Illegal protocol transition')
        if kind=='TERMINAL' and self.failed and message['payload']['primary'] not in ('FAILED','INCOMPLETE'):
            raise ValueError('Failure cannot become a successful terminal outcome')
        if kind=='TERMINAL' and message['payload']['primary']=='COMPLETED' and (self.cancelled or self.state!='RUNNING'):
            raise ValueError('Completion outside uncancelled running state')
        if kind == 'FAILURE':
            self.failed = True
        if kind == 'STOP':
            self.cancelled = True
        if kind == 'START':
            self.start_issued = True
        if kind == 'READY':
            self.ready_seen = True
        if kind == 'STARTED':
            self.started_seen = True
        if not crossing:
            self.state=transitions[kind][self.state]
        self.seq[direction]=message['sequence']
