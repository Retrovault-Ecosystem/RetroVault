"""First-use offers. Building an offer never installs or contacts a provider."""

from dataclasses import dataclass
import fcntl
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from config.paths import config_file, data_home
from services import file_guard
from services.libretro_runtime import desktop_catalog
from services.libretro_runtime.core_profiles import profile_for_route
from services.retroarch import core_download

from . import core_manager, core_source
from .models import DIRECT, RETROARCH, selected_backend, selected_route


def direct_only(config, platform, core):
    """Suggest a direct player only where no RetroArch Library route exists.

    A failed or missing RetroArch installation is never permission to switch.
    """
    from services.retroarch.core_resolver import CoreResolver
    return (bool(platform) and selected_backend(config, platform) == RETROARCH
            and CoreResolver.selection(core, platform).status == 'no_policy'
            and core_manager.verified_for_direct_play(selected_route(config, platform)))


@dataclass(frozen=True, slots=True)
class Offer:
    player: str
    identifier: str
    name: str
    filename: str
    route: str = ''
    local: Path | None = None
    url: str = ''
    size: int = 0
    connection: core_source.Connection | None = None


def source_file():
    return config_file('managed-core-source.txt')


def _base(value):
    """Private/distributor sources serve raw content by approved hash only."""
    if not value:
        return ''
    if (len(value) > 1024 or not re.fullmatch(
            r'https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~-]+)*/?', value)
            or any(p in ('.', '..') for p in value.split('/'))):
        raise ValueError('Use an HTTPS server address with no password, query or special characters.')
    url = urlsplit(value)
    if not url.hostname or url.port == 0 or any(not part for part in url.hostname.split('.')):
        raise ValueError('Check the core server address.')
    return value.rstrip('/')


def _configured_source():
    try:
        configured = file_guard.read(source_file(), limit=1025).decode('ascii').removesuffix('\n')
    except FileNotFoundError:
        return None
    return None if configured == '@private' else _base(configured)


def source():
    return _configured_source() or ''


def set_source(snapshot, value):
    base = '@private' if value is None else _base(value.strip())
    if snapshot.path != source_file().absolute():
        raise ValueError('Core source location changed.')
    snapshot.publish((base + '\n').encode('ascii'))


def managed(route):
    """Called only after this exact managed route is known to be missing."""
    if not core_manager.verified_for_direct_play(route):
        return None
    profile = profile_for_route(route)
    pin = desktop_catalog.entry(route).artifact
    local = core_manager.available_build(route)
    # An explicitly blank server address still means local files only.
    base = '' if local else _configured_source()
    connection = core_source.paired(pin) if base is None else None
    if connection:
        base = connection.base
    url = f'{base}/{pin.sha256}/{pin.filename}' if base else ''
    return Offer(DIRECT, profile.core_id, core_manager.display_name(profile), pin.filename,
                 route, local, url, pin.size, connection)


def retroarch(identity):
    """Compatibility with a selected game is checked separately by CoreResolver."""
    identifier = identity.casefold()
    name = core_manager.CORE_NAMES.get(identifier)
    if not name or not core_download.supported(identifier):
        return None
    return Offer(RETROARCH, identifier, name, core_download.filename(identifier),
                 url=core_download.PROVIDER)


def install(offer, session, transfer, *, check, chosen=None):
    """Entered on Play or manual setup. Never switch players, replace files or fall back."""
    def current():
        check()
        if session.process_running():
            raise ValueError('Close the running game before installing a core.')

    current()
    if offer.player == RETROARCH:
        if retroarch(offer.identifier) != offer or chosen is not None:
            raise ValueError('The RetroArch download has changed.')
        return core_download.install(offer.identifier, transfer, check=current)
    if offer.player != DIRECT or managed(offer.route) != offer:
        raise ValueError('The managed core source changed. Check Core Manager.')
    if session.managed_core_installed(offer.route) is not False:
        raise ValueError('Core installation changed. Check Core Manager.')

    def publish(path):
        current()
        if managed(offer.route) != offer:
            raise ValueError('The managed core source changed during installation.')
        # The existing guarded installer checks the exact byte count and SHA-256,
        # rejects concurrent replacement, and reads the published file back.
        result = session.import_managed_core(offer.route, path)
        if session.managed_core_installed(offer.route) is not True:
            raise ValueError('Could not confirm the installed Managed Libretro core.')
        return result

    if offer.local or offer.url:
        if chosen is not None:
            raise ValueError('Unexpected file for this offer.')
        if offer.local:
            return publish(offer.local)
        # Both editions share the same data home. Do not pay for two transfers
        # when two windows approve the same missing build at the same time.
        pin = desktop_catalog.entry(offer.route).artifact
        lock = data_home() / 'retrovault' / 'libretro' / 'transfers' / pin.sha256
        with file_guard.directory(lock, create=True) as folder:
            try:
                fcntl.flock(folder.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError('This core is already downloading. Wait for it to finish.') from exc
            current()
            if session.managed_core_installed(offer.route) is not False or managed(offer.route) != offer:
                raise ValueError('Core setup changed. Choose Play again.')
            with TemporaryDirectory(prefix='retrovault-core-') as scratch:
                path = Path(scratch) / offer.filename
                with path.open('xb') as stream:
                    transfer(offer.url, offer.size, stream)
                    if stream.tell() != offer.size:
                        raise ValueError('Incomplete core transfer.')
                folder.check()
                return publish(path)
    if not chosen or Path(chosen).name != offer.filename:
        raise ValueError(f'Choose the approved file named {offer.filename}.')
    return publish(Path(chosen))
