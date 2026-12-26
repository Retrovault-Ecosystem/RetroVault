"""Offline catalog, edition binding and disposable local import checks."""
from dataclasses import replace
from hashlib import sha256
import json

import pytest

from services.libretro_runtime import desktop_catalog as catalog
from services.libretro_runtime.desktop_link import Cartridge, CoreStatus
from services.emulators.models import DIRECT_PLATFORMS, GAME_GEAR, GENESIS, MASTER_SYSTEM


NES = 'platform.nintendo.nes'
SNES = 'platform.nintendo.snes'


@pytest.mark.parametrize('platform,core,digest,options,viewport,suffix', [
    (NES, 'fceumm', '11813e035cf5b2055025762677a1ce87424856f3784a5dbbdb51e825fa3a6e54', 43, False, '.nes'),
    (SNES, 'snes9x', '18813c58df6cba5e0879f1bcab9a67657efa1e6cf5809b510066358632c8cf4b', 38, True, '.sfc'),
    (GENESIS, 'genesis_plus_gx', '2030675f3cff10cfe3bee81d9412121ed8f32126cf80aa2f507dce21029c9e38', 61, True, '.md'),
    (MASTER_SYSTEM, 'genesis_plus_gx', '2030675f3cff10cfe3bee81d9412121ed8f32126cf80aa2f507dce21029c9e38', 61, True, '.sms'),
    (GAME_GEAR, 'genesis_plus_gx', '2030675f3cff10cfe3bee81d9412121ed8f32126cf80aa2f507dce21029c9e38', 61, True, '.gg'),
])
def test_catalog_carries_verified_options_with_new_edition(platform, core, digest, options, viewport, suffix):
    assert catalog.PLATFORMS == tuple(key for key, label in DIRECT_PLATFORMS)
    pin = catalog.entry(platform)
    assert pin.artifact.filename == core + '_libretro.so'
    assert pin.artifact.sha256 == digest
    cart = Cartridge('a' * 64, suffix, b'local selection')
    template = catalog.template_for(CoreStatus(platform, 'ready', pin), cart)
    assert template.candidate_sha256 == cart.candidate_sha256
    assert template.content_bytes == len(cart.data)
    request = template.request
    assert request.run_id == 'unbound' and request.approved_build == pin
    assert len(request.expected_options) == options and request.allow_viewport_updates is viewport
    assert request.content_path == '/d1/content/cartridge' + suffix
    assert request.content_sha256 == sha256(cart.data).hexdigest()
    assert request.core_path == '/d1/core/' + pin.artifact.filename


