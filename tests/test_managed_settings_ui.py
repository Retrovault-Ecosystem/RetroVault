"""Offline checks for direct play preferences and explicit core requests."""

import json
from unittest.mock import Mock

import pytest
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

from config import ConfigLoader
from services.emulators.models import DIRECT, DIRECT_PLATFORMS, GENESIS, NES, RETROARCH, SNES, SNES9X, selected_backend
from ui.pages.settings_page import SettingsPage


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    monkeypatch.setenv('HOME', str(tmp_path))
    app = QApplication.instance() or QApplication([])
    defaults = tmp_path / 'defaults.yaml'
    defaults.write_text(json.dumps({'emulation': {'preferred_player': RETROARCH},
                                    'retroarch': {'executable': '/usr/bin/true'}}))
    loader = ConfigLoader(default_file=defaults, runtime_file=tmp_path / 'runtime.json')
    window = SettingsPage(config_loader=loader)
    yield window
    window.close()
    app.processEvents()


def test_no_manager_keeps_explicit_alternate_and_no_downloads(page):
    assert set(page.direct_platforms) == set(dict(DIRECT_PLATFORMS))
    for key, core in [(NES, 'FCEUmm'), (SNES, 'Snes9x')]:
        assert core in page.direct_platforms[key].text()
        assert not page.direct_platforms[key].isChecked()
        assert not page.direct_platforms[key].isEnabled()
        assert 'Unavailable' in page.direct_availability[key].text()
        assert page.core_download_buttons[key].isHidden()
        assert selected_backend(page.config, key) == RETROARCH
    assert not page.config_loader.runtime_file.exists()


def test_disconnected_manager_allows_opt_out_and_preserves_other_platforms(page):
    page.config_loader.runtime_file.write_text(json.dumps({
        'emulation': {'libretro_direct_platforms': [SNES, GENESIS], 'snes_backend': SNES9X},
    }))
    page.config = page.config_loader.load()
    page._populate()
    changed = QSignalSpy(page.managed_backend_changed)
    assert selected_backend(page.config, SNES) == DIRECT
    assert page.direct_platforms[SNES].isChecked() and page.direct_platforms[SNES].isEnabled()
    page.direct_platforms[SNES].click()
    page.save_direct_button.click()
    config = page.config_loader.load()
    assert len(changed) == 1
    assert selected_backend(config, SNES) == SNES9X
    assert config['emulation']['libretro_direct_platforms'] == [GENESIS]
    assert not page.direct_platforms[SNES].isEnabled()


def test_only_explicit_download_and_separate_selection_change(page):
    ready = set()
    provider = Mock(side_effect=lambda key: (key in ready, 'Ready' if key in ready else 'Core missing'))
    offer = Mock(side_effect=lambda key: key == SNES and key not in ready)
    request = Mock(return_value='Requested Snes9x.')
    changed = QSignalSpy(page.managed_backend_changed)
    page.set_managed_libretro_status_provider(provider)
    page.set_managed_core_request_handler(request, offer)
    page.check_direct_button.click()
    assert {call.args[0] for call in provider.call_args_list} == set(dict(DIRECT_PLATFORMS))
    assert 'Core missing' in page.direct_availability[SNES].text()
    assert page.core_download_buttons[NES].isHidden()
    assert not page.core_download_buttons[SNES].isHidden()
    page.core_download_buttons[NES].click()
    request.assert_not_called()
    page.core_download_buttons[SNES].click()
    request.assert_called_once_with(SNES)
    assert page.direct_status.text() == 'Requested Snes9x.'
    assert not page.config_loader.runtime_file.exists()
    assert not page.direct_platforms[SNES].isChecked() and len(changed) == 0
    ready.add(SNES)
    page.check_direct_button.click()
    assert page.core_download_buttons[SNES].isHidden()
    assert page.direct_platforms[SNES].isEnabled()
    page.direct_platforms[SNES].click()
    assert not page.config_loader.runtime_file.exists()
    page.save_direct_button.click()
    assert len(changed) == 1
    assert selected_backend(page.config_loader.load(), SNES) == DIRECT
    assert selected_backend(page.config_loader.load(), NES) == RETROARCH
    page.save_standalone_settings()
    assert len(changed) == 2
    assert 'Turn off Managed Libretro' in page.standalone_status.text()
    assert selected_backend(page.config_loader.load(), SNES) == DIRECT
    request.assert_called_once_with(SNES)


def test_deferred_or_failed_core_offer_never_triggers_automatic_download(page):
    request = Mock(side_effect=OSError('offline'))
    offer = Mock(return_value=True)
    page.set_managed_libretro_status_provider(lambda _: (False, 'Missing'))
    page.set_managed_core_request_handler(request, offer)
    offer.return_value = False
    page.core_download_buttons[NES].click()
    request.assert_not_called()
    assert 'no longer offered' in page.direct_status.text()
    offer.return_value = True
    page.check_direct_button.click()
    page.core_download_buttons[NES].click()
    page.check_direct_button.click()
    assert 'offline' in page.direct_status.text()
    request.assert_called_once_with(NES)
    assert not page.config_loader.runtime_file.exists()


def test_recheck_before_new_opt_in_and_failed_write_do_not_announce_change(page, monkeypatch):
    provider = Mock(return_value=(True, 'Available'))
    page.set_managed_libretro_status_provider(provider)
    changed = QSignalSpy(page.managed_backend_changed)
    page.direct_platforms[NES].click()
    provider.side_effect = OSError('manager stopped')
    page.save_direct_button.click()
    assert 'Selection not saved' in page.direct_status.text()
    assert 'manager stopped' in page.direct_availability[NES].text()
    assert len(changed) == 0 and not page.config_loader.runtime_file.exists()
    provider.side_effect = None
    monkeypatch.setattr(page.settings_service, 'save_direct_libretro', Mock(side_effect=OSError('disk full')))
    page.save_direct_button.click()
    assert 'disk full' in page.direct_status.text()
    assert len(changed) == 0 and not page.config_loader.runtime_file.exists()
