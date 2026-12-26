"""Desktop composition and the opt-in boundary. No native game code."""
import json
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QApplication

import app
from config import ConfigLoader
from services.emulators import trial_runtime
from services.emulators.models import DIRECT, NES, RETROARCH, SNES, SNES9X, selected_backend


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    for key in ('HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME'):
        monkeypatch.setenv(key, str(tmp_path / key))
    monkeypatch.setattr(ConfigLoader, 'desktop_trial', False)
    loader = ConfigLoader()
    loader.runtime_file.parent.mkdir(parents=True)
    loader.runtime_file.write_text(json.dumps({
        'library': {'sources': []}, 'emulation': {'preferred_player': RETROARCH, 'snes_backend': SNES9X},
        'retroarch': {'executable': '/usr/bin/true'},
        'extension': {'unrelated': 42},
    }))
    trial = loader.runtime_file.with_name('desktop-trial-consoles.json')
    trial.write_text(json.dumps({'emulation': {'libretro_direct_platforms': [NES, SNES]}}))
    return loader, trial


def test_regular_window_shares_local_player_but_not_trial_preferences(profile, monkeypatch, tmp_path):
    loader, trial = profile
    original, switches = loader.runtime_file.read_bytes(), trial.read_bytes()
    qt = QApplication.instance() or QApplication([])
    monkeypatch.setattr(trial_runtime, 'environment', lambda: {})
    verify = Mock(return_value=b'checked')
    monkeypatch.setattr(trial_runtime, 'verified_core', verify)
    monkeypatch.setattr(trial_runtime, 'Sandbox', Mock(side_effect=AssertionError('unexpected launch')))
    window = app.create_window()
    try:
        runtime = window.emulator_session.direct._runtime
        assert isinstance(runtime, trial_runtime.TrialRuntime)
        assert runtime.root == tmp_path / 'XDG_DATA_HOME/retrovault/libretro'
        assert not runtime.root.exists()
        assert 'Desktop Trial' not in window.windowTitle()
        settings = window.pages.pages['Settings']
        assert all(not box.isChecked() for box in settings.direct_platforms.values())
        assert all(btn.isHidden() for btn in settings.core_download_buttons.values())
        assert loader.runtime_file.read_bytes() == original
        assert selected_backend(loader.load(), NES) == RETROARCH
        assert selected_backend(loader.load(), SNES) == SNES9X
        for platform in (NES, SNES):
            settings.direct_platforms[platform].click()
        settings.save_direct_button.click()
        assert all(selected_backend(loader.load(), key) == DIRECT for key in (NES, SNES))
        verify.side_effect = FileNotFoundError('missing')
        settings.check_direct_button.click()
        for platform, box in settings.direct_platforms.items():
            if platform not in (NES, SNES):
                assert not box.isEnabled() and not box.isChecked()
                continue
            assert box.isEnabled()
            box.click()
        settings.save_direct_button.click()
        assert selected_backend(loader.load(), NES) == RETROARCH
        assert selected_backend(loader.load(), SNES) == SNES9X
        expected = json.loads(original)
        expected['emulation']['libretro_direct_platforms'] = []
        assert json.loads(loader.runtime_file.read_bytes()) == expected
        assert trial.read_bytes() == switches
        assert not runtime.root.exists()
    finally:
        window.close()
        window.deleteLater()
        qt.processEvents()


def test_explicit_manager_is_preserved_and_trial_refuses_conflict(monkeypatch):
    constructor = Mock()
    monkeypatch.setattr(app, 'MainWindow', constructor)
    manager = object()
    app.create_window(managed_libretro=manager)
    constructor.assert_called_once_with(managed_libretro=manager)
    with pytest.raises(ValueError, match='one managed'):
        app.create_window(managed_libretro=manager, desktop_trial=True)
    constructor.assert_called_once()


@pytest.mark.parametrize('trial', [False, True])
def test_startup_sets_profile_before_reading_any_settings(profile, monkeypatch, trial):
    loader, _ = profile
    monkeypatch.setattr(ConfigLoader, 'desktop_trial', not trial)
    monkeypatch.setattr(app, 'QApplication', Mock())
    monkeypatch.setattr(app, 'apply_theme', Mock())
    window = Mock()
    monkeypatch.setattr(app, 'MainWindow', window)
    real_check = app.check_startup

    def check():
        assert (loader.direct_selection_file is not None) == trial
        return real_check()

    monkeypatch.setattr(app, 'check_startup', check)
    with pytest.raises(SystemExit):
        app.main(desktop_trial=trial)
    app.QApplication.return_value.setDesktopFileName.assert_called_once_with(
        'retrovault-trial' if trial else 'retrovault')
    assert isinstance(window.call_args.kwargs['managed_libretro'], trial_runtime.TrialRuntime)
    assert window.return_value.setWindowTitle.called == trial
