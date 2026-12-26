"""Native lifecycle candidate. Calling prepare executes native code; no auto-entry.
Path hashing is diagnostic identity checking, NOT race-safe staging or containment.
"""
from contextlib import contextmanager
import ctypes as C
import hashlib
import os
import platform
import stat
import time
from threading import Lock, current_thread
from . import abi
from .environment import Environment, bounded_text, valid_av, valid_geometry
from .video import Frames
from .audio import PCMQueue
from .input import Joypad
from .models import LaunchRequest
from .save_limits import MAX_SRAM_BYTES, MAX_STATE_BYTES


_SNES_HEADER_READ_BYTES = 64 * 1024
_GX_SRAM_BYTES = 64 * 1024
# The approved PokeMini build exposes virtual power-off as a terminal
# memory subregion. Startup must only touch the standard EEPROM region.
_MINI_FINAL_EEPROM = 0x5000 | abi.RETRO_MEMORY_SAVE_RAM
_ADDRESS_SPACE = 1 << (8 * C.sizeof(C.c_void_p))


def _cartridge_buffer(profile, contents, size):
    """Keep the verified file identity but feed cartridge bytes to alternative SNES loaders."""
    # A copier prefix occupies 512 bytes ahead of complete 32 KiB banks.
    # Older bsnes loaders only detect it in multiples of *512* KiB, so
    # smaller LoROMs can reach READY yet boot to black. Leave the original
    # Snes9x route, full-path ports, and unrelated systems untouched.
    if (profile.core_id not in ('snes9x', 'bsnes-jg', 'jgenesis')
            and profile.content_suffixes == {'.smc', '.sfc'}
            and size > 32768 and size % 32768 == 512):
        size -= 512
        payload = bytearray(max(size, _SNES_HEADER_READ_BYTES))
        payload[:size] = memoryview(contents)[512:512 + size]
        return payload, size
    return contents, size


def check_file(path, expected, cap):
    identity, _ = _read_artifact(path, expected, cap)
    return identity


