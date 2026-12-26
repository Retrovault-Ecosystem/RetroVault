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

    def _installed_runtime(self):
        if self._runtime is None:
            from .managed_desktop import DesktopLibraryRuntime
            self._runtime = DesktopLibraryRuntime()
        return self._runtime

    def status(self, platform_id):
        from services.libretro_runtime.core_profiles import profile_for_route
        try:
            runtime = self._installed_runtime()
            if callable(getattr(type(runtime), 'desktop_status', None)):
                return runtime.desktop_status(platform_id)
            # A trusted embedding can supply a pre-admitted runtime directly.
            pin = runtime.approved_core(platform_id)
            profile = profile_for_route(platform_id)
            if pin is None or pin.filename != profile.filename:
                return False, 'The managed runtime has no approved core for this console.'
            return True, f'{profile.library_name} is ready.'
        except (OSError, RuntimeError, ValueError) as exc:
            return False, str(exc)

    def can_request(self, platform_id):
        offered = getattr(self._runtime, 'can_request_core', None)
        return callable(offered) and offered(platform_id) is True

    def local_installation(self, platform_id):
        """An external manager may not expose its local filesystem."""
        runtime = self._installed_runtime()
        if not callable(getattr(type(runtime), 'core_installed', None)):
            return None
        return runtime.core_installed(platform_id)

    def import_core(self, platform_id, path):
        runtime = self._installed_runtime()
        if not callable(getattr(type(runtime), 'import_core', None)):
            raise ValueError('This manager does not accept local files.')
        return runtime.import_core(platform_id, path)

    def request_core(self, platform_id):
        if not self.can_request(platform_id):
            raise ValueError('No approved download is available. Check availability in Settings.')
        return self._runtime.request_core(platform_id)

    @property
    def supports_archives(self):
        return getattr(self._runtime, 'supports_archives', False) is True

    def launch(self, request):
        if type(request) is not LibraryDirectRequest:
            # The original experimental NES plan never conferred admission authority.
            request.validate()
            return {'success': False, 'backend': DIRECT, 'operational': False,
                    'error': 'Direct libretro source candidate: launch withheld until the '
                             'isolated launcher, collector and artifact admission are qualified.'}

        from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
        from services.libretro_runtime.linux_backing_store import observe_cartridge_sha256

        core = self._installed_runtime().approved_core(request.route)
        cartridge = request.cartridge_path
        content = request.archive_content
        if content is None:
            content = ResolvedContent(cartridge, '', cartridge, observe_cartridge_sha256(cartridge))
        elif (not self.supports_archives or type(content) is not ResolvedContent
              or not content.archive_member or content.source_path != cartridge):
            raise ValueError('Unexpected managed archive selection.')
        edition = {'rom': cartridge, 'local_file_id': request.local_file_id}
        candidate = select_direct_candidate(request.platform_id, edition, content, core,
                                            archive_member=content.archive_member)
        if candidate.route != request.route:
            raise ValueError('The approved core differs from the Library selection.')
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
