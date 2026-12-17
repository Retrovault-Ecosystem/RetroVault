"""Offline desktop builds from the paired NES Q-1/Q-2 and SNES C-1/C-2 tickets.

Only the build, effective options and viewport policy carry over. Each Library
selection needs fresh content, edition, admission, worker and run identities.
"""
import errno
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path

from services import file_guard as guard
from .core_acquisition import CorePublicationError, _directory, _verify_bytes
from .core_profiles import CoreBuildPin
from .desktop_link import Cartridge, CoreStatus, platform_profile
from .library_admission import CartridgeTemplate, canonical
from .models import Limits


_TEMPLATES = {
    'platform.nintendo.nes': '22fc189cdf877f4526def393138067186931ddf20aca1a9d4c5948927bd5ffe2',
    'platform.nintendo.snes': 'ba4a21d55d77222e5077ab5d9cd9867cee07b68e93c7b20a05ccabc1f13a5575',
}
PLATFORMS = tuple(_TEMPLATES)
_CATALOG = Path(__file__).with_suffix('.json')


def _request(platform):
    platform_profile(platform)
    with _CATALOG.open('rb') as source:
        raw = source.read(65537)
    if len(raw) > 65536:
        raise ValueError('Oversized desktop core catalog.')
    catalog = json.loads(raw)
    if type(catalog) is not dict or catalog.keys() != _TEMPLATES.keys():
        raise ValueError('Unexpected desktop core catalog.')
    template = CartridgeTemplate.decode(canonical(catalog[platform]), _TEMPLATES[platform])
    if template.request.platform_id != platform:
        raise ValueError('Desktop core template is for another console.')
    return template.request


def entry(platform: str) -> CoreBuildPin:
    """Return an exact approved pin. This has no core acquisition side effects."""
    return _request(platform).approved_build


def template_for(status: CoreStatus, cart: Cartridge) -> CartridgeTemplate:
    if type(status) is not CoreStatus or status.state != 'ready' or type(cart) is not Cartridge:
        raise ValueError('Select a cartridge for a ready managed core.')
    request = _request(status.platform)
    if (status.build != request.approved_build or type(cart.suffix) is not str
            or cart.suffix not in request.profile.content_suffixes or type(cart.data) is not bytes
            or not 0 < len(cart.data) <= Limits().rom_bytes):
        raise ValueError('Unexpected desktop build, cartridge format or size.')
    selected = replace(request, content_path='/d1/content/cartridge' + cart.suffix,
                       content_sha256=sha256(cart.data).hexdigest())
    return CartridgeTemplate(selected, cart.candidate_sha256, len(cart.data))


def verified_core(root: Path, platform: str) -> bytes:
    """Return the very bytes checked for admission, never a pathname to reopen."""
    pin = entry(platform).artifact
    with _directory(Path(root)) as directory:
        folder = guard.Directory(directory, root)
        with guard.regular(directory, pin.filename) as (source, item):
            if item.st_uid != os.geteuid() or item.st_mode & 0o022 or item.st_size != pin.size:
                raise ValueError('Installed desktop core has unsafe metadata or an unexpected size.')
            output = BytesIO()
            _verify_bytes(source, pin, output)
        folder.check()
        return output.getvalue()


def install_core(root: Path, platform: str, source: Path) -> Path:
    """Explicitly import one pinned local binary into the existing SDK directory."""
    root, path = Path(root), Path(source).absolute()
    pin = entry(platform).artifact
    with _directory(root) as directory:
        folder = guard.Directory(directory, root)
        if folder.info(pin.filename) is not None:
            raise FileExistsError(errno.EEXIST, 'Core already exists', pin.filename)
        with guard.directory(path.parent) as selected:
            before = selected.info(path.name)

            def check():
                selected.check()
                selected.verify(path.name, before)

            try:
                with folder.writer(pin.filename, expected=None, mode=0o600, prefix='.core-',
                                   digest=bytes.fromhex(pin.sha256), check=check) as pending:
                    with guard.regular(selected.fd, path.name, expected=before, single=False) as (stream, info):
                        if info.st_size != pin.size:
                            raise ValueError('Local core has an unexpected size.')
                        _verify_bytes(stream, pin, pending.stream)
            except guard.PublicationUncertain as error:
                raise CorePublicationError(error.errno, str(error), pin.filename) from error
    return root / pin.filename
