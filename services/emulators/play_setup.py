"""Read-only setup hints. The launch controller always repeats its own checks."""
from dataclasses import dataclass

from services.emulators.models import DIRECT, RETROARCH, SNES9X, UNAVAILABLE, executable_path, selected_backend
from services.emulators.models import selected_route
from services.emulators.core_manager import display_name
from services.emulators.on_demand import direct_only
from services.libretro_runtime.core_profiles import profile_for_route
from services.retroarch.core_resolver import CoreResolver
from services.retroarch.discovery import retroarch_installed


@dataclass(frozen=True)
class SetupIssue:
    backend: str
    summary: str
    help: str
    catalog: bool = False
    system: str = ''


def target(game):
    """A platform may have several core selections, even in one collection."""
    from services.library.media_sets import media_for
    media = media_for(game)
    if media:
        return media.route, media.core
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
    name = display_name(profile_for_route(platform))
    reason = str(detail).lower()
    if reason.startswith('import the verified local core') or reason in ('missing', 'not installed'):
        return SetupIssue(DIRECT, f'{name} core needed',
                          'Play sets up the core once, then starts your game. You can cancel a download.')
    if 'pending' in reason or 'requested' in reason:
        return SetupIssue(DIRECT, f'Waiting for {name}', 'Check availability in Managed Libretro settings.')
    if any(phrase in reason for phrase in ('unsafe', 'mismatch', 'unexpected', 'differs', 'invalid')):
        return SetupIssue(DIRECT, f'Check {name}',
                          'This copy couldn’t be verified. Check Managed Libretro in Settings.')
    if 'core' in reason or 'download' in reason:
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
    label = {'fceumm': 'FCEUmm', 'snes9x': 'Snes9x', 'genesis_plus_gx': 'Genesis Plus GX',
             'fbneo': 'FinalBurn Neo', 'mame': 'MAME'}.get(
        resolution.identity, resolution.identity.replace('_', ' '))
    title = f'{label} core needed' if label else 'Core needed'
    if resolution.status == 'unusable':
        return SetupIssue(RETROARCH, 'Check your core folder',
                          f'We couldn’t read the {label or "required"} core. Check the folder in Settings.')
    if resolution.status == 'missing':
        from services.retroarch import core_download
        if core_download.supported(resolution.identity):
            return SetupIssue(RETROARCH, title, 'Choose Play to download it once for RetroArch.')
    return SetupIssue(RETROARCH, title,
                      'Install this core in RetroArch or choose your existing core folder in Settings.')


def inspect_setup(targets, config, managed, *, canceled=lambda: False):
    """Check each distinct request once, without touching games, saves or the network."""
    issues = {}
    resolver = CoreResolver(config)
    installed = retroarch_installed(config)
    for platform, core in dict.fromkeys(targets):
        if canceled():
            break
        backend = selected_backend(config, platform, installed=installed)
        issue = None
        if platform == 'media.unknown' and installed:
            issue = SetupIssue(RETROARCH, 'Choose a system', 'Choose Play to identify the system for this disc.')
        elif backend == DIRECT:
            issue = managed_issue(selected_route(config, platform), *managed.get(platform, (False, '')))
        elif backend == SNES9X:
            try:
                executable_path(config.get('emulation', {}).get('snes9x_executable'))
            except (OSError, ValueError):
                issue = SetupIssue(SNES9X, 'Snes9x needed',
                                   'Install Snes9x or choose the application in your SNES settings.')
        elif backend == UNAVAILABLE:
            issue = SetupIssue(UNAVAILABLE, 'No compatible player',
                               'Check Core Manager for systems you can play on this computer.', True, platform)
        else:
            if direct_only(config, platform, core):
                issues[platform, core] = SetupIssue(
                    RETROARCH, 'Choose a player', 'Choose Play to set up Managed Libretro for this system.',
                    True, platform)
                continue
            issue = _core_issue(resolver.resolve(core, platform_id=platform, canceled=canceled))
        if issue:
            issues[platform, core] = issue
    return issues
