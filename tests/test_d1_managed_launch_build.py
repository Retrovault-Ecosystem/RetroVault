"""Check launcher payload binding and offline unit staging with disposable inputs."""

import hashlib
import json
import os
from pathlib import Path
import runpy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


PACKAGE = Path(__file__).resolve().parents[1] / 'qualification/d1/managed-deployment'


@pytest.fixture
def payload(tmp_path):
    api = runpy.run_path(str(PACKAGE / 'deploy.py'))
    package = api['PACKAGE']
    launcher = package / 'artifacts/launch-gate'
    assert api['INPUTS'][launcher] == api['ROOT'] / 'launch-gate'
    hashes = {}
    for relative in api['INPUTS']:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        data = ((PACKAGE / 'deploy.py').read_bytes() if relative == package / 'deploy.py'
                else str(relative).encode())
        path.write_bytes(data)
        hashes[str(relative)] = api['digest'](data)
    manifest = tmp_path / 'PAYLOAD-SHA256.json'
    return api, launcher, hashes, manifest


def test_payload_binds_launcher(payload, tmp_path):
    api, launcher, hashes, manifest = payload
    inventory = json.dumps(hashes).encode()
    manifest.write_bytes(inventory)

    actual_hashes, files = api['load_payload'](tmp_path, manifest, api['digest'](inventory))

    assert actual_hashes == hashes
    assert files[launcher] == (tmp_path / launcher).read_bytes()


@pytest.mark.parametrize('condition, error, diagnostic', [
    ('omitted entry', ValueError, 'exact deployment input set'),
    ('absent file', FileNotFoundError, 'launch-gate'),
    ('changed file', ValueError, 'digest mismatch: .*artifacts/launch-gate'),
])
def test_payload_rejects_unbound_launcher(payload, tmp_path, condition, error, diagnostic):
    api, launcher, hashes, manifest = payload
    if condition == 'omitted entry':
        del hashes[str(launcher)]
    elif condition == 'absent file':
        (tmp_path / launcher).unlink()
    else:
        (tmp_path / launcher).write_bytes(b'substituted launcher')
    inventory = json.dumps(hashes).encode()
    manifest.write_bytes(inventory)

    with pytest.raises(error, match=diagnostic):
        api['load_payload'](tmp_path, manifest, api['digest'](inventory))


@pytest.fixture
def verifier(monkeypatch, tmp_path):
    api = runpy.run_path(str(PACKAGE / 'build_native.py'))
    stage = api['stage_verify']
    state = stage.__globals__
    snapshot = tmp_path / 'snapshot'
    package = snapshot / api['PACKAGE']
    artifacts = package / 'artifacts'
    artifacts.mkdir(parents=True)
    for name in ('launch-gate', 'gate', 'probe'):
        (artifacts / name).write_bytes(f'fixture for {name}'.encode())

    lock = {'host_files': {}, 'workspace_files': {}, 'snapshot_files': []}
    for name in api['UNITS']:
        data = (PACKAGE / name).read_bytes()
        (package / name).write_bytes(data)
        lock['workspace_files'][str(api['PACKAGE'] / name)] = {'sha256': hashlib.sha256(data).hexdigest()}

    host_fixtures = {}
    host_paths = [api['PYTHON'], *(f'/usr/lib/systemd/system/{name}' for name in api['TARGETS'])]
    for name in host_paths:
        path = tmp_path / Path(name).name
        path.write_bytes(f'fixture for {name}'.encode())
        host_fixtures[Path(name)] = path
        lock['host_files'][name] = api['fingerprint'](path)

    def copy_fixture(source, destination, expected, mode=0o444):
        api['copy_pinned'](host_fixtures.get(source, source), destination, expected, mode)

    run = Mock()
    monkeypatch.setitem(state, 'run', run)
    monkeypatch.setitem(state, 'copy_pinned', copy_fixture)
    evidence = tmp_path / 'evidence'
    evidence.mkdir()
    root = tmp_path / 'verify-root'
    return api, state, run, root, snapshot, lock, evidence


