"""D1 environment allowlist. Interface availability is not option existence."""
import ctypes as C
import math
from .abi import AVInfo, Geometry, Variable
from .models import OVERRIDES


def bounded_text(pointer, limit):
    if not pointer:
        raise ValueError('Null string')
    data = bytearray()
    for offset in range(limit + 1):
        byte = C.string_at(pointer + offset, 1)
        if byte == b'\0':
            return data.decode('utf-8', 'strict')
        if offset == limit:
            break
        data.extend(byte)
    raise ValueError('Unterminated or oversized string')


def valid_geometry(width, height, aspect, *, max_width, max_height):
    if not (1 <= width <= max_width <= 1024 and 1 <= height <= max_height <= 1024):
        raise ValueError('Invalid geometry')
    if not math.isfinite(aspect) or aspect < 0:
        raise ValueError('Invalid aspect')


def valid_av(av, *, source_rate=48000):
    g, t = av.geometry, av.timing
    valid_geometry(g.base_width, g.base_height, g.aspect_ratio, max_width=g.max_width, max_height=g.max_height)
    if not math.isfinite(t.fps) or not 20 <= t.fps <= 120 or t.sample_rate != source_rate:
        raise ValueError('Unsupported timing or sample rate')

class Environment:
    def __init__(self, request, video, *, update_geometry=None, expected_options=None, update_dac=None):
        self.request, self.video = request, video
        self.update_geometry = update_geometry
        self.update_dac = update_dac
        self.exact_options = expected_options is not None
        self.overrides = dict(OVERRIDES if expected_options is None else expected_options)
        self.values = {key: C.create_string_buffer(value.encode()) for key, value in self.overrides.items()}
        self.definitions = None
        self.registered = False
        self.stop_requested = False
        self.rejected = {}  # capped keys; not an unbounded event log
        self.directories = {9: C.create_string_buffer(request.system_directory.encode()),
                            31: C.create_string_buffer(request.save_directory.encode())}

    def register(self, pointer):
        if not pointer:  # SET_VARIABLES supported-call probe, no state mutation
            return True
        rows = C.cast(pointer, C.POINTER(Variable))
        definitions = {}
        total = 0
        for i in range(257):
            row = rows[i]
            if not row.key:
                if row.value:
                    raise ValueError('Invalid option terminator')
                break
            if i == 256:
                raise ValueError('Too many options')
            key = bounded_text(row.key, 128)
            text = bounded_text(row.value, 8192)
            total += len(key.encode()) + len(text.encode())
            if total > 262144 or not key or key in definitions or '; ' not in text:
                raise ValueError('Invalid option definitions')
            _, choices = text.split('; ', 1)
            choices = tuple(choices.split('|'))
            if any(not value for value in choices) or len(set(choices)) != len(choices):
                raise ValueError('Invalid option choices')
            definitions[key] = choices
        if self.exact_options and definitions.keys() != self.overrides.keys():
            raise ValueError('Core option keys differ from the reviewed option map')
        for key, value in self.overrides.items():
            if not self.exact_options and key in self.request.absent_options:
                if key in definitions:
                    raise ValueError('Build absence declaration contradicts options')
            elif key not in definitions or value not in definitions[key]:
                raise ValueError('Required override unavailable: ' + key)
        if self.definitions is not None and definitions != self.definitions:
            raise ValueError('Incompatible option re-registration')
        if self.registered:
            return True  # retain all previously returned pointers
        values = dict(self.values)
        for key, choices in definitions.items():
            if key not in values:
                values[key] = C.create_string_buffer(choices[0].encode())
        self.definitions, self.values, self.registered = definitions, values, True
        return True

    def callback(self, command, pointer):
        if command == 15:  # GET_VARIABLE: true even for absent key / NULL probe
            if pointer:
                row = C.cast(pointer, C.POINTER(Variable)).contents
                key = bounded_text(row.key, 128)
                value = self.values.get(key)
                row.value = C.addressof(value) if value is not None else None
            return True
        if command == 16:
            return self.register(pointer)
        if command in (3, 17, 52):
            if not pointer:
                raise ValueError('Null output parameter')
            if command == 52:
                C.cast(pointer, C.POINTER(C.c_uint))[0] = 0
            else:
                C.cast(pointer, C.POINTER(C.c_bool))[0] = command == 3
            return True
        if command in self.directories:
            if not pointer:
                raise ValueError('Null directory output')
            C.cast(pointer, C.POINTER(C.c_void_p))[0] = C.addressof(self.directories[command])
            return True
        if command == 10:
            if not pointer:
                raise ValueError('Null pixel format')
            value = C.cast(pointer, C.POINTER(C.c_int))[0]
            if not self.video.set_format(value):
                raise ValueError('Unsupported pixel format')
            return True
        if command == 7:
            self.stop_requested = True
            return True
        if command == 37 and self.update_geometry is not None:
            if not pointer:
                raise ValueError('Null geometry input')
            # SET_GEOMETRY changes the viewport only. Allocation ceilings
            # still come from the session's initial AV contract.
            geometry = C.cast(pointer, C.POINTER(Geometry)).contents
            width, height, aspect = geometry.base_width, geometry.base_height, geometry.aspect_ratio
            valid_geometry(width, height, aspect, max_width=1024, max_height=1024)
            self.update_geometry(width, height, aspect)
            return True
        if command == 32 and self.update_dac is not None:
            if not pointer:
                raise ValueError('Null AV update')
            self.update_dac(C.cast(pointer, C.POINTER(AVInfo)).contents)
            return True
        if command in (32, 37):
            raise ValueError('Dynamic AV reconfiguration is outside the fixed D1 session')
        if command in self.rejected:
            self.rejected[command] = min(self.rejected[command] + 1, 2147483647)
        elif len(self.rejected) < 128:
            self.rejected[command] = 1
        else:
            raise ValueError('Too many distinct unsupported environment commands')
        return False

    def effective_options(self):
        return {key: value.value.decode('utf-8') for key,value in self.values.items()}
