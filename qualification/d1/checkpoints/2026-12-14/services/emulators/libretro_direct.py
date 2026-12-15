"""Application adapter for the separately managed, profile-bound Libretro worker."""

from .models import DIRECT, LibraryDirectRequest


class DirectLibretroLauncher:
    command = ()

    def __init__(self, runtime=None):
        self._runtime = runtime
        self.active_edition_id = None

    @property
    def active_process(self):
        return self._runtime.active_process if self._runtime is not None else None

    @property
    def last_error(self):
        return self._runtime.last_error if self._runtime is not None else None

    def process_running(self):
        return self._runtime is not None and self._runtime.process_running()

    def launch(self, request):
        if type(request) is not LibraryDirectRequest:
            # The original experimental NES plan never conferred admission authority.
            request.validate()
            return {'success': False, 'backend': DIRECT, 'operational': False,
                    'error': 'Direct libretro source candidate: launch withheld until the '
                             'isolated launcher, collector and artifact admission are qualified.'}

        from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
        from services.libretro_runtime.linux_backing_store import observe_cartridge_sha256

        if self._runtime is None:
            from services.libretro_runtime.library_runtime import ManagedLibraryRuntime

            self._runtime = ManagedLibraryRuntime()
        core = self._runtime.approved_core(request.platform_id)
        cartridge = request.cartridge_path
        content = ResolvedContent(cartridge, '', cartridge, observe_cartridge_sha256(cartridge))
        edition = {'rom': cartridge, 'local_file_id': request.local_file_id}
        candidate = select_direct_candidate(request.platform_id, edition, content, core)
        result = self._runtime.launch(candidate)
        if result.get('success') is True:
            self.active_edition_id = request.local_file_id
        return result

    def clear_exited_process(self):
        if self._runtime is not None:
            self._runtime.clear_exited_process()
            if self._runtime.active_process is None:
                self.active_edition_id = None

    def stop(self):
        return self._runtime is not None and self._runtime.stop()

    def shutdown(self):
        if self._runtime is not None:
            self._runtime.shutdown()

    def save_state(self, slot):
        if self._runtime is None:
            raise ValueError('No managed Libretro session is running.')
        return self._runtime.save_state(slot)

    def load_state(self, slot):
        if self._runtime is None:
            raise ValueError('No managed Libretro session is running.')
        return self._runtime.load_state(slot)
