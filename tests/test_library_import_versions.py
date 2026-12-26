"""Review before importing, using local placeholders and isolated user data."""
import os
from pathlib import Path
from time import monotonic
from unittest.mock import Mock

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog

from config import ConfigLoader, ConfigWriter
from controllers.game_launch_controller import GameLaunchController
from controllers.library_controller import LibraryController
from services.library.discovery import DiscoveryControl, DiscoveryCancelled
from services.library.rom_tags import describe_rom
from services.retroarch.archive_runtime import ArchiveRuntime
from ui.library.discovery_jobs import DiscoveryJobs


GOOD = 'Sky Patrol (USA) (En) [!].nes'
BETA = 'Sky Patrol (Europe) (En,De) (Beta 2).nes'
MOD = 'Sky Patrol (Japan) [h1] [T+Eng1.2_Group].nes'


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def folder(tmp_path, monkeypatch):
    for key in ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME', 'XDG_STATE_HOME'):
        monkeypatch.setenv(key, str(tmp_path / key))
    root = tmp_path / 'games'
    root.mkdir()
    ConfigWriter().update({'library': {'sources': []}, 'other': {'keep': True},
                           'paths': {'artwork': {'directory': str(tmp_path / 'pictures')}}})
    return root


def populate(folder, *names):
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())


def config_files():
    root = Path(os.environ['XDG_CONFIG_HOME'])
    return {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}


def prepare(controller, folder, choose):
    return controller.prepare_discovery(
        controller.discovery_request('import', str(folder)), DiscoveryControl(choose_import=choose))


def wait(app, check):
    until = monotonic() + 5
    while not check() and monotonic() < until:
        QTest.qWait(5)
    assert check()


def test_explicit_labels_and_unknowns():
    tags = describe_rom(GOOD)
    assert tags.title == 'Sky Patrol'
    assert tags.regions == ('USA',)
    assert tags.languages == ('EN',)
    assert tags.quality == 'Verified Good Dump'
    assert tags.kinds == ('Standard',)
    assert describe_rom('Run (U).nes').languages == ()
    assert describe_rom('Run (English).nes').regions == ()
    assert describe_rom('Run (En).nes').quality == 'Unknown'
    assert describe_rom('Run (World).nes').regions == ('World',)
    assert describe_rom('Run (U) (M5).nes').languages == ('5 languages',)
    assert describe_rom('Run (UE) (Fr,En,De).nes').regions == ('USA', 'Europe')
    assert describe_rom('Run (USA, Europe) (En,Fr,De).nes').languages == ('EN', 'FR', 'DE')
    assert describe_rom('Dr. Beta & Mr. Hack.nes').kinds == ('Standard',)


@pytest.mark.parametrize('suffix,kind,detail', [
    ('[h1]', 'Fan mods', 'Hack 1'), ('(Mod)', 'Fan mods', 'Mod'),
    ('(Fan Mod)', 'Fan mods', 'Fan Mod'), ('(Hack)', 'Fan mods', 'Hack'),
    ('(Unl)', 'Unofficial', 'Unlicensed'), ('[p2]', 'Unofficial', 'Pirate 2'),
    ('(Homebrew)', 'Unofficial', 'Homebrew'), ('(Unofficial)', 'Unofficial', 'Unofficial'),
    ('(Rev A)', 'Revisions', 'Rev A'), ('(v1.3)', 'Revisions', 'v1.3'),
    ('(Proto 2)', 'Pre-releases', 'Prototype 2'), ('(Beta 1)', 'Pre-releases', 'Beta 1'),
    ('(Demo)', 'Pre-releases', 'Demo'), ('(Sample)', 'Pre-releases', 'Sample'),
    ('(Special Edition)', 'Special editions', 'Special Edition'),
    ("(Collector's Edition)", 'Special editions', "Collector's Edition"),
    ('(Limited Edition)', 'Special editions', 'Limited Edition'),
    ('[a1]', 'Alternates', 'Alternate 1'), ('[T+Eng1.2]', 'Translations', 'Translation · EN'),
    ('[T-Fre]', 'Translations', 'Translation · FR'), ('(Fan Translation)', 'Translations', 'Translation'),
    ('(Translation Spanish)', 'Translations', 'Translation · ES'),
    ('(Unknown label)', 'Other tags', 'Unknown label'),
])
def test_release_labels(suffix, kind, detail):
    row = describe_rom(f'Story {suffix}.sfc')
    assert row.kinds == (kind,)
    assert row.details == (detail,)
    assert row.needs_review


