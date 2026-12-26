"""Verified game and system borders shared by the two desktop players.

A bezel and an overlay can use the very same picture. Only RetroArch needs
a descriptor. Generate it locally, never run or import provider settings.
"""
from collections import defaultdict
from hashlib import sha256
import os
from pathlib import Path
import stat

from services import emumovies as em, file_guard, media_paks as paks
from services.artwork.catalog import CoverMismatch, Stopped
from services.artwork.download import free_space


BORDER_LABELS = {paks.NES: 'Nintendo NES', paks.SNES: 'Super Nintendo (SNES)'}


def _label(system, target):
    if target is not None:
        return target.stem + '.png'
    return 'Duimon ' + BORDER_LABELS.get(system, paks.DISPLAY_SYSTEMS[system]) + '.png'


def overlay_location(root, system, digest, target=None):
    """Only local, fixed labels form directories. Title text is sanitized by overlay_files."""
    if target is None:
        folder = root / 'Duimon'
    else:
        folder = root / 'The Bezel Project' / paks.DISPLAY_SYSTEMS[system]
    image, setup, settings = em.overlay_files(_label(system, target), digest)
    return folder / image, folder / setup, settings


def _read(path, limit):
    try:
        return file_guard.read(path, limit=limit)
    except FileNotFoundError:
        return None


def _checked_picture(path, digest):
    data = _read(path, paks.MAX_FRAME_BYTES)
    if data is not None:
        if sha256(data).hexdigest() != digest:
            raise ValueError('A local border has changed. Check the file before downloading.')
        paks.frame_dimensions(data)
    return data


def local_overlay(path, settings, digest):
    """Recognize partial installs, without replacing a user-edited file."""
    config = _read(path, len(settings))
    if config is not None and config != settings:
        raise ValueError('The overlay settings were edited. Nothing was replaced.')
    data = _checked_picture(path.with_suffix('.png'), digest)
    return data, data is not None and config is not None


def console_picture(system, style, config=None):
    """The single-picture preview can also use a previously downloaded overlay."""
    picture = paks.PICTURES[system][style]
    try:
        data, _ = paks.frame_data(system, picture.digest)
    except FileNotFoundError:
        if style != 'day' or not config:
            raise
        try:
            root = em.overlay_folder(config)
        except ValueError:
            raise FileNotFoundError from None
        image, _, _ = overlay_location(root, system, picture.digest)
        data = _checked_picture(image, picture.digest)
        if data is None:
            raise
    picture.check(data)
    return data


class LocalPictures:
    """One lazy size index per job. Size filters candidates, never establishes a match."""

    def __init__(self, root, guard):
        self.root, self.guard = root, guard
        self.sizes = None

    def _index(self):
        self.sizes = defaultdict(set)
        # Look in the same directory tree as the overlay picker, including custom
        # subfolders. Never follow links or walk an entire home or filesystem.
        locations = [paks._image_folder()]
        if self.root:
            if self.root.parent == self.root or Path.home().is_relative_to(self.root):
                raise ValueError('Choose a dedicated overlay folder in Settings.')
            locations.append(self.root)
        seen = set()
        n = 0
        while locations:
            path = locations.pop()
            try:
                with file_guard.directory(path) as folder, os.scandir(folder.fd) as entries:
                    if folder.original in seen:
                        continue
                    seen.add(folder.original)
                    for entry in entries:
                        if n % 128 == 0:
                            self.guard()
                        if n >= 100_000:
                            raise ValueError('Too many files to check in the border folder.')
                        n += 1
                        if entry.is_dir(follow_symlinks=False):
                            locations.append(path / entry.name)
                            continue
                        if not entry.name.lower().endswith('.png'):
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISREG(info.st_mode) and 0 < info.st_size <= paks.MAX_FRAME_BYTES:
                            self.sizes[info.st_size].add(path / entry.name)
                    folder.check()
            except FileNotFoundError:
                continue

    def remember(self, data, path=None):
        if self.sizes is not None:
            self.sizes[len(data)].add(path or paks._image_folder() / (sha256(data).hexdigest() + '.png'))

    def matching(self, asset):
        if self.sizes is None:
            self._index()
        for path in self.sizes.get(asset.size, ()):
            self.guard()
            data = _read(path, paks.MAX_FRAME_BYTES)
            if not data or len(data) != asset.size:
                continue
            if isinstance(asset, paks.Picture):
                if sha256(data).hexdigest() == asset.digest:
                    return data
            else:
                try:
                    asset.verify(data)
                except CoverMismatch:
                    continue
                return data
        return None