def test_exact_units_use_the_real_staged_launcher(verifier, tmp_path):
    api, _, run, root, snapshot, lock, evidence = verifier
    api['stage_verify'](root, snapshot, lock, evidence, tmp_path, {})

    chroot = root / 'var/lib/retrovault-d1-qualification-root'
    assert (root / 'launch-gate').samefile(chroot / 'launch-gate')
    assert not (root / 'gate').exists()
    for name in ('launch-gate', 'gate', 'probe'):
        staged = chroot / name
        assert staged.stat().st_mode & 0o777 == 0o555
        assert staged.read_bytes() == (snapshot / api['PACKAGE'] / 'artifacts' / name).read_bytes()
    run.assert_called_once_with(
        evidence, 'exact-units',
        (api['ANALYZER'], '--system', '--man=no', '--generators=no', '--recursive-errors=yes',
         f'--root={root}', 'verify', *api['UNITS']),
        tmp_path, {}, timeout=20,
    )
    hashes = json.loads((evidence / 'verify-root.json').read_bytes())
    assert hashes['launch-gate'] == hashes[str((chroot / 'launch-gate').relative_to(root))]


def test_offline_unit_verification_rejects_a_distinct_launcher_inode(verifier, monkeypatch, tmp_path):
    api, state, run, root, snapshot, lock, evidence = verifier

    def copy_instead_of_link(source, destination):
        destination.write_bytes(source.read_bytes())

    monkeypatch.setitem(state, 'os', SimpleNamespace(link=copy_instead_of_link, fstat=os.fstat))
    with pytest.raises(ValueError, match='projection differs'):
        api['stage_verify'](root, snapshot, lock, evidence, tmp_path, {})
    run.assert_not_called()


@pytest.mark.parametrize('condition, diagnostic', [
    ('exact', None),
    ('original drift', 'Unexpected bytes: .*artifacts/gate'),
    ('staged drift', 'Staged gcc15-r2 executable changed: gate'),
    ('manifest drift', 'Installer manifest differs from staged executable: gate'),
])
def test_build_reuses_the_pinned_gate_and_probe(monkeypatch, tmp_path, condition, diagnostic):
    api = runpy.run_path(str(PACKAGE / 'build_native.py'))
    state = api['build_revision'].__globals__
    output = tmp_path / 'candidate'
    retained = tmp_path / 'r2-snapshot'
    artifacts = api['PACKAGE'] / 'artifacts'
    (retained / artifacts).mkdir(parents=True)
    borrowed = {'gate': b'frozen gate', 'probe': b'frozen probe'}
    specs = b'fixture specs'
    lock = {'snapshot_files': [], 'retained_helpers': {}, 'gcc_specs_sha256': api['digest'](specs)}
    for name, data in borrowed.items():
        path = retained / artifacts / name
        path.write_bytes(data)
        lock['retained_helpers'][name] = api['fingerprint'](path)
    if condition == 'original drift':
        (retained / artifacts / 'gate').write_bytes(b'wrong gate')

    def compile_fixture(_snapshot, work, *_):
        (work / 'launch-gate').write_bytes(b'new launcher')
        return {'headers': [], 'link_inputs': []}

    def run_fixture(evidence, name, _argv, _cwd, _env, *, timeout):
        assert timeout > 0
        if name == 'gcc-specs':
            data = specs
        elif name == 'freeze-payload':
            if condition == 'manifest drift':
                gate = output / 'snapshot' / artifacts / 'gate'
                gate.chmod(0o755)
                gate.write_bytes(b'wrong gate')
            inventory = {str(artifacts / path.name): api['fingerprint'](path)['sha256']
                         for path in (output / 'snapshot' / artifacts).iterdir()}
            manifest = api['json_bytes'](inventory)
            (output / 'snapshot' / api['PACKAGE'] / 'PAYLOAD-SHA256.json').write_bytes(manifest)
            data = (api['digest'](manifest) + '\n').encode()
        else:
            assert name in {f'{helper}-{kind}' for helper in ('launch-gate', 'gate', 'probe')
                            for kind in ('elf', 'symbols')}
            if condition == 'staged drift' and name == 'gate-symbols':
                gate = output / 'build' / 'gate'
                gate.chmod(0o755)
                gate.write_bytes(b'wrong gate')
            data = b'fixture inspection'
        receipt = evidence / f'{name}.stdout'
        receipt.write_bytes(data)
        return receipt

    compile_launcher = Mock(side_effect=compile_fixture)
    run = Mock(side_effect=run_fixture)
    inspect_elf = Mock()
    stage_verify = Mock()
    check_inputs = Mock()
    for name, value in {'OUTPUT': output, 'RETAINED_SNAPSHOT': retained,
                        'compile_launcher': compile_launcher, 'run': run, 'check_elf': inspect_elf,
                        'stage_verify': stage_verify, 'check_inputs': check_inputs}.items():
        monkeypatch.setitem(state, name, value)

    digest = 'a' * 64
    if diagnostic:
        with pytest.raises(ValueError, match=diagnostic):
            api['build'](lock, digest, {})
        assert (output / 'FAILURE.json').is_file()
        assert not (output / 'REVISION.json').exists()
        if condition != 'manifest drift':
            assert all(call.args[1] != 'freeze-payload' for call in run.call_args_list)
            stage_verify.assert_not_called()
    else:
        api['build'](lock, digest, {})
        record = json.loads((output / 'REVISION.json').read_bytes())
        assert set(record['helpers']) == {'launch-gate', 'gate', 'probe'}
        for name, data in borrowed.items():
            assert (output / 'snapshot' / artifacts / name).read_bytes() == data
            assert record['helpers'][name] == {
                'retained_revision': 'gcc15-r2',
                'retained_path': str(retained / artifacts / name),
                'artifact_sha256': api['digest'](data),
            }
        assert record['helpers']['launch-gate']['artifact_sha256'] == api['digest'](b'new launcher')
        assert inspect_elf.call_count == 3
        stage_verify.assert_called_once()
        check_inputs.assert_called_once_with(lock)
        assert run.call_args.args[1] == 'freeze-payload'
    compile_launcher.assert_called_once()


