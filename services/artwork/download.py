"""Cancellable missing-only and refresh passes over detached Library identities."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import shutil
from time import time

from services import file_guard
from .catalog import Catalog, Index, Stopped, bucket, title_key
from .collection import MAX_BYTES, LOCAL, Album, artwork_root

RUN_LIMIT = 1024 ** 3
FREE_RESERVE = 512 * 1024 ** 2


@dataclass
class Totals:
    examined: int = 0
    saved: int = 0
    unchanged: int = 0
    unavailable: int = 0
    skipped: int = 0
    errors: int = 0
    received: int = 0

    def text(self):
        return (f'{self.examined} games checked   ·   {self.saved} pictures saved   ·   '
                f'{self.unchanged} up to date   ·   {self.unavailable} unmatched   ·   {self.errors} errors')


def _verify_local(item):
    # A conditional response is sufficient only if the approved bytes still exist.
    try:
        data = file_guard.read(item.path, limit=MAX_BYTES)
    except (OSError, ValueError):
        return False
    return sha256(data).hexdigest() == Path(item.path).stem


def free_space(directory):
    root = artwork_root(directory)
    while not root.exists() and root.parent != root:
        root = root.parent
    if shutil.disk_usage(root).free < FREE_RESERVE + MAX_BYTES:
        raise Stopped('Low storage. RetroVault keeps at least 512 MB free.')


class ArtworkPass:
    """Work on sealed inputs. A change is visible only after its verified album write."""

    def __init__(self, directory, options, mode, fetch, *, cancelled=lambda: False,
                 saved=lambda *_: None, progress=lambda *_: None, now=None):
        if mode not in ('auto', 'missing', 'refresh'):
            raise ValueError('Choose a supported refresh action.')
        self.album = Album(directory)
        self.options, self.mode = options, mode
        self.fetch = fetch
        self.catalog = Catalog(Index(self._get, fresh=mode == 'refresh' or (mode == 'auto' and bool(options.days))))
        self.cancelled, self.saved, self.progress = cancelled, saved, progress
        self.now = int(time() if now is None else now)
        self.count = Totals()
        self.failures = []

    def guard(self):
        if self.cancelled():
            raise Stopped('Cancelled. Finished pictures are safe.')

    def _get(self, url, limit, etag):
        self.guard()
        if self.count.received + limit > RUN_LIMIT:
            raise Stopped('1 GB transfer limit reached. Choose Find missing again to continue.')
        free_space(self.album.index)
        free_space(self.catalog.index.path)
        raw, validator = self.fetch(url, limit, etag)
        self.guard()
        if raw is not None:
            if not 0 < len(raw) <= limit:
                raise ValueError('The response size did not match the request.')
            self.count.received += len(raw)
        return raw, validator

    def _requested(self, target, record, available):
        for role in self.options.roles:
            if not self.options.sources(role):
                continue
            local = any(p.role == role and Path(p.path).is_file() for p in target.personal)
            local |= any(p.role == role and p.source in LOCAL for p in available)
            if self.mode == 'refresh':
                # Explicit refresh may fetch alternatives. User pictures stay first.
                yield role, True
            elif not local:
                check = role + '@all' if self.options.regions else role
                age = self.now - record.checked.get(check, 0)
                cached = [p for p in available if p.role == role and p.source not in LOCAL]
                expected = [p for p in record.pictures if p.role == role and p.source not in LOCAL]
                missing = self.mode == 'missing' or self.options.missing
                if cached:
                    if (self.mode == 'auto' and self.options.days
                            and (age < 0 or age >= self.options.days * 86400)):
                        yield role, True
                    elif (missing and self.options.regions
                          and (check not in record.checked or len(cached) != len(expected))):
                        yield role, False
                elif missing and (self.mode == 'missing' or age < 0 or age >= 86400
                                  or check not in record.checked or expected):
                    yield role, False

    def _role(self, target, role, available, refresh):
        for source in self.options.sources(role):
            assets = self.catalog.lookup(target, role, source, self.options.regions)
            if assets:
                break
        if not assets:
            self.count.unavailable += 1
            return []
        pictures = []
        for asset in assets:
            old = next((p for p in available if p.reference == asset.reference
                        and p.role == role and p.source == asset.source), None)
            intact = old and _verify_local(old)
            # Keep provider order even if only one of several alternatives is missing.
            if intact and (asset.blob or not refresh):
                self.count.unchanged += 1
                pictures.append(old)
                continue
            validator = old.etag if intact else ''
            data, tag = self._get(asset.url, asset.size or MAX_BYTES, validator)
            if data is None:
                if not validator or not _verify_local(old):
                    raise ValueError('The local copy changed during refresh.')
                self.count.unchanged += 1
                pictures.append(old)
                continue
            asset.verify(data)
            new = self.album.download(asset, data, tag)
            if intact and old.path == new.path:
                self.count.unchanged += 1
            pictures.append(new)
        return pictures

    def _one(self, target):
        if not target.key or not target.stem or not any(target.system):
            self.count.skipped += 1
            return
        record = self.album.read(target.key)
        available = self.album.available(record)
        requested = list(self._requested(target, record, available))
        if not requested:
            self.count.skipped += 1
            return
        for role, refresh in requested:
            self.guard()
            pictures = self._role(target, role, available, refresh)
            self.guard()
            checked = {role: self.now}
            if self.options.regions:
                checked[role + '@all'] = self.now
            record = self.album.update(target.key, expected=record, pictures=reversed(pictures),
                                       checked=checked)
            self.count.saved += len({p.path for p in pictures} - {v.path for v in available})
            prior, available = available, self.album.available(record)
            if prior != available:
                self.saved(target.key, available, record.choice)

    def run(self, targets):
        if self.mode == 'auto' and not (self.options.missing or self.options.days):
            return self.count
        self.options.check()
        try:
            return self._run(targets)
        finally:
            self.catalog.clear()

    def _run(self, targets):
        seen = set()
        ordered = sorted(targets, key=lambda t: (t.platform, bucket(title_key(t.title))))
        consecutive = 0
        for target in ordered:
            self.guard()
            if target.key in seen:
                continue
            seen.add(target.key)
            self.count.examined += 1
            self.progress(target.name, self.count)
            try:
                self._one(target)
                consecutive = 0
            except (OSError, ValueError) as exc:
                self.count.errors += 1
                if len(self.failures) < 8:
                    self.failures.append(f'{target.name} — {exc}')
                consecutive += 1
                if consecutive == 3:
                    raise Stopped('Three consecutive artwork errors. Check the source and folder.') from exc
        return self.count