@pytest.mark.parametrize('tag,grade', [
    ('[b1]', 'Bad Dump'), ('[o2]', 'Overdump'), ('[u]', 'Underdump'),
    ('[b][!]', 'Conflicting tags'), ('[!][!]', 'Verified Good Dump'),
    ('[BIOS]', 'Unknown'), ('[beta]', 'Unknown'), ('[a2]', 'Unknown'),
])
def test_independent_dump_tags(tag, grade):
    assert describe_rom(f'Flight (USA) {tag}.nes').quality == grade


def test_many_tags_do_not_mask_each_other():
    tags = describe_rom('Run (J) (En,Fr) (Rev 2) [h1] [T+Eng] (Beta 2) (Unl) [b].nes')
    assert tags.regions == ('Japan',)
    assert tags.languages == ('EN', 'FR')
    assert tags.quality == 'Bad Dump'
    assert tags.kinds == ('Revisions', 'Fan mods', 'Translations', 'Pre-releases', 'Unofficial')


def test_ambiguous_abbreviations_are_context_specific():
    assert describe_rom('Orbit (EU).nes').regions == ('Europe',)
    assert describe_rom('Orbit (Europe) (En,Eu).nes').languages == ('EN', 'EU')
    assert describe_rom('Orbit (USA) (En-US,Es-MX,Pt-BR).nes').languages == ('EN-US', 'ES-MX', 'PT-BR')
    assert describe_rom('Orbit (Revival).nes').kinds == ('Other tags',)
    assert describe_rom('Orbit (PRG0).nes').kinds == ('Revisions',)
    assert describe_rom('Orbit (USA) [S].gb').details == ('Super Game Boy',)
    assert describe_rom('Orbit (S).gb').regions == ('Spain',)
    assert describe_rom('Orbit (NP).sfc').details == ('Nintendo Power',)
    assert describe_rom('Orbit [hM].nes').kinds == ('Fan mods',)
    assert describe_rom('Orbit (J) [x].gen').quality == 'Bad Checksum'
    assert describe_rom('Orbit (W).nes').needs_review


def test_delimited_release_labels_leave_ordinary_subtitles_intact():
    assert describe_rom('Orbit - Beta Blast.nes').kinds == ('Standard',)
    assert describe_rom('Orbit - Fan Mod (USA).nes').kinds == ('Fan mods',)
    assert describe_rom('Orbit - Beta 2.nes').details == ('Beta 2',)
    assert describe_rom('Orbit (USA) – Unlicensed.sfc').kinds == ('Unofficial',)
    assert describe_rom('Orbit - Deluxe Edition [!].sfc').title == 'Orbit'
    assert describe_rom('Orbit - Rev A.nes').kinds == ('Revisions',)
    assert describe_rom('Orbit ().nes').title == 'Orbit ()'


def test_language_filter_matches_locales_and_keeps_exact_codes(app, folder):
    from ui.library.widgets.import_versions import ImportVersions
    populate(folder, 'Orbit (En-US,En-GB).nes', 'Orbit (En).nes', 'Orbit (Ja).nes')

    def choose(batch):
        dialog = ImportVersions(batch)
        try:
            languages = dialog.filters[1]
            assert dialog.model.counts[1]['EN'] == 2
            languages.options['EN'].trigger()
            assert dialog.model.rowCount() == 2
            languages.reset()
            languages.options['EN-GB'].trigger()
            assert dialog.model.rowCount() == 1
            assert dialog.model.index(0, 3).data() == 'EN-US, EN-GB'
            return dialog.selected_indices()
        finally:
            dialog.deleteLater()
    result = prepare(LibraryController(load_on_start=False), folder, choose)
    assert len(result.physical) == 1


@pytest.mark.parametrize('files,review', [
    (['Original.nes'], False), (['Plain (USA).nes', 'Other.nes'], False),
    (['One.sfc', 'Two.sfc'], False), (['A/B.nes', 'C/B.nes'], True),
    (['A (USA).nes', 'B (Japan).nes'], True), (['One (Japan, USA).nes'], True),
    (['One (USA) (En,Fr).nes'], True), (['Plain (Proto).nes'], True),
    (['Plain (Unl).nes'], True), (['One [o1].sfc'], True), (['One (Hack).nes'], True),
    (['One (Special Edition).nes'], True), (['One [!].nes'], True),
    (['A/One.nes', 'B/One.sfc'], False),
])
def test_review_trigger(folder, files, review):
    populate(folder, *files)
    controller = LibraryController(load_on_start=False)
    chooser = Mock(side_effect=lambda batch: frozenset(range(len(batch.rows))))
    result = prepare(controller, folder, chooser)
    assert chooser.call_count == int(review)
    assert len(result.physical) == len(files)
    assert not controller.get_games()