class Borders:
    """Resolve both outputs together and only fetch the missing, matched picture once."""

    def __init__(self, config, overlay_requested, fetch, validate, guard):
        self.config, self.fetch, self.validate, self.guard = config, fetch, validate, guard
        self.root = None
        if config:
            try:
                self.root = em.overlay_folder(config())
            except ValueError:
                if overlay_requested:
                    raise
        self.local = LocalPictures(self.root, guard)

    def save(self, system, kinds, report, *, game=None, resolve=None, recheck=None):
        self.guard()
        target = game.target if game else None
        bezel, overlay = ('game', 'game_overlay') if game else ('console', 'overlay')
        want_bezel, want_overlay = bezel in kinds, overlay in kinds
        if game:
            installed = paks.installed_bezel(system, game.edition)
            cached = paks.overlay_picture(system, game.edition)
            if installed and cached and installed != cached:
                raise ValueError('This game has conflicting local border records. Nothing was replaced.')
            digest = installed or cached
            asset = None
        else:
            asset = paks.PICTURES[system]['day']
            digest = asset.digest
        # The local identity is sufficient for an already installed game. No
        # provider request (even for the PNG list) is necessary in this case.
        data = None
        if digest:
            try:
                data, _ = paks.frame_data(system, digest)
            except FileNotFoundError:
                pass
        have_bezel = data is not None and (not game or bool(installed))
        have_overlay = False
        if digest and self.root and (want_overlay or data is None):
            image, path, settings = overlay_location(self.root, system, digest, target)
            if want_overlay:
                copy, have_overlay = local_overlay(path, settings, digest)
            else:
                copy = _checked_picture(image, digest)
            if data is None:
                data = copy
        if want_bezel and have_bezel:
            report(system, bezel, 'existing')
        if want_overlay and have_overlay:
            report(system, overlay, 'existing')
        need_bezel, need_overlay = want_bezel and not have_bezel, want_overlay and not have_overlay
        if not need_bezel and not need_overlay:
            return
        if game:
            recheck()
        if data is None:
            if game:
                asset = resolve()
                if not asset:
                    for kind in kinds:
                        report(system, kind, 'unmatched')
                    return
            data = self.local.matching(asset)
            if data is None:
                if game:
                    recheck()
                data, _ = self.fetch(asset.url, asset.size, '')
            if game:
                asset.verify(data)
        if not game:
            asset.check(data)
        actual = sha256(data).hexdigest()
        if digest and digest != actual:
            raise ValueError('The original border no longer matches this picture.')
        self.validate(data)
        self.guard()
        if game:
            recheck()
        if need_overlay and em.overlay_folder(self.config()) != self.root:
            raise Stopped('The overlay folder changed. Refresh your selection.')
        if need_bezel:
            if game:
                paks.install_bezel(system, game.edition, data)
            else:
                paks.store_console_frame(system, 'day', data)
            self.local.remember(data)
            report(system, bezel, 'added')
        if need_overlay:
            self.guard()
            if game:
                recheck()
            image, path, settings = overlay_location(self.root, system, actual, target)
            free_space(path.parent)
            # Recheck both files just before publishing, including interrupted installs.
            _, present = local_overlay(path, settings, actual)
            if not present:
                em.keep_overlay(path.parent, _label(system, target), data)
                if not local_overlay(path, settings, actual)[1]:
                    raise ValueError('The new overlay could not be verified.')
            if game:
                paks.remember_overlay_picture(system, game.edition, data)
            self.local.remember(data, image)
            report(system, overlay, 'existing' if present else 'added')
