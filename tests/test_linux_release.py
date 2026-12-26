"""Release artifacts must be deterministic and reject untrusted archive paths."""
import hashlib
import io
import tarfile
import pytest
from scripts.linux_release import make_archive, read_archive


def test_managed_sources_are_explicit_complete_and_unlinked(tmp_path, monkeypatch):
    import scripts.linux_release as release
    from services.libretro_runtime.desktop_sandbox import _MODULES

    required = {'services/emulators/trial_runtime.py', 'services/emulators/desktop_player.py',
                'services/emulators/core_source.py',
                'services/emulators/core_manager.py', 'ui/pages/core_manager.py',
                'services/libretro_runtime/cartridge_formats.py',
                'services/libretro_runtime/desktop_catalog.json',
                *(f'services/libretro_runtime/{module}.py' for module in _MODULES)}
    assert required <= release.MANAGED_SOURCES
    for name in release.MANAGED_SOURCES | {'app.py', 'services/emulators/other.py',
                                           'services/libretro_runtime/unapproved.so'}:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    monkeypatch.setattr(release.subprocess, 'check_output', lambda *a, **kw: b'app.py\0')
    files, additions = release._application_files(tmp_path)
    assert additions == sorted(release.MANAGED_SOURCES)
    assert files == {name: name.encode() for name in release.MANAGED_SOURCES | {'app.py'}}
    catalog = tmp_path / 'services/libretro_runtime/desktop_catalog.json'
    catalog.unlink()
    with pytest.raises(ValueError, match='desktop_catalog'):
        release._application_files(tmp_path)
    catalog.symlink_to(tmp_path / 'app.py')
    with pytest.raises(ValueError, match='desktop_catalog'):
        release._application_files(tmp_path)


def test_regular_and_trial_package_all_gui_imports_without_private_files(tmp_path, monkeypatch):
    import scripts.linux_release as release
    import scripts.install_desktop_trial as trial

    gui = {'services/media_paks.py', 'ui/pages/media_paks.py', 'ui/widgets/media_preview.py',
           'services/emulators/on_demand.py', 'services/emulators/core_source.py',
           'services/retroarch/core_download.py',
           'ui/widgets/core_download.py',
           'services/emulators/core_manager.py', 'ui/pages/core_manager.py',
           'ui/widgets/browser_filter.py', 'ui/widgets/frame_download.py', 'ui/themes/chevron.svg',
           'services/emulators/play_setup.py', 'ui/widgets/play_setup.py', 'ui/library/quick_find.py',
           'services/library/rom_tags.py', 'services/library/import_review.py',
           'services/library/import_files.py', 'services/library/system_files.py',
           'services/library/media_formats.py', 'services/library/media_sets.py',
           'services/emulators/disk_player.py', 'services/library/disk_archives.py',
           'services/library/arcade_files.json.gz',
           'ui/library/widgets/import_versions.py',
           'ui/library/widgets/disk_setup.py',
           'services/artwork/catalog.py', 'services/artwork/collection.py',
           'services/artwork/download.py', 'services/artwork/shelf.py',
           'services/media_catalog.py', 'ui/library/artwork_jobs.py',
           'services/artwork/provider_index.py', 'services/artwork/provider_types.py',
           'services/artwork/source_pass.py', 'services/media_sources.py',
           'services/media_borders.py', 'services/member_packs.py', 'ui/pages/media_sources.py',
           'services/presentation/system_bezels.py',
           'retrovault/shaders/retrovault/system-bezels/Classic.slang',
           'retrovault/neo-geo/classic/RetroVault_Neo_Geo_Classic.png',
           'retrovault/neo-geo/classic/RetroVault_Neo_Geo_Classic.slangp',
           'retrovault/arcade/classic/RetroVault_Arcade_Classic.png',
           'retrovault/arcade/classic/RetroVault_Arcade_Classic.slangp',
           'ui/widgets/member_session.py',
           'ui/library/widgets/artwork_viewer.py', 'ui/library/widgets/box_art.py',
           'ui/pages/artwork.py', 'ui/pages/media_downloads.py',
           'ui/widgets/media_download.py',
           'services/retroarch/system_index.py', 'ui/widgets/system_browser.py',
           'ui/widgets/play_guide.py', 'ui/navigation/workspaces.py', 'ui/pages/media_hub.py',
           'services/emumovies.py', 'services/media_archive.py',
           'ui/pages/emumovies.py', 'ui/widgets/emumovies_browser.py',
           'ui/library/widgets/media_studio.py', 'ui/library/widgets/studio_targets.py',
           'ui/library/widgets/studio_editors.py', 'ui/library/widgets/studio_assets.py'}
    gui.update(f'services/game_catalog/{name}.py' for name in (
        '__init__', 'build', 'store', 'library', 'browse', 'readers', 'pins',
        'thumbnail_pins', 'platforms', 'sync', 'supplement', 'media'))
    gui.update({'services/game_catalog/platform_names.json', 'services/game_catalog/fronts.json.gz',
                'ui/pages/game_catalog.py'})
    local = {'ui/widgets/private_notes.py', 'ui/themes/personal.png', 'ui/library/local.py',
             'services/game_catalog/personal_titles.json', 'services/game_catalog/covers.sqlite'}
    for name in gui | local | release.MANAGED_SOURCES | {
            'app.py', 'config/retroarch.yaml', 'data/rvdb/rvdb.bundle.json', 'ui/pages/visuals_page.py'}:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'{"nodes":{}}' if name == release.RVDB_PATH else name.encode())
    monkeypatch.setattr(release.subprocess, 'check_output', lambda *a, **kw: b'ui/pages/visuals_page.py\0')
    regular, additions = release._application_files(tmp_path)
    desktop = trial._files(tmp_path)
    assert gui <= set(additions)
    assert all(regular[name] == desktop[name] == name.encode() for name in gui)
    assert not local.intersection(regular) and not local.intersection(desktop)
    (tmp_path / 'ui/widgets/play_setup.py').unlink()
    with pytest.raises(ValueError, match='play_setup'):
        release._application_files(tmp_path)
    with pytest.raises((OSError, ValueError), match='play_setup'):
        trial._files(tmp_path)


