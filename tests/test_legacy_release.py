"""Legacy preservation/recovery qualification: disposable files, no app launches."""
import json
from pathlib import Path

import pytest

from scripts import legacy_release as legacy
from scripts import linux_release as release


def fixture(root, receipt='missing'):
    with release.owned_root(root, create=True):
        version = root / 'releases/old'
        (version / '.venv/bin').mkdir(parents=True)
        (version / 'app.py').write_bytes(b'not executable; synthetic fixture')
        (version / '.venv/bin/python').write_bytes(b'synthetic environment; never execute')
        if receipt == 'valid':
            value = {'files': {'app.py': release.sha((version / 'app.py').read_bytes())},
                     'environment': release.environment_inventory(version)}
            (version / 'release.json').write_text(json.dumps(value))
        elif receipt == 'legacy':
            (version / 'release.json').write_text(json.dumps({'files': {'app.py': release.sha((version/'app.py').read_bytes())}}))
        elif receipt == 'malformed':
            (version / 'release.json').write_bytes(b'{broken json')
        (root / 'state.json').write_text('{"current":"old","previous":null}')
        (root / 'retrovault').write_bytes(b'synthetic launcher; never execute')
        (version / 'unknown-personal-file').write_bytes(b'preserve these bytes')
        (version / 'empty-unknown-directory').mkdir()
        (version / 'outside-link').symlink_to(root.parent / 'external-data')
    (root.parent / 'external-data').write_bytes(b'outside data must not be accessed or changed')
    return legacy.inventory(root)


@pytest.mark.parametrize('recover', [True, False])
def test_competing_directory_is_returned_without_journal_promotion(tmp_path, monkeypatch, recover):
    root = tmp_path / 'install'
    fixture(root)
    if recover:
        prior = legacy.preserve_remove(root)
        receipt = Path(prior['receipt'])
        original = Path(prior['preserved'])
    else:
        original = root
    kept = tmp_path / 'retained'
    rename = legacy._rename_noreplace

    def change(source, destination, parent):
        assert source == original
        source.rename(kept)
        source.mkdir()
        (source/'foreign').write_bytes(b'unrelated')
        rename(source, destination, parent)

    monkeypatch.setattr(legacy, '_rename_noreplace', change)
    with pytest.raises(legacy.guard.Changed):
        if recover:
            legacy.recover_preserved(root, receipt)
        else:
            legacy.preserve_remove(root)
    assert (original/'foreign').read_bytes() == b'unrelated'
    assert (kept/'releases/old/app.py').read_bytes() == b'not executable; synthetic fixture'
    journal, = tmp_path.glob('*.preservation-*.json')
    assert json.loads(journal.read_bytes())['status'] == ('PRESERVED' if recover else 'PREPARED')


def test_concurrent_preservation_receipt_edit_keeps_both_move_and_new_receipt(tmp_path, monkeypatch):
    root = tmp_path/'install'
    fixture(root)
    rename = legacy.guard.rename

    def change(src_fd, source, dst_fd, destination, flags):
        if '.preservation-' in destination and flags == legacy.guard.EXCHANGE:
            (tmp_path / destination).write_bytes(b'unrelated')
        rename(src_fd, source, dst_fd, destination, flags)

    monkeypatch.setattr(legacy.guard, 'rename', change)
    with pytest.raises(legacy.guard.Changed) as result:
        legacy.preserve_remove(root)
    receipt, = tmp_path.glob('*.preservation-*.json')
    preserved, = tmp_path.glob('*.preserved-*')
    assert receipt.read_bytes() == b'unrelated'
    assert (preserved/'releases/old/app.py').read_bytes() == b'not executable; synthetic fixture'
    assert any(str(receipt) in note and str(preserved) in note for note in result.value.__notes__)


