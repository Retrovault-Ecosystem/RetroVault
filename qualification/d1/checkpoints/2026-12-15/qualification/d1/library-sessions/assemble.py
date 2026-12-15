"""Build a deterministic Library session from an authenticated D1 runtime.

Only pinned diagnostics enter this qualification package. Library admission
itself uses the same resolved-edition object as the normal Play button.
"""
from dataclasses import asdict
import gzip
from hashlib import file_digest, sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))
from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_profiles import CoreBuildPin, core_profile_for
from services.libretro_runtime.core_selection import ResolvedContent, select_direct_candidate
from services.libretro_runtime.library_admission import CartridgeTemplate, canonical
from services.libretro_runtime.profiled_request import ProfiledCoreRequest

CACHE = Path.home() / '.cache'
PREP = CACHE / 'retrovault-d1-vm-preparation'
V8 = PREP / 'd1-managed-fceumm-32-v8'
ANCESTORS = {
    'nes': ('native-gameplay-input-native-shared-x11-assembly-01', 'a48cc2dc0bc605b7761832506e00c907171a096554813544fd9c696e79fac5a9'),
    'snes': ('snes-native-assembly-05', '62109d728a1a705cbeabd66651107b095be5e3abb9c27127dbdafd5cdca26da0'),
    'genesis': ('genesis-native-assembly-02', 'e6c5098687c91146bfae161342a3a3edb656402d1777d3b318dac9329c1bed37'),
}
PLATFORMS = dict(nes='platform.nintendo.nes', snes='platform.nintendo.snes', genesis='platform.sega.genesis')
DEPLOY = 'snapshot/qualification/d1/managed-deployment/'
SDK = 'services/libretro_runtime/'
RUNTIME = 'runtime/sdk/' + SDK
SNAP = 'snapshot/' + SDK
FIXTURES = HERE.parent / 'library-persistence-fixtures'
SHARED = 'abi core_acquisition core_profiles launch_boundary models profiled_protocol profiled_request protocol save_limits socket_io cleanup_diagnostics worker_save_transport worker_persistence library_admission'.split()
RELAY = ('managed_native.py', 'native_observer.py', 'native_capture.py', 'private_media.py',
         'pulse_producer.py', 'pulse_relay.py', 'library_proof.py', 'library_profile.py',
         'native_terminal.py', 'private_x11.py', 'private_gameplay_input.py', 'native_stage.py')
SENTINEL = b'D1 no-core Library sentinel\n'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def pin(data):
    return sha256(data).hexdigest()


