"""One process-session owner across registered emulator adapters."""
from threading import RLock
from contextlib import contextmanager

from .snes9x import Snes9xLauncher
from .libretro_direct import DirectLibretroLauncher


class EmulatorSession:
    def __init__(self, retroarch, snes9x=None, *, managed_libretro=None):
        self.retroarch = retroarch
        self.snes9x = snes9x if snes9x is not None else Snes9xLauncher()
        self.direct = DirectLibretroLauncher(managed_libretro)
        self._owner = None
        self._lock = RLock()

    @property
    def command(self):
        return self.retroarch.command

    @property
    def active_process(self):
        return self._owner.active_process if self._owner is not None else None

    def process_running(self):
        return any(adapter.process_running() for adapter in (self.retroarch, self.snes9x, self.direct))

    @contextmanager
    def idle_file_access(self):
        """Exclude launches while explicitly backing up or restoring save files."""
        with self._lock:
            if self.process_running():
                raise ValueError('Quit the owned emulator before accessing save files.')
            yield

    def _launch(self, adapter, request):
        with self._lock:
            if self.process_running():
                return {'success': False, 'error': 'Another game session is running.'}
            self.clear_exited_process()
            # Keep ownership even when launch raises or reports a cleanup failure.
            self._owner = adapter
            return adapter.launch(request)

    def launch(self, profile):
        return self._launch(self.retroarch, profile)

    def launch_direct(self, request):
        return self._launch(self.direct, request)

    def launch_standalone(self, request):
        return self._launch(self.snes9x, request)

    def managed_libretro_running(self, *, edition_ids=None):
        with self._lock:
            return (self._owner is self.direct and self.direct.process_running()
                    and (edition_ids is None or self.direct.active_edition_id in edition_ids))

    @property
    def managed_libretro_error(self):
        return self.direct.last_error

    def save_state(self, slot, *, owner):
        with self._lock:
            if not self.managed_libretro_running() or self.direct.active_process is not owner:
                raise ValueError('The selected managed Libretro session is no longer running.')
            return self.direct.save_state(slot)

    def load_state(self, slot, *, owner):
        with self._lock:
            if not self.managed_libretro_running() or self.direct.active_process is not owner:
                raise ValueError('The selected managed Libretro session is no longer running.')
            return self.direct.load_state(slot)

    def clear_exited_process(self):
        with self._lock:
            for adapter in (self.retroarch, self.snes9x, self.direct):
                adapter.clear_exited_process()
            if not self.process_running():
                self._owner = None

    def stop(self):
        with self._lock:
            return self._owner.stop() if self._owner is not None else False

    def shutdown(self):
        errors = []
        with self._lock:
            for adapter in (self.retroarch, self.snes9x, self.direct):
                try:
                    adapter.shutdown()
                except (OSError, RuntimeError) as exc:
                    errors.append(str(exc))
        if errors:
            raise RuntimeError('; '.join(errors))