@pytest.mark.parametrize('answer', [None, frozenset(), frozenset({-1}), frozenset({True}),
                                    frozenset({5}), frozenset({'Sky Patrol'})])
def test_no_publication_on_cancel_or_invalid_selection(folder, answer):
    populate(folder, GOOD, BETA)
    before = config_files()
    controller = LibraryController(load_on_start=False)
    with pytest.raises(DiscoveryCancelled if not answer else ValueError):
        prepare(controller, folder, lambda batch: answer)
    assert config_files() == before
    assert controller.get_games() == []


def test_cancel_or_stale_file_while_open(folder):
    populate(folder, GOOD, MOD)
    controller = LibraryController(load_on_start=False)
    before = config_files()

    def replace(batch):
        (folder / GOOD).write_bytes(b'changed instead')
        return frozenset({0})

    with pytest.raises(ValueError, match='changed'):
        prepare(controller, folder, replace)
    assert config_files() == before


def test_after_answer_replacement_aborts_before_publication(folder, monkeypatch):
    from services.artwork.service import ArtworkService
    populate(folder, GOOD)
    controller = LibraryController(load_on_start=False)
    before = config_files()

    def change_after_hash(self, game):
        Path(game.rom).write_bytes(b'replaced after hashing')
        return 'unused'

    monkeypatch.setattr(ArtworkService, 'get_artwork', change_after_hash)
    with pytest.raises(ValueError, match='changed'):
        prepare(controller, folder, lambda batch: frozenset({0}))
    assert config_files() == before
    assert not controller.get_games()


def test_selection_precedes_identities_and_artwork_and_survives_refresh(folder, monkeypatch):
    from services.artwork.service import ArtworkService
    populate(folder, GOOD, BETA, MOD, 'Extras/Second (Japan) (Ja).sfc')
    controller = LibraryController(load_on_start=False)
    art = []
    monkeypatch.setattr(ArtworkService, 'get_artwork', lambda self, g: art.append(g.rom) or 'local')
    choices = []

    def pick(batch):
        choices.append(batch)
        assert not art
        return frozenset(i for i, row in enumerate(batch.rows) if row.relative == GOOD)

    before = config_files()
    result = prepare(controller, folder, pick)
    assert config_files() == before
    assert len(choices[0].rows) == 4
    assert result.import_decision.selected == 1
    assert art == [str(folder / GOOD)]
    assert set(result.registry_data['legacy_paths']) == {str(folder / GOOD)}
    assert len(result.discovered.games) == 1
    assert result.discovered.discovered_count == 4
    controller.publish_discovery(result)
    game, = controller.get_games()
    controller.set_favorite(game, True)
    assert game.rom == str(folder / GOOD)
    assert ConfigLoader().load()['other'] == {'keep': True}
    for kind in ('refresh', 'startup'):
        again = LibraryController(load_on_start=False)
        control = DiscoveryControl(choose_import=lambda batch: pytest.fail('prompted on rescan'))
        refreshed = again.prepare_discovery(again.discovery_request(kind), control)
        again.publish_discovery(refreshed)
        kept, = again.get_games()
        assert kept.favorite and kept.local_file_id == game.local_file_id
        assert [g.rom for g in refreshed.physical] == [game.rom]
    assert [g.rom for g in LibraryController().get_games()] == [game.rom]
    external = LibraryController()
    assert [g.rom for g in external.bulk_import(folder)['games']] == [game.rom]

    def reconsider(batch):
        assert batch.existing == 1 and len(batch.rows) == 3
        assert not any(r.checked for r in batch.rows)
        return frozenset(i for i, row in enumerate(batch.rows) if row.relative == BETA)

    controller.publish_discovery(prepare(controller, folder, reconsider))
    family, = controller.get_games()
    assert {Path(v['rom']).name for v in family.variants} == {BETA, GOOD}
    assert family.favorite
    assert (folder / MOD).read_bytes() == MOD.encode()
    source, = ConfigLoader().load()['library']['sources']
    assert source['rom_choices'] == {MOD: [], 'Extras/Second (Japan) (Ja).sfc': []}
    assert len(LibraryController().library._physical_games) == 2


