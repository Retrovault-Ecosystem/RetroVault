"""Linux x86-64 ABI declarations from the D1 pinned header; not ABI-qualified.
C enums/unsigned use c_int/c_uint, bool uses c_bool, size_t uses c_size_t.
No library is loaded by importing this module.
"""
import ctypes as C

# Pinned libretro.h: RETRO_DEVICE_SUBCLASS(base, id) = ((id + 1) << 8) | base.
RETRO_DEVICE_TYPE_SHIFT = 8
RETRO_DEVICE_JOYPAD = 1
FCEUMM_GAMEPAD = ((1 + 1) << RETRO_DEVICE_TYPE_SHIFT) | RETRO_DEVICE_JOYPAD
RETRO_MEMORY_SAVE_RAM = 0

class Variable(C.Structure):
    _fields_ = [('key', C.c_void_p), ('value', C.c_void_p)]
class SystemInfo(C.Structure):
    _fields_ = [('library_name', C.c_void_p), ('library_version', C.c_void_p),
                ('valid_extensions', C.c_void_p), ('need_fullpath', C.c_bool), ('block_extract', C.c_bool)]
class GameInfo(C.Structure):
    _fields_ = [('path', C.c_char_p), ('data', C.c_void_p), ('size', C.c_size_t), ('meta', C.c_char_p)]
class Geometry(C.Structure):
    _fields_ = [('base_width', C.c_uint), ('base_height', C.c_uint),
               ('max_width', C.c_uint), ('max_height', C.c_uint), ('aspect_ratio', C.c_float)]
class Timing(C.Structure):
    _fields_ = [('fps', C.c_double), ('sample_rate', C.c_double)]
class AVInfo(C.Structure):
    _fields_ = [('geometry', Geometry), ('timing', Timing)]
ENV = C.CFUNCTYPE(C.c_bool, C.c_uint, C.c_void_p)
VIDEO = C.CFUNCTYPE(None, C.c_void_p, C.c_uint, C.c_uint, C.c_size_t)
AUDIO = C.CFUNCTYPE(None, C.c_int16, C.c_int16)
BATCH = C.CFUNCTYPE(C.c_size_t, C.c_void_p, C.c_size_t)
POLL = C.CFUNCTYPE(None)
INPUT = C.CFUNCTYPE(C.c_int16, C.c_uint, C.c_uint, C.c_uint, C.c_uint)


def declare(lib):
    definitions = {
        'retro_api_version': ([], C.c_uint),
        'retro_get_system_info': ([C.POINTER(SystemInfo)], None),
        'retro_get_system_av_info': ([C.POINTER(AVInfo)], None),
        'retro_init': ([], None), 'retro_deinit': ([], None),
        'retro_load_game': ([C.POINTER(GameInfo)], C.c_bool),
        'retro_unload_game': ([], None), 'retro_run': ([], None),
        'retro_set_controller_port_device': ([C.c_uint, C.c_uint], None),
    }
    for name, callback in (('environment', ENV), ('video_refresh', VIDEO),
                           ('audio_sample', AUDIO), ('audio_sample_batch', BATCH),
                           ('input_poll', POLL), ('input_state', INPUT)):
        definitions['retro_set_' + name] = ([callback], None)
    for name, (args, result) in definitions.items():
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result


_PERSISTENCE_ABI = {
    'retro_get_memory_data': ([C.c_uint], C.c_void_p),
    'retro_get_memory_size': ([C.c_uint], C.c_size_t),
    'retro_serialize_size': ([], C.c_size_t),
    'retro_serialize': ([C.c_void_p, C.c_size_t], C.c_bool),
    'retro_unserialize': ([C.c_void_p, C.c_size_t], C.c_bool),
}


def persistence_function(lib, name):
    """Bind one persistence entry point on demand."""
    try:
        function = getattr(lib, name)
    except AttributeError as error:
        raise NotImplementedError(f'Core has no {name} entry point') from error
    function.argtypes, function.restype = _PERSISTENCE_ABI[name]
    return function