def test_refuse_other_console_or_edited_template(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        catalog.entry('platform.sega.32x')
    rows = json.loads(catalog._CATALOG.read_bytes())
    rows[NES]['request']['expected_options'][0][1] = 'test change'
    substitute = tmp_path / 'edited.json'
    substitute.write_text(json.dumps(rows))
    monkeypatch.setattr(catalog, '_CATALOG', substitute)
    with pytest.raises(ValueError, match='template differs'):
        catalog.entry(NES)


def test_cartridge_policy_before_worker():
    pin = catalog.entry(NES)
    cart = Cartridge('a' * 64, '.nes', b'cartridge')
    ready = CoreStatus(NES, 'ready', pin)
    for bad in (replace(cart, suffix='.sfc'), replace(cart, suffix='/host/file.nes'),
                replace(cart, data=b''), replace(cart, candidate_sha256='unknown')):
        with pytest.raises(ValueError):
            catalog.template_for(ready, bad)
    for bad in (replace(ready, state='offered'), replace(ready, state='pending'),
                replace(ready, build=replace(pin, manifest_sha256='f' * 64))):
        with pytest.raises(ValueError):
            catalog.template_for(bad, cart)


@pytest.fixture
def local(tmp_path, monkeypatch):
    root = tmp_path / 'cores'
    root.mkdir(mode=0o700)
    source = tmp_path / 'test-only'
    data = b'no executable code'
    source.write_bytes(data)
    pin = catalog.entry(NES)
    artifact = replace(pin.artifact, size=len(data), sha256=sha256(data).hexdigest())
    monkeypatch.setattr(catalog, 'entry', lambda platform: replace(pin, artifact=artifact))
    return root, source, root / artifact.filename


def test_import_is_explicit_and_exclusive(local):
    root, source, target = local
    with pytest.raises(FileNotFoundError):
        catalog.verified_core(root, NES)
    assert not target.exists()
    assert catalog.install_core(root, NES, source) == target
    assert catalog.verified_core(root, NES) == source.read_bytes()
    with pytest.raises(FileExistsError):
        catalog.install_core(root, NES, source)
    target.write_bytes(b'0' * source.stat().st_size)
    with pytest.raises(ValueError, match='SHA-256'):
        catalog.verified_core(root, NES)


def test_invalid_source_cannot_publish(local):
    root, source, target = local
    alias = source.with_suffix('.alias')
    alias.symlink_to(source)
    with pytest.raises(ValueError):
        catalog.install_core(root, NES, alias)
    source.write_bytes(b'0' * source.stat().st_size)
    with pytest.raises(ValueError, match='SHA-256'):
        catalog.install_core(root, NES, source)
    assert not target.exists() and not list(root.iterdir())


@pytest.mark.parametrize('change', ['source', 'parent', 'new-core'])
def test_explicit_import_preserves_later_selection_or_installation(local, monkeypatch, change):
    root, source, target = local
    actual = catalog.guard.rename

    def replace_at_commit(src_fd, name, dst_fd, dest, flags):
        if dest == target.name:
            if change == 'source':
                before = source.rename(source.with_suffix('.before'))
                source.write_bytes(before.read_bytes())
            else:
                if change == 'parent':
                    root.rename(root.with_suffix('.before'))
                    root.mkdir(mode=0o700)
                target.write_bytes(b'other')
        actual(src_fd, name, dst_fd, dest, flags)

    monkeypatch.setattr(catalog.guard, 'rename', replace_at_commit)
    with pytest.raises((catalog.guard.Changed, FileExistsError)):
        catalog.install_core(root, NES, source)
    if change == 'source':
        assert not target.exists()
    else:
        assert target.read_bytes() == b'other'
    assert not list(root.parent.rglob('*.partial'))


def test_reject_symlinks_and_hardlinks(local):
    root, source, target = local
    target.symlink_to(source)
    with pytest.raises(ValueError):
        catalog.verified_core(root, NES)
    target.unlink()
    target.hardlink_to(source)
    with pytest.raises(ValueError):
        catalog.verified_core(root, NES)
    target.unlink()
    catalog.install_core(root, NES, source)
    alias = root.with_suffix('.alias')
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(OSError):
        catalog.verified_core(alias, NES)

def test_catalog_rechecks_each_snapshot_and_rejects_duplicate_nested_properties(tmp_path, monkeypatch):
    original = catalog._CATALOG.read_bytes()
    scratch = tmp_path/'definitions.json'
    scratch.write_bytes(original)
    monkeypatch.setattr(catalog, '_CATALOG', scratch)
    assert catalog.entry(NES).artifact.filename == 'fceumm_libretro.so'
    for bad, reason in (
        (original.replace(b'"request":', b'"request": null, "request":', 1), 'Duplicate field'),
        (original.replace(b'"platform_id":', b'"platform_id": null, "platform_id":', 1), 'Duplicate field'),
        (b' ' * (catalog._CATALOG_BYTES + 1), 'Oversized'),
        (b'{}', 'Unexpected'),
        (b'[' * 5000, 'Malformed'),
    ):
        assert bad != original
        scratch.write_bytes(bad)
        with pytest.raises(ValueError, match=reason):
            catalog.entry(NES)
    scratch.write_bytes(original)
    assert catalog.entry(NES).artifact.filename == 'fceumm_libretro.so'