def checksum(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def exclusive(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open('xb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
    require(path.read_bytes() == data, f'Short write to {path}')


def write(path, value):
    exclusive(path, canonical(value))


def pinned(path, expected):
    raw = path.read_bytes()
    require(pin(raw) == expected, f'Unexpected source pin for {path}')
    return raw


def inventory(data, mode):
    return {'size': len(data), 'sha256': pin(data), 'mode': mode}


def source(key):
    return Path(str(V8) + '-' + ANCESTORS[key][0]) / 'candidate'


def read_archive(key):
    folder = source(key)
    archive = folder/'candidate.tar.gz'
    require(checksum(archive) == ANCESTORS[key][1], f'Changed frozen {key} build')
    return tarfile.open(archive, 'r:gz')


def inherited():
    with read_archive('genesis') as tar:
        files, modes = {}, {}
        for m in tar:
            require(m.isfile() and not Path(m.name).is_absolute() and '..' not in Path(m.name).parts
                    and m.name not in files and m.uid == m.gid == 0 and m.mode in (0o444, 0o555), 'Parent archive')
            files[m.name] = tar.extractfile(m).read()
            modes[m.name] = m.mode
    require(len(files) == 751, 'Parent inventory differs')
    return files, modes


def selection(key, folder):
    inert = key == 'relay'
    name = 'snes' if inert else key
    platform = PLATFORMS[name]
    allow_viewport_updates = False
    meta = json.loads(pinned(FIXTURES/'FIXTURES.json',
        '67d5138d71cd02ace899056a55552d2e3f2dd2c80d641ab2bb92261c36835a77'))['fixtures'][name]
    profile = core_profile_for(platform)
    with read_archive(name) as tar:
        if inert:
            body = SENTINEL
            cartridge = folder/'inert.sfc'
            exclusive(cartridge, b'D1 no-content Library sentinel\n')
            content = cartridge.read_bytes()
        else:
            body = tar.extractfile('runtime/core/'+profile.filename).read()
            require(pin(body) == meta['core_sha256'] and body[:4] == b'\x7fELF', 'Wrong core')
            if name == 'nes':
                cartridge = CACHE/'retrovault-d1-nes-gameplay-20261204.ZJ70na0U'/'build-a'/meta['file']
                require(tar.extractfile('runtime/content/fixture.nes').read() == cartridge.read_bytes(),
                        'Unexpected NES battery cartridge')
            else:
                built = CACHE / 'retrovault-d1-library-persistence-fixtures-ab9pok' / 'results'
                cartridge = built/'build-a'/meta['file']
                require(cartridge.read_bytes() == (built/'build-b'/meta['file']).read_bytes(),
                        'Cartridge assembly replicas differ')
            content = pinned(cartridge, meta['sha256'])
            require(len(content) == meta['bytes'], 'Incorrect cartridge length')
        if name == 'nes':
            expected = json.loads(pinned(source('nes')/'EXPECTED-RESULT.json',
                '027bcf7211f7f3ab3a45e0be27698b1c48a908aee99e480b00833f2d9bc06f86'))['protocol']['ready']
            options = tuple(sorted(expected['options'].items()))
            require(len(options) == 43, 'Missing NES options')
            version = '(SVN) ' + profile.source_commit
            manifest = '8c91e7326c4be9bbd4ca0501dc573af1a43b571a844494f145c82b2bcac74aa6'
        else:
            old = json.load(tar.extractfile(f'runtime/sdk/{name.upper()}-PRIVATE-REQUEST.json'))
            # Both native cores announce a bounded viewport on their first frame.
            # Preserve the reviewed request without enabling full AV changes.
            require(old['platform_id'] == platform and old['allow_viewport_updates'] is True,
                    'Pinned native viewport policy differs')
            allow_viewport_updates = not inert
            options = tuple(tuple(entry) for entry in old['expected_options'])
            version, manifest = old['expected_library_version'], old['approved_build']['manifest_sha256']
    if inert:
        manifest, version = pin(body), 'INERT'
    artifact = PinnedCoreArtifact(profile.filename, len(body), pin(body))
    build = CoreBuildPin(artifact, profile.source_commit, manifest)
    request = ProfiledCoreRequest('unbound', platform, artifact, build, '/d1/core/'+profile.filename,
                                  '/d1/content/diagnostic'+cartridge.suffix, pin(content), version,
                                  options, allow_viewport_updates=allow_viewport_updates)
    item = {'rom': str(cartridge), 'local_file_id': 'local-file:library-proof-'+key}
    selected = select_direct_candidate(platform, item, ResolvedContent(item['rom'], '', item['rom'], pin(content)), artifact)
    template = CartridgeTemplate.from_selection(selected, request, len(content))
    require(template == CartridgeTemplate.decode(template.raw, template.sha256), 'Template round trip')
    return template, item, body, content


def overlay(files, folder):
    patched = set()
    patch = (HERE/'managed-library.patch').read_bytes()
    for line in patch.splitlines():
        if line.startswith(b'--- a/'):
            name = line[6:].decode()
            require(name in files and name.endswith('.py') and name not in patched, 'Unexpected patch target')
            patched.add(name)
            exclusive(folder/name, files[name])
    result = subprocess.run(['/usr/bin/patch', '-p1', '--fuzz=0', '--forward', '--batch', '--no-backup-if-mismatch'],
                            input=patch, cwd=folder, capture_output=True, timeout=10)
    require(result.returncode == 0 and not result.stderr and b'offset' not in result.stdout,
            (result.stdout, result.stderr))
    for name in patched:
        files[name] = (folder/name).read_bytes()


def populate(key, template, core, rom, files):
    inert = key == 'relay'
    for name in tuple(files):
        if (name.startswith((RUNTIME, 'runtime/content/', 'runtime/core/'))
                or name.startswith('runtime/sdk/GENESIS-') and (inert or key != 'genesis' or name.endswith('.json'))
                or name in (SNAP+'gx_diagnostic.py', DEPLOY+'gameplay_control.py', DEPLOY+'native_gameplay_evidence.py')):
            del files[name]
    core_entry, content_entry = template.private_objects()
    files['runtime/'+core_entry[0][4:]] = core
    files['runtime/'+content_entry[0][4:]] = rom
    files['runtime/sdk/LIBRARY-REQUEST.json'] = template.raw
    files['runtime/sdk/LIBRARY-FIXTURE-LICENSE.txt'] = (FIXTURES/'LICENSE').read_bytes()
    for prefix in (RUNTIME, SNAP):
        for name in SHARED:
            files[prefix+name+'.py'] = (REPO/SDK/(name+'.py')).read_bytes()
        files[prefix+'profiled_plan_context.py'] = (HERE/'profiled_plan_context.py').read_bytes()
        data = dict(PLATFORM=template.request.platform_id, CORE=core_entry, CONTENT=content_entry,
                    TEMPLATE_SHA256=template.sha256, TEMPLATE_BYTES=len(template.raw), INERT=inert,
                    BUILD_SHA256=template.request.approved_build.manifest_sha256)
        files[prefix+'library_pins.py'] = ''.join(f'{k} = {v!r}\n' for k, v in data.items()).encode()
    for name in ('library_stream', 'library_supervisor'):
        files[SNAP+name+'.py'] = (REPO/SDK/(name+'.py')).read_bytes()
    for name in ('library_proof', 'library_server', 'library_profile', 'library_scheduler'):
        files[DEPLOY+name+'.py'] = (HERE/(name+'.py')).read_bytes()
    files[DEPLOY+'native_terminal.py'] = (HERE/'library_terminal.py').read_bytes()
    for name in ('audio', 'worker', 'worker_clock', 'input', 'video'):
        files[RUNTIME+name+'.py'] = (REPO/SDK/(name+'.py')).read_bytes()
    files[RUNTIME+'library_trace.py'] = (HERE/'library_trace.py').read_bytes()
    if inert:
        files[RUNTIME+'library_worker.py'] = (HERE/'inert.py').read_bytes()
        files[RUNTIME+'harmless_backend.py'] = (REPO/SDK/'harmless_backend.py').read_bytes()
    else:
        for name in ('core', 'environment', 'pcm_resample', 'library_worker'):
            files[RUNTIME+name+'.py'] = (REPO/SDK/(name+'.py')).read_bytes()
    for key, raw in files.items():
        if key.endswith('.py') and key.startswith(('snapshot/', 'runtime/sdk/')):
            compile(raw, key, 'exec')
        require('retroarch' not in key.lower(), 'Unexpected frontend dependency')
    require(files['runtime/'+core_entry[0][4:]] == core and (not inert or core == SENTINEL),
            'Inert entry mismatch')


def assemble(key, folder):
    os.umask(0o077)
    folder.mkdir(mode=0o700)
    template, item, core, rom = selection(key, folder)
    files, modes = inherited()
    original = {name: pin(raw) for name, raw in files.items()}
    overlay(files, folder/'patched')
    populate(key, template, core, rom, files)
    runtime = {path[8:]: inventory(raw, modes.get(path, 0o444)) for path, raw in files.items()
               if path.startswith('runtime/') and path != 'runtime/RUNTIME-SHA256.json'}
    payload = {path[9:]: pin(raw) for path, raw in files.items()
               if path.startswith('snapshot/') and path != DEPLOY+'PAYLOAD-SHA256.json'}
    files['runtime/RUNTIME-SHA256.json'] = canonical(runtime)
    files[DEPLOY+'PAYLOAD-SHA256.json'] = canonical(payload)
    for name in files:
        if name.endswith(('.service', '.slice')) or '/artifacts/' in name:
            require(pin(files[name]) == original[name], 'R9 unit or helper changed')
    parent = source('genesis')
    endpoint = {}
    for line in pinned(parent/'ENDPOINT-SHA256SUMS', '12a76855b4ab8a8d21ba0ab54c3a9652bd6bafaf0626758062f1b869c6a524d6').decode().splitlines():
        hash_, name = line.split('  ')
        if name.endswith(('.py', '.sh')):
            files[name] = pinned(parent/name, hash_)
            endpoint[name] = hash_
    # Include endpoint scripts but no authority, secret, cookie or previous save.
    require(len(endpoint) == 3, 'Missing endpoint scripts')
    members = {name: inventory(files[name], modes.get(name, 0o444)) for name in sorted(files)}
    archive = folder/'candidate.tar.gz'
    with archive.open('xb') as sink:
        with gzip.GzipFile(filename='', mode='wb', fileobj=sink, mtime=0, compresslevel=3) as zipped:
            with tarfile.open(fileobj=zipped, mode='w|', format=tarfile.GNU_FORMAT) as tar:
                for name, entry in members.items():
                    info = tarfile.TarInfo(name)
                    info.mode, info.size = entry['mode'], entry['size']
                    tar.addfile(info, io.BytesIO(files[name]))
        sink.flush()
        os.fsync(sink.fileno())
    with tarfile.open(archive, 'r:gz') as tar:
        seen = set()
        for info in tar:
            name = info.name
            raw = tar.extractfile(info).read()
            require(info.isfile() and (info.uid, info.gid) == (0, 0) and name not in seen
                    and members[name] == inventory(raw, info.mode), f'Archive mismatch {name}')
            seen.add(name)
            if name.startswith(('runtime/sdk/services/', 'snapshot/', 'endpoint/')) or name == 'runtime/sdk/managed_qt.py':
                exclusive(folder/'check'/name, raw)
        require(seen == set(members), 'Member omissions')
    meta = {'console': key, 'edition': item, 'archive_sha256': checksum(archive), 'bytes': archive.stat().st_size,
            'members': len(members), 'parent': ANCESTORS['genesis'][1], 'inventory_sha256': pin(canonical(members)),
            'manifest_sha256': pin(canonical(payload)), 'runtime_sha256': pin(canonical(runtime)),
            'worker_source_sha256': pin(files[RUNTIME+'worker.py']), 'template_sha256': template.sha256,
            'candidate_sha256': template.candidate_sha256,
            'relay': {name: pin(files[DEPLOY+name]) for name in RELAY}, 'endpoint': endpoint}
    write(folder/'MEMBERS.json', members)
    exclusive(folder/'TEMPLATE.json', template.raw)
    write(folder/'FREEZE.json', meta)
    write(folder/'DELTA.json', {name: [original.get(name), members.get(name, {}).get('sha256')]
                                for name in sorted(set(original) | set(files))
                                if original.get(name) != members.get(name, {}).get('sha256')})
    for role in ('worker', 'manager'):
        audit = subprocess.run(['/usr/bin/python3.14', '-I', '-S', '-B', str(HERE/'closure.py'),
                                str(folder/'check'), role, key], capture_output=True, timeout=12)
        exclusive(folder/(role+'.stdout'), audit.stdout)
        exclusive(folder/(role+'.stderr'), audit.stderr)
        require(audit.returncode == 0 and not audit.stderr, str(audit.stderr))
    write(folder/'SEALED.json', {f.name: checksum(f) for f in folder.iterdir() if f.is_file()})
    print(key, len(members), meta['archive_sha256'], checksum(folder/'SEALED.json'))


if __name__ == '__main__':
    assemble(sys.argv[1], Path(sys.argv[2]).absolute())
