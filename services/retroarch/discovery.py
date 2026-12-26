import os
from pathlib import Path
import shutil



_FLATPAK = 'org.libretro.RetroArch'


def _flatpak_launcher(path):
    """Recognise the installed app's launcher without ever executing a script."""
    if path.is_file() and path.stat().st_size <= 4096:
        with path.open('rb') as stream:
            data = stream.read(4096)
        return data.startswith(b'#!') and b'flatpak run' in data and _FLATPAK.encode() in data
    return False


def flatpak_arcade_directory(command, directory):
    """RetroPie host libraries and the Flatpak runtime can have different ABIs."""
    from .validator import executable_path

    installed = Path.home() / '.var/app' / _FLATPAK / 'config/retroarch/cores'
    if directory and Path(directory).expanduser() not in (
            Path('/opt/retropie/libretrocores'), installed):
        return None  # keep an explicitly chosen custom folder
    executable = executable_path(command) if command else retroarch_executable({})
    if executable and _flatpak_launcher(Path(executable)):
        return installed
    return None


def _exports():
    home = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share')
    yield home / 'flatpak/exports/bin' / _FLATPAK
    for entry in os.environ.get('XDG_DATA_DIRS', '').split(os.pathsep):
        if entry and Path(entry).is_absolute():
            root = Path(entry)
            if root.parts[-3:] == ('flatpak', 'exports', 'share'):
                yield root.parent / 'bin' / _FLATPAK
    if shutil.which('flatpak'):
        yield Path('/var/lib/flatpak/exports/bin') / _FLATPAK


def retroarch_executable(config):
    """Locate an executable, never counting old settings, cores or a data folder.

    This runs during UI construction. Don't start a program to check availability
    or overwrite the user's configured path when an installation disappears.
    """
    from .validator import executable_path

    configured = config.get('retroarch', {}).get('executable')
    for command in dict.fromkeys((configured, 'retroarch', _FLATPAK, *map(str, _exports()))):
        found = executable_path(command)
        if not found or not Path(found).is_absolute():
            continue
        path = Path(found)
        # A locally installed launcher can outlive its Flatpak. In that case
        # neither the wrapper script nor the flatpak tool alone is the player.
        try:
            if _flatpak_launcher(path):
                if not shutil.which('flatpak') or not any(executable_path(str(p)) for p in _exports()):
                    continue
        except OSError:
            continue
        return found
    return None


def retroarch_installed(config):
    return retroarch_executable(config) is not None


class RetroArchDiscovery:



    def __init__(self):

        self.retroarch = None

        self.core_directory = None



    def find_retroarch(self):


        path = retroarch_executable({})


        self.retroarch = path


        return path



    def find_core_directory(self):


        possible = [

    # User RetroArch cores
    os.path.expanduser(
        "~/.config/retroarch/cores"
    ),


    # Standard Linux locations
    "/usr/lib/libretro",

    "/usr/lib/retroarch/cores",

    "/usr/lib/x86_64-linux-gnu/libretro",


    # RetroPie
    "/opt/retropie/libretrocores",


    # Snap
    os.path.expanduser(
        "~/snap/retroarch/common/.config/retroarch/cores"
    ),


    # Flatpak
    os.path.expanduser(
        "~/.var/app/org.libretro.RetroArch/config/retroarch/cores"
    )

]


        for directory in possible:


            if os.path.exists(directory):

                self.core_directory = directory

                return directory



        return None



    def installed(self):


        return self.retroarch is not None
