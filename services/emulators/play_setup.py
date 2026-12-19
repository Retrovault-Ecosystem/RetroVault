"""Read-only setup hints. The launch controller always repeats its own checks."""
from dataclasses import dataclass

from services.emulators.models import DIRECT, RETROARCH, SNES9X, executable_path, selected_backend
from services.libretro_runtime.core_profiles import core_profile_for
from services.retroarch.core_resolver import CoreResolver
from services.retroarch.validator import executable_path as retroarch_executable


@dataclass(frozen=True)
class SetupIssue:
    backend: str
    summary: str
    help: str
    catalog: bool = False


def target(game):
    """A platform may have several core selections, even in one collection."""
    return (str(getattr(game, 'rvdb_platform_id', '') or ''),
            str(getattr(game, 'core', '') or '').strip())


def availability_message(detail):
    """Keep a missing session, unreadable installation and missing core distinct."""
    if detail.startswith('[Errno'):
        if '/run/user/' in detail or 'systemd' in detail:
            return 'Open RetroVault in your desktop session, then check availability again.'
        return 'A local component could not be opened. Check the installation and try again.'
    return detail


def managed_issue(platform, ready, detail):
    if ready is True:
        return None
    name = core_profile_for(platform).library_name
    reason = str(detail).lower()
    if 'pending' in reason or 'requested' in reason:
        return SetupIssue(DIRECT, f'Waiting for {name}', 'Check availability in Managed Libretro settings.')
    if any(phrase in reason for phrase in ('unsafe', 'mismatch', 'unexpected', 'differs', 'invalid')):
        return SetupIssue(DIRECT, f'Check {name}',
                          'This copy couldn’t be verified. Check Managed Libretro in Settings.')
    if 'core' in reason or 'download' in reason or reason in ('missing', 'not installed'):
        return SetupIssue(DIRECT, f'{name} core needed',
                          'To play, open Settings and check this plug-in under Managed Libretro.')
    return SetupIssue(DIRECT, 'Check Managed Libretro',
                      f'We couldn’t confirm {name}. Check availability in Settings.')


def _core_issue(resolution):
    if resolution.path:
        return None
    if resolution.status == 'ambiguous':
        return SetupIssue(RETROARCH, 'Several matching cores',
                          'In Settings, choose a folder with just one copy of this core.')
    if resolution.status in ('no_policy', 'invalid', 'incompatible'):
        return SetupIssue(RETROARCH, 'Check core support',
                          'This game needs a compatible plug-in. See which ones work with this system.', True)
    if resolution.status == 'selection_required':
        return SetupIssue(RETROARCH, 'Choose a compatible core', 'Review the choices in RetroArch Cores.', True)
    label = {'fceumm': 'FCEUmm', 'snes9x': 'Snes9x', 'genesis_plus_gx': 'Genesis Plus GX'}.get(
        resolution.identity, resolution.identity.replace('_', ' '))
    title = f'{label} core needed' if label else 'Core needed'
    if resolution.status == 'unusable':
        return SetupIssue(RETROARCH, 'Check your core folder',
                          f'We couldn’t read the {label or "required"} core. Check the folder in Settings.')
    return SetupIssue(RETROARCH, title,
                      'Install this core in RetroArch or choose your existing core folder in Settings.')


def inspect_setup(targets, config, managed, *, canceled=lambda: False):
    """Check each distinct request once, without touching games, saves or the network."""
    issues = {}
    resolver = CoreResolver(config)
    installed = None
    for platform, core in dict.fromkeys(targets):
        if canceled():
            break
        backend = selected_backend(config, platform)
        issue = None
        if backend == DIRECT:
            issue = managed_issue(platform, *managed.get(platform, (False, '')))
        elif backend == SNES9X:
            try:
                executable_path(config.get('emulation', {}).get('snes9x_executable'))
            except (OSError, ValueError):
                issue = SetupIssue(SNES9X, 'Snes9x needed',
                                   'Install Snes9x or choose the application in your SNES settings.')
        else:
            if installed is None:
                installed = bool(retroarch_executable(config.get('retroarch', {}).get('executable')))
            if not installed:
                issue = SetupIssue(RETROARCH, 'RetroArch needed',
                                   'Install RetroArch or choose the application in Settings.')
            else:
                issue = _core_issue(resolver.resolve(core, platform_id=platform, canceled=canceled))
        if issue:
            issues[platform, core] = issue
    return issues