@pytest.mark.parametrize('kind', ['missing', 'legacy', 'malformed', 'valid'])
def test_all_receipt_states_preserved_and_recoverable(tmp_path, kind, monkeypatch):
    root = tmp_path / 'install'
    before = fixture(root, kind)
    monkeypatch.setattr(release, 'verify_version', lambda *_: pytest.fail('No legacy trust upgrade allowed'))
    result = legacy.preserve_remove(root)
    assert result['qualification'] == 'UNVERIFIED'
    assert result['status'] == 'PRESERVED'
    assert not root.exists()
    preserved = Path(result['preserved'])
    assert legacy.inventory(preserved) == before
    assert (tmp_path/'external-data').read_bytes() == b'outside data must not be accessed or changed'
    assert legacy.preserve_remove(root, result['receipt'])['status'] == 'PRESERVED'
    recovered = legacy.recover_preserved(root, result['receipt'])
    assert recovered['status'] == 'RECOVERED'
    assert recovered['qualification'] == 'UNVERIFIED'
    assert legacy.inventory(root) == before
    assert not preserved.exists()
    assert legacy.recover_preserved(root, result['receipt'])['status'] == 'RECOVERED'


@pytest.mark.parametrize('phase', ['before-move', 'after-move', 'before-receipt', 'after-receipt'])
@pytest.mark.parametrize('action', ['resume', 'recover'])
def test_interrupted_preservation_recovers_exact_inventory(tmp_path, monkeypatch, phase, action):
    root = tmp_path/'install';before = fixture(root)
    real_rename = legacy._rename_noreplace
    real_save = legacy._save_receipt
    def rename(source, destination, *context_args):
        if source == root and phase == 'before-move':
            raise KeyboardInterrupt('before directory move')
        real_rename(source, destination, *context_args)
        if source == root and phase == 'after-move':
            raise KeyboardInterrupt('after directory move')
    def save(path, record, *context_args):
        if phase == 'before-receipt':raise KeyboardInterrupt('before receipt update')
        real_save(path, record, *context_args)
        if phase == 'after-receipt':raise KeyboardInterrupt('after receipt update')
    with monkeypatch.context() as context:
        context.setattr(legacy, '_rename_noreplace', rename)
        context.setattr(legacy, '_save_receipt', save)
        with pytest.raises(KeyboardInterrupt):legacy.preserve_remove(root)
    receipt = next(tmp_path.glob('install.preservation-*.json'))
    record = json.loads(receipt.read_text())
    location = root if root.exists() else Path(record['preserved'])
    assert legacy.inventory(location) == before
    if action == 'resume':legacy.preserve_remove(root, receipt)
    legacy.recover_preserved(root, receipt)
    assert legacy.inventory(root) == before


@pytest.mark.parametrize('phase', ['before-move', 'after-move', 'before-receipt', 'after-receipt'])
def test_interrupted_recovery_is_idempotent(tmp_path, monkeypatch, phase):
    root=tmp_path/'install';before=fixture(root)
    result=legacy.preserve_remove(root);preserved=Path(result['preserved'])
    real_rename=legacy._rename_noreplace;real_save=legacy._save_receipt
    def rename(source,destination, *context_args):
        if phase=='before-move':raise KeyboardInterrupt('before recovery')
        real_rename(source,destination, *context_args)
        if phase=='after-move':raise KeyboardInterrupt('after recovery')
    def save(path,record, *context_args):
        if phase=='before-receipt':raise KeyboardInterrupt('before update')
        real_save(path,record, *context_args)
        if phase=='after-receipt':raise KeyboardInterrupt('after update')
    with monkeypatch.context() as context:
        context.setattr(legacy,'_rename_noreplace',rename)
        context.setattr(legacy,'_save_receipt',save)
        with pytest.raises(KeyboardInterrupt):legacy.recover_preserved(root,result['receipt'])
    assert legacy.inventory(root if root.exists() else preserved)==before
    legacy.recover_preserved(root,result['receipt'])
    assert legacy.inventory(root)==before


