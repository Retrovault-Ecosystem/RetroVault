"""Native Linux Snes9x GTK adapter, independent of RetroArch launch artifacts."""
import configparser
from contextlib import ExitStack
import fcntl
import hashlib
import io
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time

from config.paths import RVDB_BUNDLE, config_home, data_home, runtime_directory
from services import file_guard as guard
from services.rvdb import RVDBService, RVDBError
from services.retroarch.process_group import group_exists
from services.saves.policy import reserve_saves
from .models import SNES, executable_path


class Snes9xLauncher:
    # Snes9x GTK 1.63 emits this via GLib only after LoadROM succeeds.
    ROM_LOADED = 'Using rewind buffer of '

    def __init__(self, *, rvdb_service=None, startup_timeout=8.0):
        self.rvdb_service = rvdb_service
        self.startup_timeout = startup_timeout
        self._process = None
        self._group = None
        self.last_result = {}
        self._input_profile = None
        self._save_access = ExitStack()

    @property
    def active_process(self):
        return self._process

    def process_running(self):
        return bool(self._process is not None and
                    (self._process.poll() is None or group_exists(self._group)))

    def clear_exited_process(self):
        if not self.process_running():
            self._process = None
            self._group = None
            self._save_access.close()
            self._cleanup_input_profile()

    def _cleanup_input_profile(self):
        if self._input_profile is None:
            return
        path, root, folder, written = self._input_profile
        self._input_profile = None
        try:
            with guard.directory(path.parent) as cache, cache.child(path.name) as profile:
                pins = guard.scan(profile.fd, limit=3)
                if (guard.inode(pins['.']) != root or 'snes9x' not in pins
                        or guard.inode(pins['snes9x']) != folder
                        or pins.keys() - {'.', 'snes9x', 'snes9x/snes9x.conf'}):
                    raise guard.Changed('Controller profile changed')
                guard.require('snes9x.conf', written, pins.get('snes9x/snes9x.conf'))
                guard.remove_tree(cache, path.name, pins)
        except (OSError, ValueError) as error:
            self.last_result['cleanup_warning'] = f'Inspect retained controller profile {path}: {error}'

    def validate(self, request):
        if sys.platform != 'linux':
            raise ValueError('The Snes9x GTK adapter currently supports native Linux only.')
        if request.platform_id != SNES:
            raise ValueError('Snes9x standalone is registered for canonical SNES games only.')
        try:
            service = self.rvdb_service or RVDBService.from_bundle(RVDB_BUNDLE)
            view = service.platform_view(request.platform_id)
        except RVDBError as exc:
            raise ValueError(f'RVDB compatibility is unavailable: {exc}') from exc
        if view is None or not any(e.id == 'emulator.snes9x' for e in view.emulators):
            raise ValueError('RVDB does not identify Snes9x as compatible with this platform.')
        rom = Path(request.rom).expanduser().resolve()
        if rom.suffix.lower() not in ('.sfc', '.smc'):
            raise ValueError('Snes9x standalone requires a loose .sfc or .smc file; archives are unsupported.')
        if not rom.is_file() or not os.access(rom, os.R_OK) or rom.stat().st_size == 0:
            raise ValueError('The selected SNES ROM is missing, empty or unreadable.')
        return executable_path(request.executable), rom

    def prepare(self, request, rom):
        with ExitStack() as held:
            return self._prepare(request, rom, held)[:4]

    def _prepare(self, request, rom, held):
        from services.input.mappings import snes9x_sections
        if self.process_running():
            raise ValueError('Cannot replace controls while a Snes9x session is running.')
        self._cleanup_input_profile()
        input_config = ({'controllers': request.controller_preferences}
                        if request.controller_preferences is not None else {})
        input_sections = snes9x_sections(input_config)
        # Physical editions with identical basenames must not share native saves.
        identity = request.local_file_id or str(rom)
        key = hashlib.sha256(identity.encode('utf-8')).hexdigest()
        profile = config_home() / 'retrovault/emulators/snes9x' / key
        saves = data_home() / 'retrovault/emulators/snes9x' / key
        cache = runtime_directory('snes9x') / key
        save_dir = held.enter_context(guard.directory(saves, create=True))
        cache_dir = held.enter_context(guard.directory(cache, create=True))
        config_path = profile / 'snes9x/snes9x.conf'
        config = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=('#',), strict=False)
        config.optionxform = str
        try:
            native = held.enter_context(guard.directory(config_path.parent, create=not input_sections,
                                                        lock=fcntl.LOCK_SH if input_sections else fcntl.LOCK_EX))
        except FileNotFoundError:
            if not input_sections:
                raise
            native = None
        before = native.info(config_path.name) if native else None
        if before is not None:
            try:
                config.read_string(native.read(config_path.name, expected=before).decode('utf-8'))
            except configparser.Error as exc:
                raise ValueError(f'Invalid native Snes9x configuration: {config_path}') from exc
        if not config.has_section('Joypad 0'):
            config['Joypad 0'] = {button: 'Keyboard ' + key for button, key in {
                'Up': 'Up', 'Down': 'Down', 'Left': 'Left', 'Right': 'Right',
                'Start': 'Return', 'Select': 'Tab', 'A': 'x', 'B': 'z',
                'X': 's', 'Y': 'a', 'L': 'q', 'R': 'w'}.items()}
        if not config.has_section('Shortcuts'):
            config['Shortcuts'] = {'QuickSave000': 'Keyboard Shift+F1',
                                   'QuickLoad000': 'Keyboard F1',
                                   'GTK_fullscreen': 'Keyboard Alt+Return'}
        managed = {
            'Files': {key: str(saves / folder) for key, folder in (
                ('SRAMDirectory', 'sram'), ('SaveStateDirectory', 'states'),
                ('CheatDirectory', 'cheats'), ('PatchDirectory', 'patches'), ('ExportDirectory', 'exports'))},
            'Display': {'FullscreenOnOpen': 'true', 'ChangeDisplayResolution': 'false',
                        'MaintainAspectRatio': 'true', 'AspectRatio': '2'},
            'OpenGL': {'EnableCustomShaders': 'false', 'ShaderFile': ''},
            'Behavior': {'RewindBufferSize': '16'},
        }
        checks = [cache_dir.check, save_dir.check]
        for folder in managed['Files'].values():
            if any(char in folder for char in '\n\r#'):
                raise ValueError('Snes9x native directory paths cannot contain newlines or #.')
            directory = held.enter_context(save_dir.child(Path(folder).name, create=True))
            checks.append(reserve_saves(directory) if Path(folder).name in ('sram', 'states')
                          else directory.check)

        def check_paths():
            for check in checks:
                check()
            if native is not None:
                native.check()
                if input_sections:
                    native.verify('snes9x.conf', before)
        for section, entries in managed.items():
            if not config.has_section(section):
                config.add_section(section)
            for key, value in entries.items():
                config.set(section, key, value)
        if input_sections:
            keyboard = {value for section, entries in input_sections.items()
                        if section.startswith('Joypad ') for value in entries.values()
                        if value.startswith('Keyboard ')}
            for shortcut, binding in config['Shortcuts'].items():
                if binding in keyboard:
                    raise ValueError(f'Controller binding conflicts with preserved shortcut {shortcut}. '
                                     'Choose another gameplay key.')
            # The permanent per-edition native profile is an input, never the
            # destination of an opt-in managed mapping.
            for section, entries in input_sections.items():
                if not config.has_section(section):
                    config.add_section(section)
                for key, value in entries.items():
                    config.set(section, key, value)
            temporary = held.enter_context(cache_dir.child('controls-' + secrets.token_hex(16),
                                                           create=True, exclusive=True))
            destination = held.enter_context(temporary.child('snes9x', create=True, exclusive=True))
            profile = temporary.path
            config_path = profile / 'snes9x/snes9x.conf'
            self._input_profile = (profile, temporary.original, destination.original, None)
        else:
            destination = native
        try:
            text = io.StringIO()
            config.write(text)
            written = destination.write(config_path.name, text.getvalue().encode('utf-8'),
                                        expected=None if input_sections else before, check=check_paths)
            if input_sections:
                self._input_profile = (profile, temporary.original, destination.original, written)
        except (OSError, ValueError):
            self._cleanup_input_profile()
            raise

        def ready():
            check_paths()
            destination.check()
            destination.verify(config_path.name, written)

        env = dict(os.environ, XDG_CONFIG_HOME=str(profile), XDG_DATA_HOME=str(saves),
                   XDG_CACHE_HOME=str(cache), LC_ALL='C', LANGUAGE='C')
        return env, cache / 'session.log', config_path, saves, cache_dir, ready

    def launch(self, request):
        if self.process_running():
            return {'success': False, 'error': 'Another Snes9x session is running.'}
        self.clear_exited_process()
        executable, rom = self.validate(request)
        try:
            with ExitStack() as startup:
                held = startup.enter_context(ExitStack())
                env, log_path, config_path, saves, cache, ready = self._prepare(request, rom, held)
                result = {'success': False, 'backend': 'snes9x', 'rom': str(rom),
                          'config': str(config_path), 'saves': str(saves), 'log': str(log_path)}
                self.last_result = result
                name = log_path.name
                entry = cache.write(name, b'', expected=cache.info(name), check=ready)
                with guard.regular(cache.fd, name, expected=entry) as (pinned, _):
                    log = os.open(f'/proc/self/fd/{pinned.fileno()}', os.O_RDWR | os.O_APPEND | os.O_CLOEXEC)
                    startup.callback(os.close, log)
                ready()
                cache.verify(name, entry)
                self._process = subprocess.Popen([executable, str(rom)], env=env, cwd=saves,
                                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                                 start_new_session=True)
                self._group = self._process.pid
                self._save_access = held.pop_all()
                deadline = time.monotonic() + self.startup_timeout
                marker, tail, offset = self.ROM_LOADED.encode(), b'', 0
                while time.monotonic() < deadline:
                    if self._process.poll() is not None:
                        break
                    # Read the same open log as the child, never a replacement path.
                    block = os.pread(log, 65536, offset)
                    offset += len(block)
                    if marker in tail + block:
                        result['success'] = True
                        result['pid'] = self._process.pid
                        return result
                    tail = (tail + block)[-len(marker):]
                    if not block:
                        time.sleep(0.05)
            result['error'] = f'Snes9x did not confirm ROM loading. See {log_path}'
            self.stop()
            return result
        except (OSError, ValueError, RuntimeError):
            if self._process is not None:
                self.stop()
            else:
                self._cleanup_input_profile()
            raise

    def stop(self):
        if self._process is None:
            self._cleanup_input_profile()
            return False
        process, group = self._process, self._group
        if type(group) is not int or group <= 1 or group == os.getpgrp():
            raise RuntimeError('Refusing to signal an unowned Snes9x process group.')
        for sig, timeout in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 3.0)):
            try:
                os.killpg(group, sig)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                process.poll()
                if not group_exists(group):
                    process.wait()
                    self.clear_exited_process()
                    return True
                time.sleep(0.05)
        raise RuntimeError('Snes9x process group did not terminate; ownership retained.')

    def shutdown(self):
        self.stop()
