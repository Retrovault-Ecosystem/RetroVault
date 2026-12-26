"""Offline player visibility and choice preservation in a clean application profile."""
import pytest
from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QWidget

from config import ConfigLoader
from services.emulators.models import (
    DIRECT, DIRECT_PLATFORMS, GENESIS, NES, RETROARCH, SNES, SNES9X, UNAVAILABLE,
    managed_platforms, preferred_player, selected_backend,
)
from services.retroarch.discovery import retroarch_executable
from services.settings.service import SettingsService


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    for name in ('HOME', 'XDG_DATA_HOME', 'XDG_DATA_DIRS', 'XDG_CONFIG_HOME',
                 'XDG_CACHE_HOME', 'XDG_STATE_HOME', 'XDG_RUNTIME_DIR', 'PATH'):
        location = tmp_path / name
        location.mkdir(mode=0o700)
        monkeypatch.setenv(name, str(location))
    return tmp_path


def _player(path, data=b'#!/bin/sh\nexit 1\n'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(0o700)
    return str(path)


def test_default_for_all_supported_systems_with_and_without_alternate(profile):
    config = ConfigLoader().load()
    assert preferred_player(config) == DIRECT
    for active in (True, False):
        assert managed_platforms(config, installed=active) == [k for k, _ in DIRECT_PLATFORMS]
    assert selected_backend(config, 'new.unknown', installed=False) == UNAVAILABLE
    assert selected_backend(config, 'new.unknown', installed=True) == RETROARCH


def test_stale_config_or_flatpak_launcher_is_not_an_installation(profile, monkeypatch):
    launcher = profile / 'PATH/retroarch'
    stale = {'retroarch': {'executable': str(launcher)}}
    (profile / 'HOME/.config/retroarch/cores').mkdir(parents=True)
    assert not retroarch_executable(stale)
    launcher.write_text('stale')
    assert not retroarch_executable(stale)
    _player(launcher, b'#!/bin/sh\nexec flatpak run org.libretro.RetroArch "$@"\n')
    assert not retroarch_executable(stale)
    export = profile / 'XDG_DATA_HOME/flatpak/exports/bin/org.libretro.RetroArch'
    monkeypatch.setattr('services.retroarch.discovery._exports', lambda: (export,))
    _player(profile / 'PATH/flatpak')
    assert not retroarch_executable(stale)
    _player(export)
    assert retroarch_executable(stale) == str(launcher)
    launcher.unlink()
    assert retroarch_executable(stale) == str(export)


def test_settings_write_preserves_dormant_choices_and_unrelated_keys(profile):
    route = profile / 'PATH/retroarch'
    _player(route)
    service = SettingsService()
    assert service.has_retroarch
    service.config_writer.update({'paths': {'artwork': {'directory': str(profile / 'art')}}})
    initial = service.config_loader.load()
    use_managed = [k for k in managed_platforms(initial) if k != GENESIS]
    service.save_direct_libretro(use_managed, expected_config=initial)
    saved = ConfigLoader().load()
    assert selected_backend(saved, GENESIS) == RETROARCH
    assert selected_backend(saved, NES) == DIRECT
    route.unlink()
    assert selected_backend(saved, GENESIS) == DIRECT
    hidden = SettingsService()
    assert not hidden.has_retroarch
    with pytest.raises(ValueError, match='no longer installed'):
        hidden.save_direct_libretro([], expected_config=saved, preferred=RETROARCH)
    hidden.save_direct_libretro(managed_platforms(saved), expected_config=saved)
    again = ConfigLoader().load()
    assert GENESIS in again['emulation']['alternate_platforms']
    assert again['paths']['artwork']['directory'] == str(profile / 'art')
    _player(route)
    assert selected_backend(again, GENESIS) == RETROARCH
    assert selected_backend(again, NES) == DIRECT
    service.save_direct_libretro([NES, SNES], expected_config=again, preferred=RETROARCH)
    last = ConfigLoader().load()
    assert preferred_player(last) == RETROARCH
    assert selected_backend(last, GENESIS) == RETROARCH and selected_backend(last, SNES) == DIRECT
    assert selected_backend({'emulation': {'snes_backend': SNES9X}}, SNES, installed=False) == SNES9X


def test_all_app_sections_hide_uninstalled_player_and_expose_catalog(profile, artwork_app):
    import app
    application = artwork_app
    window = app.create_window()
    window.resize(1200, 768)
    window.show()
    try:
        assert not {'RetroArch', 'Overlays', 'Shaders'}.intersection(window.pages.pages)
        settings = window.pages.pages['Settings']
        assert settings.preferred_player is None
        assert 'Catalog' in window.pages.pages
        for name in tuple(window.pages.pages):
            window.pages.show_page(name)
            application.processEvents()
            for widget in window.findChildren(QWidget):
                if not widget.isVisible():
                    continue
                values = [widget.accessibleName(), widget.accessibleDescription(), widget.toolTip()]
                if callable(getattr(widget, 'text', None)):
                    try:
                        values.append(widget.text())
                    except TypeError:
                        pass
                if hasattr(widget, 'itemText'):
                    values.extend(widget.itemText(i) for i in range(widget.count()))
                assert not any('retroarch' in str(value).casefold() for value in values), (name, values)
        assert not ConfigLoader().runtime_file.exists()
    finally:
        window.close()
        window.deleteLater()
        application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        application.processEvents()


def test_settings_offer_optional_installed_player_without_enabling_it(profile, artwork_app):
    import app
    _player(profile / 'PATH/retroarch')
    application = artwork_app
    window = app.create_window()
    try:
        pages = window.pages.pages
        assert {'RetroArch', 'Overlays', 'Shaders'} <= pages.keys()
        picker = pages['Settings'].preferred_player
        assert picker.currentData() == DIRECT and picker.findData(RETROARCH) >= 0
        picker.setCurrentIndex(picker.findData(RETROARCH))
        pages['Settings'].save_direct_button.click()
        assert preferred_player(ConfigLoader().load()) == RETROARCH
        assert selected_backend(ConfigLoader().load(), GENESIS) == RETROARCH
    finally:
        window.close()
        window.deleteLater()
        application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        application.processEvents()