@pytest.mark.parametrize('damage', ['missing','json','duplicate','wrong-root','wrong-inventory','symlink'])
def test_bad_preservation_receipts_never_move_contents(tmp_path,damage):
    root=tmp_path/'install';before=fixture(root)
    result=legacy.preserve_remove(root);receipt=Path(result['receipt']);preserved=Path(result['preserved'])
    if damage=='missing':receipt.unlink()
    elif damage=='json':receipt.write_text('{bad')
    elif damage=='duplicate':receipt.write_text('{"format":1,"format":1}')
    elif damage=='symlink':
        external=tmp_path/'external-receipt';external.write_bytes(receipt.read_bytes())
        receipt.unlink();receipt.symlink_to(external)
    else:
        record=json.loads(receipt.read_text())
        if damage=='wrong-root':record['root']=str(tmp_path/'another')
        else:record['inventory']['retrovault']['sha256']='0'*64
        receipt.write_text(json.dumps(record))
    with pytest.raises((ValueError,OSError)):legacy.recover_preserved(root,receipt)
    assert not root.exists() and legacy.inventory(preserved)==before


def test_recovery_refuses_occupied_destination(tmp_path):
    root=tmp_path/'install';before=fixture(root);result=legacy.preserve_remove(root)
    root.mkdir();(root/'new-data').write_text('new installation')
    with pytest.raises(ValueError,match='occupied'):legacy.recover_preserved(root,result['receipt'])
    assert (root/'new-data').read_text()=='new installation'
    assert legacy.inventory(Path(result['preserved']))==before


def test_no_clobber_rename_preserves_both_directories(tmp_path):
    source=tmp_path/'source';destination=tmp_path/'destination'
    source.mkdir();destination.mkdir();(source/'item').write_text('original')
    with pytest.raises(FileExistsError):legacy._rename_noreplace(source,destination)
    assert (source/'item').read_text()=='original' and destination.is_dir()


def test_modified_preserved_copy_is_not_restored(tmp_path):
    root=tmp_path/'install';fixture(root);result=legacy.preserve_remove(root)
    preserved=Path(result['preserved']);(preserved/'extra').write_text('added later')
    with pytest.raises(ValueError,match='differ'):legacy.recover_preserved(root,result['receipt'])
    assert not root.exists() and (preserved/'extra').read_text()=='added later'


def test_unowned_root_and_inventory_limits_fail_without_move(tmp_path,monkeypatch):
    root=tmp_path/'unowned';root.mkdir();(root/'personal').write_text('keep')
    with pytest.raises(OSError):legacy.preserve_remove(root)
    assert (root/'personal').read_text()=='keep'
    owned=tmp_path/'owned';fixture(owned)
    monkeypatch.setattr(legacy,'MAX_ENTRIES',1)
    with pytest.raises(ValueError,match='limit'):legacy.preserve_remove(owned)
    assert owned.is_dir() and not list(tmp_path.glob('*.preservation-*.json'))


def test_concurrent_operation_is_rejected(tmp_path):
    root=tmp_path/'install';fixture(root)
    with release.owned_root(root):
        with pytest.raises(BlockingIOError):legacy.preserve_remove(root)


def test_root_mode_change_refuses_recovery(tmp_path):
    root=tmp_path/'install';fixture(root)
    record=legacy.preserve_remove(root);preserved=Path(record['preserved'])
    original=preserved.stat().st_mode & 0o7777
    preserved.chmod(original ^ 0o020)
    with pytest.raises(ValueError,match='differ'):
        legacy.recover_preserved(root,record['receipt'])
    assert not root.exists() and preserved.exists()
    preserved.chmod(original)
    legacy.recover_preserved(root,record['receipt'])
    assert legacy.inventory(root)['.']['mode']==original