def test_overlapping_game_folders_and_identical_basenames(folder):
    populate(folder, 'first/' + GOOD, 'other/' + GOOD)
    controller = LibraryController(load_on_start=False)
    selection = prepare(controller, folder, lambda batch: frozenset(
        i for i, row in enumerate(batch.rows) if row.relative.startswith('other/')))
    controller.publish_discovery(selection)
    assert [g.rom for g in LibraryController().get_games()] == [str(folder / 'other' / GOOD)]
    # Deliberately recover one file through a nested source. Its parent must agree.
    controller.publish_discovery(prepare(controller, folder / 'first', lambda batch: frozenset({0})))
    refreshed = LibraryController()
    assert {g.rom for g in refreshed.library._physical_games} == {str(folder / p / GOOD) for p in ('other', 'first')}
    assert all('rom_choices' not in s for s in ConfigLoader().load()['library']['sources'])


def test_nested_folder_retains_skips_after_parent_is_disabled(folder):
    from services.library.import_sources import ImportSourceStore
    nested = folder / 'first'
    populate(folder, GOOD)
    populate(nested, BETA)
    controller = LibraryController(load_on_start=False)
    controller.publish_discovery(prepare(controller, folder, lambda batch: frozenset(
        i for i, row in enumerate(batch.rows) if row.relative == GOOD)))
    populate(nested, MOD)
    controller.publish_discovery(prepare(controller, nested, lambda batch: frozenset(
        i for i, row in enumerate(batch.rows) if row.relative == MOD)))
    store = ImportSourceStore()
    parent, child = store.sources()
    assert child['rom_choices'] == {BETA: []}
    store.set_source_enabled(parent['id'], False)
    assert [g.rom for g in LibraryController().library._physical_games] == [str(nested / MOD)]


def test_changed_settings_cannot_publish_or_reintroduce_skipped_files(folder):
    populate(folder, GOOD, BETA)
    controller = LibraryController(load_on_start=False)
    result = prepare(controller, folder, lambda batch: frozenset({1}))
    source = dict(id='different', name='Old', type='local', path=str(folder), enabled=True)
    ConfigWriter().update({'library': {'sources': [source]}})
    before = config_files()
    with pytest.raises(ValueError, match='changed'):
        controller.publish_discovery(result)
    assert config_files() == before


def test_archive_members_are_independent_and_rechecked_in_both_players(folder, monkeypatch):
    populate(folder, 'Collection.7z')
    controller = LibraryController(load_on_start=False)
    members = [GOOD, 'alt/' + BETA, 'extras/' + MOD]
    lookup = Mock(side_effect=lambda *args, **kwargs: members[:])
    monkeypatch.setattr(ArchiveRuntime, 'playable_members', lookup)
    monkeypatch.setattr(ArchiveRuntime, 'resolve', lambda *a, **kw: pytest.fail('extracted during import'))
    path = str(folder / 'Collection.7z')

    def choose(batch):
        assert all(row.relative == 'Collection.7z' for row in batch.rows)
        assert [row.member for row in batch.rows] == members
        return frozenset({1})

    controller.publish_discovery(prepare(controller, folder, choose))
    assert lookup.call_count == 1
    assert len(controller.get_games()) == 1
    cfg = ConfigLoader().load()
    assert cfg['library']['sources'][0]['rom_choices'] == {'Collection.7z': [members[1]]}
    assert len(LibraryController().get_games()) == 1
    assert lookup.call_count == 1  # Unchanged archive and same choices on startup.
    launcher = GameLaunchController()
    launcher._select_archive_member = Mock(return_value=members[1])
    pick = launcher._archive_chooser(path, cfg)
    assert pick(path, members=members) == members[1]  # Managed Libretro supplies the live list.
    launcher._select_archive_member.assert_called_once_with(path, members=(members[1],))
    assert pick(path) == members[1]  # RetroArch uses ArchiveRuntime.
    assert lookup.call_count == 2  # RetroArch re-lists at Play time.
    with pytest.raises(ValueError, match='No imported'):
        pick(path, members=[GOOD])
    launcher._select_archive_member.return_value = GOOD
    with pytest.raises(ValueError, match='imported game'):
        pick(path, members=members)
    launcher._select_archive_member.return_value = None
    assert pick(path, members=members) is None

    def reconsider(batch):
        assert batch.existing == 1
        assert [r.member for r in batch.rows] == [GOOD, members[2]]
        return frozenset({0})

    result = prepare(controller, folder, reconsider)
    controller.publish_discovery(result)
    rules = ConfigLoader().load()['library']['sources'][0]['rom_choices']
    assert set(rules['Collection.7z']) == {GOOD, members[1]}
    members[:] = [members[2]]
    (folder / 'Collection.7z').write_bytes(b'changed archive')
    assert not LibraryController().get_games()