def test_archive_determinism_and_pin(tmp_path):
    files={'app.py':b'print("hello")\n','requirements.txt':b''}
    first=tmp_path/'a.tar.gz';second=tmp_path/'b.tar.gz'
    make_archive(files,first,'test',{'source_commit':'a'*40})
    make_archive(files,second,'test',{'source_commit':'a'*40})
    assert first.read_bytes()==second.read_bytes()
    digest=hashlib.sha256(first.read_bytes()).hexdigest()
    manifest,payload=read_archive(first,digest)
    assert manifest['release']=='test' and payload==files
    with pytest.raises(ValueError):read_archive(first,'0'*64)

@pytest.mark.parametrize('name',['../escape','/absolute','a/../../escape'])
def test_archive_rejects_unsafe_paths(tmp_path,name):
    archive=tmp_path/'bad.tar.gz'
    with tarfile.open(archive,'w:gz') as t:
        member=tarfile.TarInfo(name);member.size=1;t.addfile(member,io.BytesIO(b'x'))
    with pytest.raises(ValueError):read_archive(archive,hashlib.sha256(archive.read_bytes()).hexdigest())


def test_install_failure_keeps_previous_state_and_user_data(tmp_path,monkeypatch):
    import scripts.linux_release as release
    root=tmp_path/'install'
    _managed_fixture(root)
    (root/'state.json').write_text('{"current":"old","previous":null}')
    user=tmp_path/'user-save';user.write_text('progress')
    archive=tmp_path/'test.tar.gz'
    files={'app.py':b'', 'requirements.txt':b'', 'data/rvdb/rvdb.bundle.json':b'{}','scripts/check_startup.py':b''}
    digest=make_archive(files,archive,'new',{})
    monkeypatch.setattr(release,'check_host',lambda:None)
    def fail(*a,**kw):raise OSError('environment preparation failed')
    monkeypatch.setattr(release.subprocess,'Popen',fail)
    with pytest.raises(OSError):release.install(archive,digest,root,legacy=True)
    assert release.read_state(root)['current']=='old'
    assert not (root/'releases/new').exists()
    assert user.read_text()=='progress'