@pytest.mark.parametrize('action', ['preserve','recover'])
@pytest.mark.parametrize('fault', ['verify','sync','journal'])
def test_post_move_failure_reports_completed_move(tmp_path,monkeypatch,action,fault):
    root=tmp_path/'install';fixture(root)
    record=legacy.preserve_remove(root) if action=='recover' else None
    real=legacy._verify_preserved
    def verify(path,expected):
        moved = path == root if action=='recover' else '.preserved-' in path.name
        if moved: raise ValueError('simulated verification failure')
        real(path,expected)
    def fail(*args):raise OSError('simulated post-move failure')
    with monkeypatch.context() as context:
        if fault=='verify':context.setattr(legacy,'_verify_preserved',verify)
        elif fault=='journal':context.setattr(legacy,'_save_receipt',fail)
        else:
            sync=legacy._sync_parent
            def sync_after_move(path, *context_args):
                if path.is_dir():fail()
                sync(path, *context_args)
            context.setattr(legacy,'_sync_parent',sync_after_move)
        with pytest.raises((ValueError,OSError)) as caught:
            if action=='recover':legacy.recover_preserved(root,record['receipt'])
            else:legacy.preserve_remove(root)
    receipt=next(tmp_path.glob('*.preservation-*.json'))
    notes=' '.join(caught.value.__notes__)
    assert 'Move: completed' in notes and str(receipt) in notes
    assert 'no operation performed' not in str(caught.value)
    legacy.recover_preserved(root,receipt)


@pytest.mark.parametrize('phase', ['receipt-create', 'parent-sync', 'receipt-update'])
def test_io_failure_preserves_recoverable_contents(tmp_path,monkeypatch,phase):
    root=tmp_path/'install';before=fixture(root)
    def fail(*args):raise OSError('simulated storage failure')
    with monkeypatch.context() as context:
        if phase=='receipt-create':context.setattr(legacy,'_create_receipt',fail)
        elif phase=='receipt-update':context.setattr(legacy,'_save_receipt',fail)
        else:
            real=legacy._sync_parent
            def sync(path, *context_args):
                if '.preserved-' in path.name:fail()
                real(path, *context_args)
            context.setattr(legacy,'_sync_parent',sync)
        with pytest.raises(OSError):legacy.preserve_remove(root)
    if phase=='receipt-create':
        assert legacy.inventory(root)==before
        assert not list(tmp_path.glob('*.preservation-*.json'))
    else:
        receipt=next(tmp_path.glob('*.preservation-*.json'))
        legacy.recover_preserved(root,receipt)
        assert legacy.inventory(root)==before


def test_special_file_rejected_without_opening_or_moving(tmp_path):
    import os
    root=tmp_path/'install';fixture(root)
    os.mkfifo(root/'pipe')
    with pytest.raises(ValueError,match='special'):legacy.preserve_remove(root)
    assert root.exists() and not list(tmp_path.glob('*.preservation-*.json'))


def test_legacy_rollback_is_not_silently_enabled(tmp_path):
    root=tmp_path/'install';fixture(root,'legacy')
    (root/'state.json').write_text('{"current":"new","previous":"old"}')
    before=legacy.inventory(root)
    with pytest.raises(ValueError):release.rollback(root)
    assert legacy.inventory(root)==before
    record=legacy.preserve_remove(root)
    assert record['qualification']=='UNVERIFIED'
    legacy.recover_preserved(root,record['receipt'])
    assert legacy.inventory(root)==before


def test_rollback_state_publication_interruption_preserves_old_state(tmp_path,monkeypatch):
    # Normal receipt-qualified rollback is also covered; no environment is run.
    root=tmp_path/'install';fixture(root,'valid')
    version=root/'releases/old'
    (version/'unknown-personal-file').unlink();(version/'empty-unknown-directory').rmdir()
    (version/'outside-link').unlink()
    python=version/'.venv/bin/python';python.chmod(0o755)
    manifest=json.loads((version/'release.json').read_text())
    manifest.update(format=1, target=release.TARGET, release='old')
    manifest['environment']=release.environment_inventory(version)
    (version/'release.json').write_text(json.dumps(manifest))
    release.atomic(root/'retrovault',release._LAUNCHER,mode=0o755)
    (root/'state.json').write_text('{"current":"new","previous":"old"}')
    before=legacy.inventory(root)
    real=release.guard.rename
    def fail(src_fd,source,dst_fd,dest,flags):
        if dest=='state.json':raise KeyboardInterrupt('state commit interrupted')
        return real(src_fd,source,dst_fd,dest,flags)
    with monkeypatch.context() as context:
        context.setattr(release.guard,'rename',fail)
        with pytest.raises(KeyboardInterrupt):release.rollback(root)
    assert legacy.inventory(root)==before
    assert release.rollback(root)=='old'
