"""Deterministic local binary resolution; RVDB knowledge is not installation state."""
from dataclasses import dataclass
import os
from pathlib import Path
import sys

from services.retroarch.core_identity import canonical_libretro_core_identity
from services.emulators.models import NEO_GEO
from services.presentation.platform_policy import PlatformPresentationPolicyRegistry


def core_suffix():
    return {"win32": ".dll", "darwin": ".dylib"}.get(sys.platform, ".so")


def usable_core_file(path):
    try:
        path = Path(path)
        return (path.suffix.casefold() == core_suffix() and path.is_file()
                and path.stat().st_size > 0 and os.access(path, os.R_OK))
    except (OSError, TypeError, ValueError):
        return False


@dataclass(frozen=True)
class CoreResolution:
    status: str
    identity: str = ""
    path: str | None = None
    candidates: tuple[str, ...] = ()
    message: str = ""


class CoreResolver:
    def __init__(self, config):
        self.executable = config.get("retroarch", {}).get("executable", "")
        self.core_directory = config.get("retroarch", {}).get("cores", {}).get("directory", "")

    @staticmethod
    def selection(name, platform_id=None):
        requested = name.strip() if isinstance(name, str) else ""
        platform_id = platform_id.strip() if isinstance(platform_id, str) else ""
        if platform_id == NEO_GEO:
            cores = ('fbneo',)
        elif platform_id.startswith('media.'):
            from services.library.media_formats import media_core
            allowed = media_core(platform_id)
            cores = (allowed,) if allowed else ()
        elif requested and platform_id == 'platform.arcade':
            cores = PlatformPresentationPolicyRegistry.compatible_core_identities(
                platform_id, include_set_specific=True)
        else:
            cores = PlatformPresentationPolicyRegistry.compatible_core_identities(platform_id)
        if platform_id and not cores:
            return CoreResolution("no_policy", message=f"No local core policy is configured for {platform_id}.")
        if not requested:
            if len(cores) == 1:
                requested = cores[0]
            elif cores:
                return CoreResolution("selection_required", candidates=cores,
                                      message="Select an eligible core: " + ", ".join(cores))
            else:
                return CoreResolution("no_policy", message="No emulator core is selected.")
        try:
            identity = canonical_libretro_core_identity(requested)
        except ValueError as exc:
            return CoreResolution("invalid", message=str(exc))
        if platform_id and identity not in cores:
            return CoreResolution("incompatible", identity, message=f"Core {identity} is not eligible for {platform_id}.")
        return CoreResolution("selected", identity)

    def resolve(self, name, platform_id=None, *, canceled=None):
        """Prefer the user's configured player. Never fetch anything here."""
        result = self._configured(name, platform_id, canceled=canceled)
        if result.status not in ('missing', 'resolved'):
            return result
        if canceled is not None and canceled():
            raise InterruptedError('Core inspection was canceled.')
        from services.retroarch import core_download
        try:
            if result.path:
                # A folder scan (or an explicit path) can include our private
                # files. It must not bypass their saved signature checks.
                selected = Path(result.path)
                path = selected.resolve()
                private = core_download.directory()
                if (not selected.is_relative_to(private)
                        and not selected.parent.resolve().is_relative_to(private.resolve())
                        and not path.is_relative_to(private.resolve())):
                    return result
            installed = core_download.installed(result.identity)
            if result.path and (not installed or installed.resolve() != path):
                raise ValueError('Unrecognized file in the RetroVault download directory.')
            if installed:
                return CoreResolution('resolved', result.identity, str(installed), (str(installed),))
            return result
        except (OSError, RuntimeError, ValueError) as exc:
            return CoreResolution('unusable', result.identity, message=f'Check the downloaded core: {exc}')

    def flatpak_arcade(self, identity):
        """Prefer the player's own arcade builds over incompatible host plugins.

        Missing means the usual verified on-demand store can supply the core.
        A bad file is never permission to replace it or to load a host copy.
        """
        from services import file_guard
        from services.retroarch import core_download
        from services.retroarch.discovery import flatpak_arcade_directory

        if identity not in ('fbneo', 'mame') or not core_download.filename(identity):
            return None
        try:
            root = flatpak_arcade_directory(self.executable, self.core_directory)
            if root is None:
                return None
            name = core_download.filename(identity)
            path = str(root / name)
            with file_guard.directory(root) as folder:
                with file_guard.regular(folder.fd, name) as (file, info):
                    for item in (os.fstat(folder.fd), info):
                        if item.st_uid not in (0, os.geteuid()) or item.st_mode & 0o022:
                            raise ValueError('Check the permissions of the RetroArch core and its folder.')
                    core_download._check_binary(file.read(64))
                folder.check()
            return CoreResolution('resolved', identity, path, (path,))
        except FileNotFoundError:
            return CoreResolution('missing', identity, message=f'RetroArch needs the {identity} core.')
        except (OSError, TypeError, ValueError, RuntimeError) as exc:
            return CoreResolution('unusable', identity, message=f'Check the RetroArch arcade core: {exc}')

    def _configured(self, name, platform_id, *, canceled):
        selection = self.selection(name, platform_id)
        if selection.status != "selected":
            return selection
        identity = selection.identity
        requested = name.strip() if isinstance(name, str) else ""
        explicit = bool(requested and ("/" in requested or "\\" in requested or requested.startswith("~")))
        try:
            if explicit:
                path = Path(requested).expanduser().absolute()
                if not usable_core_file(path):
                    return CoreResolution("unusable", identity, message=f"Core file is missing, empty, unreadable, or unsupported: {path}")
                return CoreResolution("resolved", identity, str(path), (str(path),))
            if platform_id in (NEO_GEO, 'platform.arcade'):
                arcade = self.flatpak_arcade(identity)
                if arcade is not None:
                    return arcade
            if not self.core_directory:
                return CoreResolution("missing", identity, message="No core directory is configured.")
            directory = Path(self.core_directory).expanduser()
            if not directory.is_dir() or not os.access(directory, os.R_OK | os.X_OK):
                return CoreResolution("unusable", identity, message=f"Core directory is unavailable: {directory}")
            matches, unusable = {}, []
            def scan_error(error):
                raise error
            for root, dirs, files in os.walk(directory, onerror=scan_error):
                if canceled is not None and canceled():
                    # A background inventory must never publish a partial match.
                    raise InterruptedError('Core inspection was canceled.')
                dirs.sort()
                for filename in sorted(files):
                    if canceled is not None and canceled():
                        raise InterruptedError('Core inspection was canceled.')
                    if Path(filename).suffix.casefold() != core_suffix():
                        continue
                    if canonical_libretro_core_identity(filename) != identity:
                        continue
                    path = Path(root, filename).absolute()
                    if usable_core_file(path):
                        # Deduplicate aliases while retaining a semantically named
                        # path for the launch profile and package policy checks.
                        matches.setdefault(str(path.resolve()), str(path))
                    else:
                        unusable.append(str(path))
            candidates = tuple(sorted(matches.values()))
            if len(candidates) > 1:
                return CoreResolution("ambiguous", identity, candidates=candidates,
                                      message=f"Multiple installations match core {identity}: " + ", ".join(candidates))
            if candidates:
                return CoreResolution("resolved", identity, candidates[0], candidates)
            if unusable:
                return CoreResolution("unusable", identity, candidates=tuple(unusable),
                                      message=f"Installed core {identity} is empty or unreadable.")
            return CoreResolution("missing", identity, message=f"Required core {identity} is not installed.")
        except (OSError, TypeError, ValueError) as exc:
            return CoreResolution("unusable", identity, message=f"Cannot inspect core installation: {exc}")

    def find(self, name):
        return self.resolve(name).path

    @staticmethod
    def contains_core(directory):
        try:
            path = Path(directory).expanduser()
            if not directory or not path.is_dir() or not os.access(path, os.R_OK | os.X_OK):
                return False
            def scan_error(error):
                raise error
            return any(usable_core_file(Path(root, file))
                       for root, _, files in os.walk(path, onerror=scan_error)
                       for file in files if file.casefold().endswith("_libretro" + core_suffix()))
        except (OSError, TypeError, ValueError):
            return False
