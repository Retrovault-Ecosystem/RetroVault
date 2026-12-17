"""Disposable local release fixtures. No real signing identity or package install."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import pytest

from scripts import linux_release as release
from scripts import review_linux_release as reviewer


METADATA = b'Name: example\nVersion: 1\n'
DIST_INFO = 'example-1.dist-info/'


def _example_wheel():
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as wheel:
        digest = base64.urlsafe_b64encode(hashlib.sha256(METADATA).digest()).decode().rstrip('=')
        wheel.writestr(DIST_INFO + 'METADATA', METADATA)
        wheel.writestr(DIST_INFO + 'RECORD',
                       f'{DIST_INFO}METADATA,sha256={digest},{len(METADATA)}\n{DIST_INFO}RECORD,,\n')
    return out.getvalue()


def _site(directory):
    return directory/'.venv/lib/python3.14/site-packages'


def _install_example(directory):
    info = _site(directory)/DIST_INFO
    info.mkdir(parents=True)
    for name, data in {'METADATA': METADATA, 'INSTALLER': b'pip\n', 'REQUESTED': b'',
                       'RECORD': b'local output'}.items():
        (info/name).write_bytes(data)
    return info


def _repo(directory, files):
    # This repository has no hooks, remote, user Git settings or working data.
    directory.mkdir()
    for name, data in files.items():
        path = directory / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
    env = dict(PATH=os.defpath, HOME=str(directory), GIT_CONFIG_NOSYSTEM='1',
               GIT_CONFIG_GLOBAL=os.devnull, GIT_AUTHOR_NAME='fixture', GIT_COMMITTER_NAME='fixture',
               GIT_AUTHOR_EMAIL='fixture@invalid', GIT_COMMITTER_EMAIL='fixture@invalid')

    def git(*args):
        return subprocess.check_output(['git', *args], env=env, cwd=directory, timeout=10)

    git('init', '-q', '--template=', '--object-format=sha1')
    git('add', '.')
    git('commit', '-qm', 'synthetic fixture')
    return git('rev-parse', 'HEAD').decode().strip()


@pytest.fixture
def wheels(tmp_path, monkeypatch):
    folder = tmp_path/'wheels'
    folder.mkdir()
    pins = {}
    for name in (release.PIP_WHEEL, 'example-1-py3-none-any.whl'):
        data = b'inert test' if name == release.PIP_WHEEL else _example_wheel()
        (folder/name).write_bytes(data)
        pins[name] = len(data), release.sha(data)
    monkeypatch.setattr(release, 'WHEEL_PINS', pins)
    return folder


@pytest.fixture
def candidate(tmp_path, wheels, monkeypatch):
    monkeypatch.setattr(release, 'check_host', lambda: None)
    files = {name: b'inert fixture' for name in release.MANAGED_SOURCES}
    files['services/file_guard.py'] = Path(release.guard.__file__).read_bytes()
    files.update({'scripts/linux_release.py': Path(release.__file__).read_bytes(),
                  'app.py': b'', 'scripts/check_startup.py': b'',
                  'requirements.txt': b'Example==1\n'})
    bundle = b'{"nodes":{"g":{"id":"g","type":"game","metadata":{"rom_path":"private"}}},"edges":{}}'
    app, rvdb = tmp_path/'app', tmp_path/'db'
    app_head = _repo(app, files)
    db_head = _repo(rvdb, {'rvdb.bundle.json': bundle})
    path = tmp_path/'trial.tar.gz'
    pin = release.build(app, rvdb/'rvdb.bundle.json', wheels, path, 'fixture',
                        release.sha(bundle), db_head)
    return dict(archive=path, expected=pin, release_id='fixture', repo=app, source_commit=app_head,
                rvdb_repo=rvdb, producer_commit=db_head, bundle_sha=release.sha(bundle), wheels=wheels)


@pytest.mark.parametrize('name', ['scripts/linux_release.py', 'services/file_guard.py'])
def test_build_and_review_require_both_trusted_manager_files(name):
    files = {'scripts/linux_release.py': Path(release.__file__).read_bytes(),
             'services/file_guard.py': Path(release.guard.__file__).read_bytes()}
    release.check_manager_sources(files)
    files[name] += b'# changed\n'
    with pytest.raises(ValueError, match=name):
        release.check_manager_sources(files)


def _sign(path, namespace=release.SIGNATURE_NAMESPACE, *, label='test'):
    # A new throwaway key per signature. Only public material leaves this block.
    with tempfile.TemporaryDirectory() as private:
        key = Path(private)/'key'
        env = {'PATH': os.defpath, 'HOME': private}
        subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-f', key, '-N', '',
                        '-C', 'disposable-test'], env=env, check=True, timeout=10)
        signed = subprocess.run(['/usr/bin/ssh-keygen', '-q', '-Y', 'sign', '-f', key,
                                 '-n', namespace], input=path.read_bytes(), env=env,
                                capture_output=True, check=True, timeout=10)
        public = path.with_suffix('.' + label + '.pub')
        public.write_bytes(key.with_suffix('.pub').read_bytes())
        proof = path.with_suffix('.' + label + '.sig')
        proof.write_bytes(signed.stdout)
    return dict(publisher_key=public, signature=proof)


def test_target_lock_matches_source_and_installer_is_separate():
    root = Path(release.__file__).parents[1]
    release._validate_requirements((root/'requirements.txt').read_bytes())
    assert len(release.WHEEL_PINS) == 5
    assert release.PIP_WHEEL in release.WHEEL_PINS
    runtime = release.wheel_lock(include_installer=False)
    assert b'pip==' not in runtime
    assert b'--hash=sha256:' in runtime and len(runtime.splitlines()) == 4
    result = subprocess.check_output([sys.executable, '-IB', release.__file__, 'wheel-lock'])
    assert result == release.wheel_lock()


@pytest.mark.parametrize('extra', [b'example==1\n', b'--index-url bogus\n', b'other==1\n'])
def test_requirements_cannot_supply_extra_instructions(wheels, extra):
    with pytest.raises(ValueError, match='requirements'):
        release._validate_requirements(b'example==1\n' + extra)


@pytest.mark.parametrize('fault', ['missing', 'other-wheel', 'other-file', 'link', 'directory',
                                   'different-bytes', 'too-large', 'short', 'linked-directory'])
def test_wheel_admission_is_exact(tmp_path, wheels, fault):
    target = wheels/release.PIP_WHEEL
    data = target.read_bytes()
    if fault in ('missing', 'link', 'directory'):
        target.unlink()
    if fault == 'other-wheel':
        (wheels/'unapproved-1-py3-none-any.whl').write_bytes(data)
    elif fault == 'other-file':
        (wheels/'instructions.txt').touch()
    elif fault == 'link':
        (tmp_path/'original').write_bytes(data)
        target.symlink_to(tmp_path/'original')
    elif fault == 'directory':
        target.mkdir()
    elif fault == 'different-bytes':
        target.write_bytes(data[::-1])
    elif fault == 'too-large':
        target.write_bytes(data + b'.')
    elif fault == 'short':
        target.write_bytes(data[:-1])
    elif fault == 'linked-directory':
        (tmp_path/'alias').symlink_to(wheels)
        wheels = tmp_path/'alias'
    with pytest.raises(ValueError):
        release._wheel_files(wheels)


def test_reviewer_reconstructs_both_commits_despite_local_edits(candidate):
    (candidate['repo']/'app.py').write_bytes(b'new work')
    (candidate['rvdb_repo']/'rvdb.bundle.json').write_bytes(b'new work')
    result = reviewer.review(**candidate)
    assert result['rvdb_omitted_rom_paths'] == 1
    assert result['archive_sha256'] == candidate['expected']
    assert result['source_commit'] == candidate['source_commit']
    assert result['rvdb_commit'] == candidate['producer_commit']
    assert result['wheel_lock_sha256'] == release.sha(release.wheel_lock())


def test_missing_startup_code_blocks_publisher_review(candidate, monkeypatch):
    committed = reviewer._committed_files

    def incomplete(*args):
        files = committed(*args)
        files.pop('scripts/check_startup.py', None)
        return files

    monkeypatch.setattr(reviewer, '_committed_files', incomplete)
    with pytest.raises(ValueError, match='Incomplete version 2'):
        reviewer.review(**candidate)


@pytest.mark.parametrize('fault', ['app', 'bundle', 'wrong-revision', 'checksum', 'hidden-bytes'])
def test_publisher_review_refuses_substitution(candidate, fault):
    path = candidate['archive']
    if fault in ('app', 'bundle'):
        manifest, files = release.read_archive(path, candidate['expected'])
        files['app.py' if fault == 'app' else release.RVDB_PATH] = b'changed'
        candidate['expected'] = release.make_archive(files, path, 'fixture',
                                                     manifest['provenance'], version=2)
    elif fault == 'hidden-bytes':
        path.write_bytes(path.read_bytes() + b'trailing')
        candidate['expected'] = release.sha(path.read_bytes())
    elif fault == 'wrong-revision':
        candidate['source_commit'] = 'HEAD'
    else:
        candidate['bundle_sha'] = '0' * 64
    with pytest.raises(ValueError):
        reviewer.review(**candidate)


@pytest.fixture
def installed(candidate, tmp_path, monkeypatch):
    path, digest = candidate['archive'], candidate['expected']
    keys = _sign(path)
    root = tmp_path/'installed'

    def prepare(directory, *, verified_files, staged):
        assert verified_files[release.WHEEL_LOCK] == release.wheel_lock()
        _install_example(directory)
        interpreter = directory/'.venv/bin/python'
        interpreter.parent.mkdir(parents=True)
        interpreter.symlink_to(sys.executable)

    monkeypatch.setattr(release, '_prepare_environment', prepare)
    assert release.install(path, digest, root, **keys) == 'fixture'
    return root, keys


def test_signed_candidate_inherits_only_verified_bytes(candidate, installed):
    root, keys = installed
    path, digest = candidate['archive'], candidate['expected']
    manifest, files, receipt = release.authenticate_archive(path, digest, **keys)
    assert receipt['archive_sha256'] == digest
    assert receipt['key'].startswith('SHA256:')
    assert b'private' not in files[release.RVDB_PATH]
    assert 'publisher' not in manifest
    assert release.verify(root) == 'fixture'
    assert release.verify_archive(path, digest, **keys) == receipt
    assert release.verify_archive(path, digest, root=root, **keys)['installed_files_verified']
    version = root/'releases/fixture'
    before = release.verify_version(version)
    assert before['publisher'] == receipt
    del before['publisher']
    (version/'release.json').write_text(json.dumps(before))
    with pytest.raises(ValueError, match='publisher'):
        release.verify(root)


def test_signed_archive_detects_locally_rehashed_code(candidate, installed):
    root, keys = installed
    version = root/'releases/fixture'
    data = b'substituted code'
    (version/'app.py').write_bytes(data)
    manifest = json.loads((version/'release.json').read_bytes())
    manifest['files']['app.py'] = release.sha(data)
    (version/'release.json').write_text(json.dumps(manifest))
    assert release.verify(root) == 'fixture'  # Only checks local consistency.
    with pytest.raises(ValueError, match='differ from the signed'):
        release.verify_archive(candidate['archive'], candidate['expected'], root=root, **keys)


def test_authentication_and_unpack_share_one_snapshot(candidate, monkeypatch):
    path = candidate['archive']
    keys = _sign(path)
    verify = release._verify_publisher

    def change_path(*args):
        result = verify(*args)
        path.write_bytes(b'different data')
        return result

    monkeypatch.setattr(release, '_verify_publisher', change_path)
    receipt = release.verify_archive(path, candidate['expected'], **keys)
    assert receipt['archive_sha256'] == candidate['expected']


def test_dependency_change_during_startup_prevents_activation(candidate, tmp_path, monkeypatch):
    root = tmp_path/'install'
    path = candidate['archive']

    def startup(directory, *, verified_files, staged):
        _install_example(directory)
        (_site(directory)/'unexpected.pth').write_bytes(b'inert')

    monkeypatch.setattr(release, '_prepare_environment', startup)
    with pytest.raises(ValueError, match='site-packages'):
        release.install(path, candidate['expected'], root, **_sign(path))
    assert not (root/'state.json').exists()
    assert not (root/'releases/fixture').exists()


@pytest.mark.parametrize('fault', ['changed', 'missing', 'entry', 'link', 'metadata', 'pyc'])
def test_signed_archive_detects_rehashed_dependency_changes(candidate, installed, fault):
    root, keys = installed
    version = root/'releases/fixture'
    site = _site(version)
    member = site/DIST_INFO/'METADATA'
    if fault == 'changed':
        member.write_bytes(METADATA + b'other data')
    elif fault == 'missing':
        member.unlink()
    elif fault == 'entry':
        (site/'extra.pth').write_bytes(b'inert')
    elif fault == 'link':
        member.unlink()
        member.symlink_to('RECORD')
    elif fault == 'metadata':
        (site/DIST_INFO/'INSTALLER').write_bytes(b'other\n')
    else:
        (site/'extra.pyc').write_bytes(b'inert')
    manifest = json.loads((version/'release.json').read_bytes())
    manifest['environment'] = release.environment_inventory(version)
    (version/'release.json').write_text(json.dumps(manifest))
    assert release.verify(root) == 'fixture'
    with pytest.raises(ValueError, match='installed dependency|differs from wheel|site-packages|metadata'):
        release.verify_archive(candidate['archive'], candidate['expected'], root=root, **keys)


def test_legacy_checksum_cannot_downgrade_active_signed_version(installed, tmp_path):
    root, _ = installed
    path = tmp_path/'old.tar.gz'
    old = release.make_archive({'app.py': b'', 'requirements.txt': b'',
                                'scripts/check_startup.py': b'', release.RVDB_PATH: b''},
                               path, 'old', {})
    with pytest.raises(ValueError, match='replace a signed'):
        release.install(path, old, root, legacy=True)
    assert release.verify(root) == 'fixture'
    assert not (root/'releases/old').exists()


@pytest.mark.parametrize('fault', ['no-key', 'no-signature', 'bad-key', 'wrong-key', 'other-namespace',
                                   'bad-signature', 'key-link', 'oversized', 'changed-archive',
                                   'two-signatures', 'verifier-timeout', 'verifier-missing'])
def test_refuse_before_unpack_or_install(candidate, tmp_path, monkeypatch, fault):
    path, digest = candidate['archive'], candidate['expected']
    keys = _sign(path, 'other' if fault == 'other-namespace' else release.SIGNATURE_NAMESPACE)
    if fault == 'no-key':
        del keys['publisher_key']
    elif fault == 'no-signature':
        del keys['signature']
    elif fault == 'bad-key':
        keys['publisher_key'].write_bytes(keys['publisher_key'].read_bytes() * 2)
    elif fault == 'wrong-key':
        keys['publisher_key'] = _sign(path, label='other')['publisher_key']
    elif fault == 'bad-signature':
        keys['signature'].write_bytes(b'bad')
    elif fault == 'key-link':
        (tmp_path/'link').symlink_to(keys['publisher_key'])
        keys['publisher_key'] = tmp_path/'link'
    elif fault == 'oversized':
        keys['signature'].write_bytes(b'.' * 16385)
    elif fault == 'two-signatures':
        keys['signature'].write_bytes(keys['signature'].read_bytes() * 2)
    elif fault.startswith('verifier-'):
        def fail(command, **kw):
            if fault == 'verifier-timeout':
                raise subprocess.TimeoutExpired(command, kw['timeout'])
            raise FileNotFoundError(command[0])
        monkeypatch.setattr(subprocess, 'run', fail)
    elif fault == 'changed-archive':
        path.write_bytes(path.read_bytes() + b'.')
        digest = release.sha(path.read_bytes())
    monkeypatch.setattr(release, '_unpack', lambda _: pytest.fail('unpacked an untrusted archive'))
    expected_error = {'verifier-timeout': subprocess.TimeoutExpired,
                      'verifier-missing': FileNotFoundError}.get(fault, ValueError)
    with pytest.raises(expected_error):
        release.install(path, digest, tmp_path/'unused', **keys)
    assert not (tmp_path/'unused').exists()


@pytest.mark.parametrize('fault', ['dirty', 'extra-source', 'wheel', 'wheel-name', 'extra-wheel',
                                   'requirements', 'lock', 'rvdb', 'source-id', 'environment'])
def test_signature_cannot_override_release_contract(candidate, tmp_path, fault):
    path = candidate['archive']
    manifest, files = release.read_archive(path, candidate['expected'])
    p = manifest['provenance']
    if fault == 'dirty':
        p['source_dirty'] = True
    elif fault == 'extra-source':
        p['additional_sources'] = ['app.py']
    elif fault == 'source-id':
        p['source_commit'] = 'main'
    elif fault == 'wheel':
        files['wheels/' + release.PIP_WHEEL] = files['wheels/' + release.PIP_WHEEL][::-1]
    elif fault == 'wheel-name':
        files['wheels/moved.whl'] = files.pop('wheels/' + release.PIP_WHEEL)
    else:
        files[{'extra-wheel': 'wheels/other.whl', 'requirements': 'requirements.txt',
               'lock': release.WHEEL_LOCK, 'rvdb': release.RVDB_PATH,
               'environment': '.venv/bin/python'}[fault]] = b'changed'
    digest = release.make_archive(files, path, 'fixture', p, version=2)
    with pytest.raises(ValueError):
        release.install(path, digest, tmp_path/'unused', **_sign(path))
    assert not (tmp_path/'unused').exists()


def test_no_implicit_legacy_fallback(candidate, tmp_path):
    path, digest = candidate['archive'], candidate['expected']
    with pytest.raises(ValueError, match='version 1'):
        release.install(path, digest, tmp_path/'unused', legacy=True)
    with pytest.raises(ValueError, match='cannot take'):
        release.install(path, digest, tmp_path/'unused', legacy=True, **_sign(path))
    old = release.make_archive({'app.py': b''}, path, 'pre-v2', {})
    with pytest.raises(ValueError, match='publisher'):
        release.install(path, old, tmp_path/'unused')
    assert not (tmp_path/'unused').exists()


@pytest.mark.parametrize('fault', ['none', 'bootstrap', 'missing', 'wrong-version', 'extra', 'same-version'])
def test_locked_setup_verifies_before_application_import(wheels, tmp_path, monkeypatch, fault):
    steps = []
    files = release._wheel_files(wheels)

    def step(label, command, *, cwd, env, timeout, anchors):
        assert anchors[0].path == cwd and anchors[1].path.parent == cwd
        steps.append((label, timeout))
        if label == 'environment':
            assert '--without-pip' in command
            (cwd/'.venv/bin').mkdir(parents=True)
            (cwd/'.venv/bin/python').write_text('fixture')
            (cwd/'.venv/lib').mkdir()
            (cwd/'.venv/pyvenv.cfg').write_text('fixture')
            if fault == 'bootstrap':
                (wheels/release.PIP_WHEEL).write_bytes(b'tampered')
        if label == 'offline dependencies':
            assert str(wheels/release.PIP_WHEEL/'pip') in command
            assert env['PIP_NO_INDEX'] == '1'
            assert {'--no-index', '--only-binary=:all:', '--require-hashes', '--no-compile'} <= set(command)
            lock = Path(command[command.index('-r')+1])
            assert lock.read_bytes() == release.wheel_lock(include_installer=False)
            if fault == 'missing':
                return
            info = _install_example(cwd)
            if fault == 'extra':
                metadata = _site(cwd)/'pip-1.dist-info'
                metadata.mkdir()
                (metadata/'METADATA').write_text('Name: pip\nVersion: 1\n')
            elif fault == 'wrong-version':
                (info/'METADATA').write_bytes(METADATA.replace(b'1', b'2'))
            elif fault == 'same-version':
                (info/'METADATA').write_bytes(METADATA + b'other data')

    monkeypatch.setattr(release, '_run_step', step)
    if fault == 'none':
        release._prepare_environment(tmp_path, verified_files=files)
        assert [t for _, t in steps] == [90, 180, 30, 45]
        assert not list(tmp_path.glob('.setup-*'))
    else:
        with pytest.raises(ValueError):
            release._prepare_environment(tmp_path, verified_files=files)
        assert len(steps) == (1 if fault == 'bootstrap' else 2)