def test_filtered_cache_cannot_broaden_a_selection_or_replace_the_original_choice(folder):
    from services.library.archive_scan_cache import ArchiveScanCache
    path = folder / 'Sky.7z'
    path.write_bytes(b'original archive')
    cache = ArchiveScanCache()
    runtime = ArchiveRuntime()
    runtime.playable_members = Mock(return_value=[GOOD, BETA, MOD])
    cache.inspect_members(path, runtime, None)
    cache.remember_choice(path, (BETA,), BETA)
    assert cache.preferred_member(path, runtime) == GOOD
    assert cache.chosen_member(path, runtime, (BETA,), None) == BETA
    assert runtime.playable_members.call_count == 1
    cache.entries[str(path)]['import_choice']['preferred'] = GOOD
    assert cache.chosen_member(path, runtime, (BETA,), None) == BETA
    assert cache.chosen_member(path, runtime, (MOD,), None) == MOD
    assert runtime.playable_members.call_count == 3
    path.write_bytes(b'changed contents')
    runtime.playable_members.return_value = [GOOD]
    assert cache.chosen_member(path, runtime, (MOD,), None) is None
    assert runtime.playable_members.call_count == 4


def test_archive_choice_can_change_the_identified_system(folder, monkeypatch):
    populate(folder, 'Box.7z')
    members = ['Box.nes', 'Other (Europe).sfc']
    monkeypatch.setattr(ArchiveRuntime, 'playable_members', lambda *a, **kw: members)
    controller = LibraryController(load_on_start=False)
    def choose(batch):
        assert [row.platform for row in batch.rows] == ['Nintendo Entertainment System', 'Super Nintendo']
        return frozenset({1})

    prepared = prepare(controller, folder, choose)
    assert prepared.physical[0].platform == 'Super Nintendo'
    controller.publish_discovery(prepared)
    assert LibraryController().get_games()[0].platform == 'Super Nintendo'


@pytest.mark.parametrize('choices', [
    {'../file.nes': []}, {'/abs.nes': []}, {'d//x.nes': []}, {'x': True},
    {'file.sfc': ['game.sfc']}, {'box.7z': ['../unsafe.nes']},
    {'box.7z': ['file.nes', 'file.nes']}, {'box.7z': ['bad.txt']},
])
def test_invalid_choices_do_not_corrupt_settings(folder, choices):
    source = dict(id='src', name='Games', enabled=True, path=str(folder), type='local', rom_choices=choices)
    before = config_files()
    with pytest.raises(ValueError, match='choices'):
        ConfigWriter().update({'library': {'sources': [source]}})
    assert config_files() == before


@pytest.mark.parametrize('exit_mode', ['cancel', 'close', 'supersede', 'shutdown'])
def test_pending_review_keeps_library_unchanged(app, folder, exit_mode):
    populate(folder, GOOD, BETA)
    jobs = DiscoveryJobs(LibraryController(load_on_start=False))
    events = []
    jobs.published.connect(events.append)
    before = config_files()
    jobs.request('import', str(folder))
    wait(app, lambda: jobs.review_dialog is not None)
    assert jobs.busy and not jobs.committing
    assert before == config_files()
    if exit_mode == 'cancel':
        jobs.review_dialog.cancel.click()
    elif exit_mode == 'close':
        QTest.keyClick(jobs.review_dialog, Qt.Key.Key_Escape)
    elif exit_mode == 'supersede':
        jobs.request('refresh')
    else:
        assert not jobs.shutdown()
    wait(app, lambda: not jobs.busy)
    assert jobs.review_dialog is None and not jobs.controller.get_games()
    if exit_mode == 'supersede':
        assert len(events) == 1 and events[0]['discovered'] is None
        assert not ConfigLoader().load()['library']['sources']
    else:
        assert not events and before == config_files()


