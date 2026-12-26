"""Shared Qt application for artwork checks and an explicit alternate-player profile."""
import json
import pytest


@pytest.fixture(scope='session')
def artwork_app():
    # The application owns live Qt widgets and pending deletes. Close individual
    # windows between checks without destroying and recreating the process app.
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(['artwork-check', '-platform', 'offscreen'])


@pytest.fixture
def retroarch_profile(tmp_path, monkeypatch):
    root = tmp_path / 'alternate-profile'
    monkeypatch.setenv('XDG_CONFIG_HOME', str(root))
    directory = root / 'retrovault'
    directory.mkdir(parents=True)
    (directory / 'runtime.json').write_text(json.dumps({
        'retroarch': {'executable': '/usr/bin/true'},
        'emulation': {'preferred_player': 'retroarch'},
    }))