@pytest.mark.parametrize('drift', [False, True], ids=['retained-assembly', 'staged-launcher-drift'])
def test_r4_assembly_statically_inspects_the_three_frozen_helpers(monkeypatch, tmp_path, drift):
    api = runpy.run_path(str(PACKAGE / 'build_native.py'))
    retained = runpy.run_path(str(PACKAGE / 'prepare_retained.py'))
    state = retained['prepare'].__globals__
    output = tmp_path / 'prepared'
    artifacts = retained['PACKAGE'] / 'artifacts'
    source = tmp_path / 'r3' / artifacts
    source.mkdir(parents=True)
    lock = {'snapshot_files': [], 'retained_helpers': {}}
    for name in retained['HELPERS']:
        path = source / name
        path.write_bytes(name.encode())
        lock['retained_helpers'][name] = api['fingerprint'](path)

    def inspect(evidence, name, argv, cwd, env, *, timeout):
        assert argv[0] == api['READELF']
        data = cwd / Path(argv[-1]).name
        if drift:
            data.chmod(0o755)
            data.write_bytes(b'change during inspection')
        report = evidence / (name + '.stdout')
        report.write_bytes(b'fixture report')
        return report

    api.update(run=Mock(side_effect=inspect), check_elf=Mock(), stage_verify=Mock(), freeze_revision=Mock())
    monkeypatch.setitem(state, 'OUTPUT', output)
    check = Mock()
    monkeypatch.setitem(state, 'check_inputs', check)
    if drift:
        with pytest.raises(ValueError, match='Unexpected bytes: .*launch-gate'):
            retained['prepare'](api, lock, b'lock', 'a' * 64)
        api['stage_verify'].assert_not_called()
        api['freeze_revision'].assert_not_called()
        assert (output / 'FAILURE.json').is_file()
    else:
        retained['prepare'](api, lock, b'lock', 'a' * 64)
        assert api['run'].call_count == 6
        assert api['check_elf'].call_count == 3
        assert api['stage_verify'].call_args.kwargs == {'units': retained['UNITS']}
        assert 'system-rvquald1workload.slice' in retained['UNITS']
        check.assert_called_once_with(api, lock)
        _, revision, digest, helpers, _ = api['freeze_revision'].call_args.args
        assert revision == 'gcc15-r4' and digest == 'a' * 64
        for name, info in helpers.items():
            assert (output / 'snapshot' / artifacts / name).read_bytes() == (source / name).read_bytes()
            assert info['retained_revision'] == 'gcc15-r3'
            assert info['artifact_sha256'] == lock['retained_helpers'][name]['sha256']