def test_rollback_and_remove_preserve_external_data(tmp_path):
    import json
    import scripts.linux_release as release
    root=tmp_path/'install';user=tmp_path/'user';user.mkdir();(user/'save').write_text('progress')
    with release.owned_root(root,create=True):
        for version in ('one','two'):
            d=root/'releases'/version;d.mkdir(parents=True)
            (d/'app.py').write_bytes(b'code')
            (d/'.venv/bin').mkdir(parents=True)
            interpreter=d/'.venv/bin/python'
            interpreter.write_bytes(b'synthetic interpreter; never executed');interpreter.chmod(0o755)
            (d/'release.json').write_text(json.dumps({'format':1,'target':release.TARGET,'release':version,
                'files':{'app.py':hashlib.sha256(b'code').hexdigest()},
                'environment':release.environment_inventory(d)}))
        release.atomic(root/'retrovault',release._LAUNCHER,mode=0o755)
        (root/'state.json').write_text('{"current":"two","previous":"one"}')
    assert release.rollback(root)=='one'
    with pytest.raises(ValueError):release.rollback(root)
    release.remove(root);release.remove(root)
    assert (user/'save').read_text()=='progress'
    assert not (root/'releases').exists()


def test_nonempty_unowned_root_is_never_adopted(tmp_path):
    import scripts.linux_release as release
    (tmp_path/'save').write_text('progress')
    with pytest.raises(ValueError):
        with release.owned_root(tmp_path,create=True):pass
    assert (tmp_path/'save').read_text()=='progress'


def _managed_fixture(root):
    import json
    import scripts.linux_release as release
    with release.owned_root(root,create=True):
        d=root/'releases/old';d.mkdir(parents=True)
        (d/'app.py').write_bytes(b'code')
        (d/'.venv/bin').mkdir(parents=True)
        python=d/'.venv/bin/python';python.write_bytes(b'fixture');python.chmod(0o755)
        manifest={'format':1, 'target':release.TARGET, 'release':'old',
                  'files':{'app.py':hashlib.sha256(b'code').hexdigest()},
                  'environment':release.environment_inventory(d)}
        (d/'release.json').write_text(json.dumps(manifest))
        release.atomic(root/'retrovault',release._LAUNCHER,mode=0o755)
        (root/'state.json').write_text('{"current":"new","previous":"old"}')
    return d


@pytest.mark.parametrize('relative',['notes.txt','.venv/notes.txt','empty-directory'])
def test_unknown_content_blocks_removal_without_deletion(tmp_path,relative):
    import scripts.linux_release as release
    d=_managed_fixture(tmp_path/'install');extra=d/relative
    if relative=='empty-directory':extra.mkdir()
    else:extra.write_text('must survive')
    with pytest.raises(ValueError):release.remove(tmp_path/'install')
    assert extra.exists() and (d/'app.py').exists()


@pytest.mark.parametrize('damage',['missing','modified','not-executable','legacy','symlink-manifest'])
def test_rollback_rejects_damaged_or_unrecorded_environment(tmp_path,damage):
    import json
    import scripts.linux_release as release
    root=tmp_path/'install';d=_managed_fixture(root)
    before=(root/'state.json').read_bytes();python=d/'.venv/bin/python'
    if damage=='missing':python.unlink()
    elif damage=='modified':python.write_bytes(b'changed')
    elif damage=='not-executable':python.chmod(0o644)
    elif damage=='legacy':
        record=json.loads((d/'release.json').read_text());record.pop('environment')
        (d/'release.json').write_text(json.dumps(record))
    else:
        receipt=d/'release.json';payload=receipt.read_bytes();receipt.unlink()
        external=tmp_path/'receipt.json';external.write_bytes(payload);receipt.symlink_to(external)
    with pytest.raises(ValueError):release.rollback(root)
    assert (root/'state.json').read_bytes()==before


def test_environment_link_is_recorded_without_traversing_target(tmp_path):
    import scripts.linux_release as release
    d=_managed_fixture(tmp_path/'install')
    (d/'.venv/external').symlink_to(tmp_path/'not-present')
    record=release.environment_inventory(d)
    assert record['external']=={'link':str(tmp_path/'not-present')}


def test_incomplete_inventory_stops_removal(tmp_path,monkeypatch):
    import scripts.linux_release as release
    d=_managed_fixture(tmp_path/'install')
    def broken_scan(fd):
        assert isinstance(fd, int)
        raise PermissionError('inventory unavailable')
    monkeypatch.setattr(release.os,'scandir',broken_scan)
    with pytest.raises(PermissionError):release.remove(tmp_path/'install')
    assert (d/'app.py').exists()