def _read_artifact(path, expected, cap, *, expected_size=None, minimum_buffer=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= cap
                or (expected_size is not None and before.st_size != expected_size)):
            raise ValueError('Invalid artifact size/type')
        contents = None if minimum_buffer is None else bytearray(max(before.st_size, minimum_buffer))
        h = hashlib.sha256()
        count = 0
        while True:
            block = os.read(fd, min(65536, before.st_size + 1 - count))
            if not block:
                break
            end = count + len(block)
            if end > before.st_size:
                raise ValueError('Artifact grew beyond its observed size')
            h.update(block)
            if contents is not None:
                contents[count:end] = block
            count = end
        after = os.fstat(fd)
        identity = lambda s: (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        if identity(before) != identity(after) or count != before.st_size or h.hexdigest() != expected:
            raise ValueError('Artifact identity/hash mismatch')
        return identity(after), contents
    finally:
        os.close(fd)

class CoreSession:
    def __init__(self, request, *, gameplay_trace=None, startup_deadline_ns=None):
        self._startup_deadline_ns = startup_deadline_ns
        self._check_startup()
        self.profile = None
        if type(request) is not LaunchRequest:
            from .profiled_request import ProfiledCoreRequest
            if type(request) is not ProfiledCoreRequest:
                raise TypeError('Expected an exact v1 or profiled core request')
            self.profile = request.profile
        request.validate()
        self.request = request
        if gameplay_trace is not None:
            from .gameplay_trace import GameplayTrace
            if type(gameplay_trace) is not GameplayTrace:
                raise TypeError('Expected an exact fixture gameplay trace')
            gameplay_trace.bind(request)
        self._gameplay_trace = gameplay_trace
        self.video, self.audio, self.input = Frames(), PCMQueue(), Joypad()
        if self.profile is None:
            self.environment = Environment(request, self.video)
        else:
            from .pcm_resample import PCMRateAdapter
            self._pcm_adapter = PCMRateAdapter(self.profile.sample_rate_hz, self.audio)
            update_dac = None
            if self.profile.core_id == 'parallel_n64':
                update_dac = self._n64_dac
            elif self.profile.core_id in ('hatarib', 'hatari'):
                update_dac = self._st_scan_rate
            elif self.profile.core_id == 'mgba' and self.request.platform_id in (
                    'platform.nintendo.game.boy', 'platform.nintendo.game.boy.color'):
                update_dac = self._confirm_gb_timing
            self.environment = Environment(
                request, self.video, expected_options=request.expected_options,
                update_dac=update_dac,
                update_geometry=self._update_viewport if request.allow_viewport_updates else None,
            )
        self._inside_frame = False
        self._frame_ceiling = None
        self.failure = None
        self.cleanup_errors = []
        self.phase = 'preparing'
        self.initialized = self.loaded = self.closed = False
        self.lib = None
        self.callbacks = []
        self.frames = 0
        self._native_lock = Lock()
        self._native_owner = None
        self.native_steps = []
        self.video_callback = None

    def _check_startup(self):
        cutoff = self._startup_deadline_ns
        if cutoff is not None and (type(cutoff) is not int or time.monotonic_ns() >= cutoff):
            raise TimeoutError('Managed native startup deadline')

    def _lifecycle(self, name, operation, *args, **kwargs):
        if any(step[0] == name for step in self.native_steps):
            raise RuntimeError('Duplicate native lifecycle step')
        if name not in ('unload_game', 'deinit'):
            self._check_startup()
        self.native_steps.append([name, 'attempted'])
        result = operation(*args, **kwargs)
        self.native_steps[-1][1] = 'rejected' if name == 'load_game' and not result else 'returned'
        return result

    @contextmanager
    def _native_operation(self, *, persistence=False):
        if not self._native_lock.acquire(blocking=False):
            raise RuntimeError('Core already has a native operation in progress')
        try:
            if self._native_owner is not None and current_thread() is not self._native_owner:
                raise RuntimeError('Core operations require the preparing thread')
            if persistence:
                self.require_healthy()
                if (self._native_owner is None or not self.loaded or self.closed
                        or self.phase not in ('prepared', 'running')):
                    raise RuntimeError('Persistence requires loaded content between frames')
            yield
        finally:
            self._native_lock.release()

    def fail(self, label):
        if self.failure is None:
            self.failure = str(label)[:1024]

    def record_cleanup_error(self, label):
        # Preserve first failures and an explicit overflow marker, leaving room
        # for worker/device cleanup records in the bounded terminal schema.
        if len(self.cleanup_errors) < 5:
            self.cleanup_errors.append(str(label)[:512])
        elif len(self.cleanup_errors) == 5:
            self.cleanup_errors.append('Additional cleanup failures omitted (record cap)')

    def guard(self, function, fallback):
        def guarded(*args):
            cleaning = self.phase in ('unload', 'deinit')
            if self.failure and not cleaning:
                return fallback
            try:
                return function(*args)
            except BaseException as exc:
                label = type(exc).__name__ + ': ' + str(exc)
                if cleaning:
                    self.record_cleanup_error(self.phase + ' callback: ' + label)
                else:
                    self.fail(label)
                return fallback
        return guarded

    def require_healthy(self):
        if self.failure:
            raise RuntimeError(self.failure)

    def unexpected_sample(self, left, right):
        raise ValueError('Unexpected single-sample callback for pinned driver')

    def _require_gameplay_input_frame(self):
        if not self._inside_frame or current_thread() is not self._native_owner:
            raise RuntimeError('Gameplay input evidence requires the owning native frame')

    def _gameplay_poll(self):
        trace = self._gameplay_trace
        if trace.active:
            self._require_gameplay_input_frame()
        self.input.poll()
        if trace.active:
            trace.observe_poll(self.input.polled_mask())

    def _gameplay_state(self, port, device, index, button):
        value = self.input.state(port, device, index, button)
        trace = self._gameplay_trace
        if trace.active and port == 0 and device == abi.RETRO_DEVICE_JOYPAD and index == 0 and 0 <= button < 16:
            self._require_gameplay_input_frame()
            trace.observe_query(button, value)
        return value

    def _require_profiled_frame(self):
        if not self._inside_frame or self._frame_ceiling is None or current_thread() is not self._native_owner:
            raise RuntimeError('Profiled output requires a verified session frame on the owning thread')

    def _profiled_video(self, pointer, width, height, pitch):
        self._require_profiled_frame()
        max_width, max_height = self._frame_ceiling
        if pointer and not (1 <= width <= max_width and 1 <= height <= max_height):
            raise ValueError('Frame exceeds the verified geometry ceiling')
        self.video.refresh(pointer, width, height, pitch)
        if pointer:
            self.video_callback = (self.video.format, width, height, pitch)

    def _profiled_pcm(self, pointer, frames):
        self._require_profiled_frame()
        if not 0 <= frames <= self.audio.capacity // 4 or (frames and not pointer):
            raise ValueError('Invalid or oversized profiled PCM batch')
        return self._pcm_adapter.enqueue_pcm(C.string_at(pointer, frames * 4)) if frames else 0

    def _st_scan_rate(self, av):
        # A cold ST starts the shifter at 60 Hz before PAL firmware sets
        # 50 Hz. Never change the sample clock or accept a monochrome mode.
        self._require_profiled_frame()
        g = av.geometry
        if (self.profile.core_id not in ('hatarib', 'hatari') or not self.request.allow_viewport_updates
                or av.timing.sample_rate != self.av.timing.sample_rate
                or av.timing.sample_rate != self.profile.sample_rate_hz or av.timing.fps not in (50, 60)
                or (g.max_width, g.max_height) != self._frame_ceiling):
            raise ValueError('Unexpected Atari ST timing or geometry')
        self._update_viewport(g.base_width, g.base_height, g.aspect_ratio)
        self.av.timing.fps = av.timing.fps

    def _confirm_gb_timing(self, av):
        # mGBA announces the GB audio rate again after starting. Only an
        # exact repeat of the admitted AV contract can be acknowledged.
        self._require_profiled_frame()
        for name in ('timing', 'geometry'):
            before, after = getattr(self.av, name), getattr(av, name)
            if any(getattr(before, key) != getattr(after, key) for key, _ in before._fields_):
                raise ValueError('Game Boy AV settings changed after admission')

    def _n64_dac(self, av):
        """Only the pinned software core can report a new cartridge DAC divider."""
        self._require_profiled_frame()
        if self.profile.core_id != 'parallel_n64' or not self.request.allow_viewport_updates:
            raise ValueError('Unexpected timing change')
        # The startup estimate uses 525 or 625 scanlines. A cartridge
        # can program V_SYNC, giving a different *exact* clock divisor.
        # Region switches, overclocking and unrelated rates stay forbidden.
        from .pcm_resample import n64_clock
        if n64_clock(av.timing.fps) != n64_clock(self.av.timing.fps):
            raise ValueError('Unexpected switch of Nintendo 64 TV standard')
        g = av.geometry
        valid_geometry(g.base_width, g.base_height, g.aspect_ratio,
                       max_width=g.max_width, max_height=g.max_height)
        if g.max_width > self._frame_ceiling[0] or g.max_height > self._frame_ceiling[1]:
            raise ValueError('AV update exceeds the original viewport')
        adapter = self._pcm_adapter
        rate = av.timing.sample_rate
        if rate != self.av.timing.sample_rate:
            from .pcm_resample import PCMRateAdapter
            adapter = PCMRateAdapter.for_n64(rate, self.audio, n64_clock(av.timing.fps))
        self._update_viewport(g.base_width, g.base_height, g.aspect_ratio)
        self._pcm_adapter = adapter
        self.av.timing.fps = av.timing.fps
        self.av.timing.sample_rate = rate

    def _update_viewport(self, width, height, aspect):
        self._require_profiled_frame()
        max_width, max_height = self._frame_ceiling
        valid_geometry(width, height, aspect, max_width=max_width, max_height=max_height)
        geometry = self.av.geometry
        geometry.base_width = width
        geometry.base_height = height
        geometry.aspect_ratio = aspect

    def prepare(self):
        with self._native_operation():
            try:
                if self.profile is not None:
                    self.require_healthy()
                return self._prepare()
            except BaseException as error:
                if self.profile is not None:
                    self.fail(f'{type(error).__name__}: {error}')
                raise

    def _prepare(self):
        if self.lib is not None or self.closed:
            raise RuntimeError('Core session is single-use')
        if platform.system() != 'Linux' or platform.machine() != 'x86_64':
            raise RuntimeError('D1 is Linux x86-64 only')
        self._native_owner = current_thread()
        contents = None
        expected_lorom_sram = None
        if self.profile is None:
            self.identities = {
                'core': check_file(self.request.core_path, self.request.core_sha256, 67108864),
                'content': check_file(self.request.content_path, self.request.content_sha256, 16777216),
            }
        else:
            from .core_profiles import NativeContentMode
            selected = self.request.selected_core
            core_identity, _ = _read_artifact(
                self.request.core_path, selected.sha256, 67108864, expected_size=selected.size,
            )
            # The reviewed Snes9x buffer loader inspects both header locations
            # even for short cartridges. Extra backing bytes remain zero.
            minimum_buffer = _SNES_HEADER_READ_BYTES if self.profile.content_mode is NativeContentMode.BUFFER else None
            content_identity, contents = _read_artifact(
                self.request.content_path, self.request.content_sha256, 16777216,
                minimum_buffer=minimum_buffer,
            )
            self.identities = {'core': core_identity, 'content': content_identity}
            if self.profile.core_id in ('higan_sfc', 'nside_sfc_balanced'):
                from .core_profiles import standard_lorom_save_size
                expected_lorom_sram = standard_lorom_save_size(contents, content_identity[2])
        self.lib = self._lifecycle('cdll', C.CDLL, self.request.core_path, mode=os.RTLD_LOCAL | os.RTLD_NOW)
        self._check_startup()
        abi.declare(self.lib)
        if self.lib.retro_api_version() != 1:
            raise ValueError('Unsupported libretro API version')
        for name, kind, fn, default in (
            ('environment', abi.ENV, self.environment.callback, False),
            ('video_refresh', abi.VIDEO, self.video.refresh if self.profile is None else self._profiled_video, None),
            ('audio_sample', abi.AUDIO, self.unexpected_sample, None),
            ('audio_sample_batch', abi.BATCH, self.audio.batch if self.profile is None else self._profiled_pcm, 0),
            ('input_poll', abi.POLL, self.input.poll if self._gameplay_trace is None else self._gameplay_poll, None),
            ('input_state', abi.INPUT, self.input.state if self._gameplay_trace is None else self._gameplay_state, 0),
        ):
            cb = kind(self.guard(fn, default))
            self.callbacks.append(cb)
            self._check_startup()
            getattr(self.lib, 'retro_set_'+name)(cb)
            self.require_healthy()
        info = abi.SystemInfo()
        self._check_startup()
        self.lib.retro_get_system_info(C.byref(info))
        if self.profile is None:
            if not info.need_fullpath or info.block_extract or bounded_text(info.library_name,128) != 'FCEUmm':
                raise ValueError('Unexpected core system information')
            if 'nes' not in bounded_text(info.valid_extensions,256).split('|'):
                raise ValueError('Core does not declare NES support')
        else:
            self.profile.verify_metadata(
                library_name=bounded_text(info.library_name, 128),
                valid_extensions=bounded_text(info.valid_extensions, 256),
                need_fullpath=info.need_fullpath, block_extract=info.block_extract,
                # The core reports its actual rate only after content loads.
                sample_rate=self.profile.sample_rate_hz,
            )
            if bounded_text(info.library_version, 128) != self.request.expected_library_version:
                raise ValueError('Observed Libretro library version differs from the build pin')
        self._lifecycle('init', self.lib.retro_init)
        self.initialized = True
        self.require_healthy()
        self.path_bytes = self.request.content_path.encode('utf-8')
        if contents is None:
            self.game = abi.GameInfo(self.path_bytes, None, 0, None)
        else:
            # Keep the verified payload and its C address alive through unload.
            payload, logical_size = _cartridge_buffer(self.profile, contents, content_identity[2])
            self.content_buffer = (C.c_ubyte * len(payload)).from_buffer(payload)
            self.game = abi.GameInfo(self.path_bytes, C.addressof(self.content_buffer), logical_size, None)
        self.loaded = bool(self._lifecycle('load_game', self.lib.retro_load_game, C.byref(self.game)))
        self.require_healthy()
        # Only a specifically pinned, optionless port may omit registration.
        # Unsolicited definitions are still rejected by Environment.register.
        fixed = (self.profile is not None and self.profile.fixed_options
                 and self.request.expected_options == ())
        if not self.loaded or not (self.environment.registered or fixed):
            raise ValueError('Content loading or option registration failed')
        if expected_lorom_sram is not None:
            self._check_startup()
            size = abi.persistence_function(self.lib, 'retro_get_memory_size')
            if size(abi.RETRO_MEMORY_SAVE_RAM) != expected_lorom_sram:
                raise ValueError('Core save memory differs from the declared SNES cartridge capacity.')
            self.require_healthy()
        port_device = abi.FCEUMM_GAMEPAD if self.profile is None else self.profile.port_zero_device
        self._check_startup()
        self.lib.retro_set_controller_port_device(0, port_device)
        self.require_healthy()
        self.av = abi.AVInfo()  # zero-initialize fields before core writes them
        self._check_startup()
        self.lib.retro_get_system_av_info(C.byref(self.av))
        self._check_startup()
        if self.profile is None:
            valid_av(self.av)
        else:
            self.require_healthy()
            source_rate = self.profile.audio_rate(self.av.timing.fps)
            valid_av(self.av, source_rate=source_rate)
            if source_rate != self.profile.sample_rate_hz:
                from .pcm_resample import PCMRateAdapter
                self._pcm_adapter = PCMRateAdapter(source_rate, self.audio)
            self._frame_ceiling = self.av.geometry.max_width, self.av.geometry.max_height
        self.phase = 'prepared'
        return self.av

    def run_frame(self):
        with self._native_operation():
            self.require_healthy()
            if not self.loaded or self.closed or self.environment.stop_requested:
                raise RuntimeError('Frame outside active session')
            if self.profile is not None and self._frame_ceiling is None:
                raise RuntimeError('Profiled session has no verified startup geometry')
            self.phase = 'running'
            trace = self._gameplay_trace
            try:
                if trace is not None:
                    trace.begin(self.frames + 1, self.video)
                self._inside_frame = True
                try:
                    self.lib.retro_run()
                finally:
                    self._inside_frame = False
                self.require_healthy()
                self.frames += 1
                if trace is not None:
                    trace.complete(self.video)
            except BaseException as error:
                if trace is not None:
                    trace.abort()
                if self.profile is not None or trace is not None:
                    self.fail(f'{type(error).__name__}: {error}')
                raise

    def _persistence_call(self, function, *args):
        try:
            result = function(*args)
        except BaseException as error:
            self.fail(f'{type(error).__name__}: {error}')
            raise
        self.require_healthy()
        return result

    def _persistence_size(self, symbol, label, limit, *args):
        function = abi.persistence_function(self.lib, symbol)
        size = self._persistence_call(function, *args)
        if type(size) is not int or not 0 <= size <= limit:
            raise RuntimeError(f'{label} size exceeds its supported range')
        if size == 0:
            raise NotImplementedError(f'{label} is unavailable for this content')
        return size

    def _sram_region(self, expected_size=None, *, terminal=False):
        memory_id = abi.RETRO_MEMORY_SAVE_RAM
        if self.profile is not None and self.profile.core_id == 'pokemini':
            if terminal:
                memory_id = _MINI_FINAL_EEPROM
            if expected_size is not None and expected_size != 8192:
                raise ValueError('Expected a complete Pokémon Mini EEPROM.')
            expected_size = 8192
        if self.profile is not None and self.profile.core_id == 'noods' and expected_size is not None:
            # The port detects the chip on the first SPI write. During cold
            # restore encode the retained capacity above the save-memory ID,
            # then require an exact match from the port before copying bytes.
            if self.phase != 'prepared' or self.frames != 0 or terminal:
                raise RuntimeError('NooDS can restore saved cartridges only before the first frame')
            if expected_size not in (512, 8192, 32768, 65536, 131072, 262144, 524288, 1048576, 8388608):
                raise ValueError('Unknown DS cartridge memory size')
            memory_id |= expected_size << 8
        size = self._persistence_size('retro_get_memory_size', 'Save RAM', MAX_SRAM_BYTES, memory_id)
        if expected_size is not None and expected_size != size:
            raise ValueError('Save RAM payload does not match the core region size')
        function = abi.persistence_function(self.lib, 'retro_get_memory_data')
        pointer = self._persistence_call(function, memory_id)
        if type(pointer) is not int or not 0 < pointer <= _ADDRESS_SPACE - size:
            raise RuntimeError('Core returned an invalid save RAM region')
        return pointer, size

    @staticmethod
    def _require_payload(data, label, limit):
        if type(data) is not bytes:
            raise TypeError(f'{label} payload must be immutable bytes')
        if not 0 < len(data) <= limit:
            raise ValueError(f'{label} payload size exceeds its supported range')

    def snapshot_sram(self) -> bytes:
        """Collect the final save on the worker thread. PokeMini powers off here."""
        with self._native_operation(persistence=True):
            pointer, size = self._sram_region(terminal=True)
            return self._persistence_call(C.string_at, pointer, size)

    def restore_sram(self, data: bytes) -> None:
        """Restore save RAM for the matching core and content, as verified by the caller."""
        with self._native_operation(persistence=True):
            if self.profile is not None and self.profile.core_id in ('genesis_plus_gx', 'genesis_plus_gx_wide'):
                self._restore_gx_sram(data)
                return
            if (self.profile is not None and self.profile.core_id == 'mgba'
                    and self.request.platform_id == 'platform.nintendo.game.boy.advance'):
                self._restore_gba_sram(data)
                return
            self._require_payload(data, 'Save RAM', MAX_SRAM_BYTES)
            pointer, size = self._sram_region(len(data))
            self._persistence_call(C.memmove, pointer, data, size)

    def _restore_gba_sram(self, data):
        # mGBA initially exposes an erased 128 KiB buffer for undetected
        # cartridges. Once the game identifies its chip, only the detected
        # EEPROM, SRAM or flash size is exported. Never extend a smaller chip.
        if self.phase != 'prepared' or self.frames != 0:
            raise RuntimeError('mGBA save restoration requires the pre-frame memory region')
        maximum = 128 * 1024
        self._require_payload(data, 'Save RAM', maximum)
        if len(data) not in (512, 8192, 32768, 65536, maximum):
            raise ValueError('Unknown mGBA cartridge save size')
        pointer, capacity = self._sram_region()
        if capacity != len(data):
            if capacity != maximum:
                raise ValueError('Save RAM differs from the detected mGBA cartridge chip')
            tail_size = capacity - len(data)
            if self._persistence_call(C.string_at, pointer + len(data), tail_size) != b'\xff' * tail_size:
                raise ValueError('mGBA save requires an erased backing suffix')
        self._persistence_call(C.memmove, pointer, data, len(data))

    def _restore_gx_sram(self, data):
        # The pinned GX ABI reports capacity before the first frame and a
        # trimmed prefix afterward. Only the former establishes the extent.
        if self.phase != 'prepared' or self.frames != 0:
            raise RuntimeError('Genesis Plus GX save RAM restore requires the pre-frame capacity')
        self._require_payload(data, 'Save RAM', _GX_SRAM_BYTES)
        pointer, capacity = self._sram_region(_GX_SRAM_BYTES)
        tail_size = capacity - len(data)
        if tail_size:
            tail = self._persistence_call(C.string_at, pointer + len(data), tail_size)
            if tail != b'\xff' * tail_size:
                raise ValueError('Genesis Plus GX short SRAM requires an erased backing suffix')
        self._persistence_call(C.memmove, pointer, data, len(data))

    def serialize_state(self) -> bytes:
        """Capture a bounded save state from the loaded core between frames."""
        with self._native_operation(persistence=True):
            size = self._persistence_size('retro_serialize_size', 'Save state', MAX_STATE_BYTES)
            function = abi.persistence_function(self.lib, 'retro_serialize')
            buffer = C.create_string_buffer(size)
            if self._persistence_call(function, buffer, size) is not True:
                raise RuntimeError('Core did not serialize the state')
            return buffer.raw

    def unserialize_state(self, data: bytes) -> None:
        """Load a bounded state whose core and content identities the caller has verified."""
        with self._native_operation(persistence=True):
            self._require_payload(data, 'Save state', MAX_STATE_BYTES)
            self._persistence_size('retro_serialize_size', 'Save state', MAX_STATE_BYTES)
            function = abi.persistence_function(self.lib, 'retro_unserialize')
            # The core validates the state format and any compatible historical length.
            buffer = C.create_string_buffer(data, len(data))
            if self._persistence_call(function, buffer, len(data)) is not True:
                self.fail('Core rejected the save state and may have partially restored it')
                self.require_healthy()

    def close(self):
        with self._native_operation():
            return self._close()

    def _close(self):
        if self.closed:
            return tuple(self.cleanup_errors)
        self.closed = True
        if self.loaded:
            self.phase = 'unload'
            try:
                self._lifecycle('unload_game', self.lib.retro_unload_game)
            except BaseException as exc:
                self.record_cleanup_error('unload: ' + str(exc))
            finally:
                self.loaded = False
        if self.initialized:
            self.phase = 'deinit'
            try:
                self._lifecycle('deinit', self.lib.retro_deinit)
            except BaseException as exc:
                self.record_cleanup_error('deinit: ' + str(exc))
            finally:
                self.initialized = False
        self.phase = 'closed'
        # Deliberately retain CDLL/callback/string references until process exit.
        return tuple(self.cleanup_errors)