@pytest.mark.parametrize('stage', ['ImportVersions', 'ImportVersions.open', 'ImportVersions.selected_indices'])
def test_review_creation_failure_wakes_worker_without_import(app, folder, monkeypatch, stage):
    populate(folder, GOOD, MOD)
    jobs = DiscoveryJobs(LibraryController(load_on_start=False))
    failures = []
    jobs.failed.connect(failures.append)
    before = config_files()
    failure = Mock(side_effect=ValueError('dialog unavailable'))
    if not stage.endswith('selected_indices'):
        monkeypatch.setattr('ui.library.discovery_jobs.' + stage, failure)
    jobs.request('import', str(folder))
    if stage.endswith('selected_indices'):
        wait(app, lambda: jobs.review_dialog is not None)
        monkeypatch.setattr(jobs.review_dialog, 'selected_indices', failure)
        jobs.review_dialog.accept()
    wait(app, lambda: not jobs.busy)
    assert jobs.review_dialog is None
    assert len(failures) == 1 and 'dialog unavailable' in failures[0]
    assert before == config_files() and not jobs.controller.get_games()


def test_real_add_games_dialog_filters_and_commits_exact_checked_results(app, folder, monkeypatch):
    import ui.main_window as main
    bundle = folder.parent / 'empty.json'
    bundle.write_text('{"nodes":{},"edges":{}}')
    monkeypatch.setattr(main, 'RVDB_BUNDLE', bundle)
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *args: str(folder))
    populate(folder, GOOD, BETA, MOD, 'Orbit (USA, Europe) (En,Fr) [!].sfc',
             'Bouncer (Japan) (Unl) [b1].nes', 'Untitled (Special Edition).nes')
    window = main.MainWindow()
    jobs = window.discovery_jobs
    try:
        window.show()
        page = window.pages.pages['Library']
        page.toolbar.bulk_import_button.click()
        wait(app, lambda: jobs.review_dialog is not None)
        review = jobs.review_dialog
        assert review.isVisible() and review.isModal()
        assert not jobs.controller.get_games()
        assert review.model.rowCount() == 6
        assert not review.clear.isEnabled()
        assert len(review.selected_indices()) == 6
        review.resize(710, 480)
        app.processEvents()
        assert review.table.columnWidth(1) > 150
        region, language, quality, kind, system = review.filters
        assert set(kind.options) == {'Standard', 'Translations', 'Fan mods', 'Pre-releases',
                                    'Special editions', 'Unofficial'}
        region.options['USA'].trigger()
        assert review.model.rowCount() == 2
        region.options['Japan'].trigger()
        assert review.model.rowCount() == 4
        language.options['EN'].trigger()
        assert review.model.rowCount() == 3
        quality.options['Verified Good Dump'].trigger()
        assert review.model.rowCount() == 2
        kind.options['Fan mods'].trigger()
        assert review.empty.isVisible() and not review.confirm.isEnabled()
        review.clear.click()
        assert review.model.rowCount() == 6
        review.search.setText('sky english')
        assert review.model.rowCount() == 3
        review.uncheck_all.click()
        assert not review.confirm.isEnabled()
        review.check_all.click()
        assert len(review.selected_indices()) == 3
        review.search.clear()
        region.options['USA'].trigger()
        language.options['EN'].trigger()
        quality.options['Verified Good Dump'].trigger()
        system.options['Nintendo Entertainment System'].trigger()
        assert review.model.rowCount() == 1
        assert [review.model.index(0, col).data() for col in range(1, 6)] == [
            'Sky Patrol', 'USA', 'EN', 'Verified Good Dump', 'Standard']
        review.table.setFocus()
        QTest.keyClick(review.table, Qt.Key.Key_Space)
        assert not review.confirm.isEnabled()
        QTest.keyClick(review.table, Qt.Key.Key_Space)
        assert len(review.selected_indices()) == 1
        review.confirm.click()
        wait(app, lambda: not jobs.busy)
        assert [game.rom for game in page.all_games] == [str(folder / GOOD)]
        assert [game.rom for game in LibraryController().get_games()] == [str(folder / GOOD)]
        assert len(ConfigLoader().load()['library']['sources'][0]['rom_choices']) == 5
    finally:
        window.close()
        wait(app, lambda: not jobs.busy)
        window.close()
        window.deleteLater()
        app.processEvents()
