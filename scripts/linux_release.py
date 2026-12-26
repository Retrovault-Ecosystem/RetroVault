"""Ubuntu 26.04 x86-64 / Python 3.14 user-local release management.

Explicit local artifacts only. Never modifies XDG user data or emulator installs.
"""
import argparse
import base64
from contextlib import ExitStack, contextmanager
import csv
import fcntl
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import secrets
import signal
import stat
import subprocess
import sys
import tarfile
from textwrap import indent
import threading
import time
import zipfile

# In isolated CLI mode load exactly the trusted manager's companion. Never
# search the caller's current directory, a release or its virtual environment.
if __package__:
    from services import file_guard as guard
else:
    from importlib.util import module_from_spec, spec_from_file_location
    _SPEC = spec_from_file_location('file_guard', Path(__file__).resolve().parents[1] / 'services/file_guard.py')
    guard = module_from_spec(_SPEC)
    _SPEC.loader.exec_module(guard)


TARGET = {'distribution': 'ubuntu', 'version': '26.04', 'architecture': 'x86_64', 'python': '3.14'}
ROOTS = {'config','controllers','models','services','ui','retrovault','data','scripts'}
TOP = {'app.py','__init__.py','__main__.py','requirements.txt','README.md'}
MARKER = 'RetroVault user-local release root v1\n'

# The reviewer and installer get these pins from the trusted manager. Never
# generate them from a directory supplied to build, or from the archive itself.
PIP_WHEEL = 'pip-26.3.1-py3-none-any.whl'
WHEEL_PINS = {
    PIP_WHEEL: (1951159, '5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb'),
    'pyqt6-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl':
        (8505955, 'b432aa5ffbdaf90a0b909fd47cb1aa908808ae20928561beed0db9fe2ac6347e'),
    'pyqt6_qt6-6.12.1-py3-none-manylinux_2_34_x86_64.whl':
        (88791593, '33208952342131e0477a461e31c654b679fa71b2b32af96422587ed0ea3e47ca'),
    'pyqt6_sip-13.13.1-cp314-cp314-manylinux1_x86_64.manylinux_2_5_x86_64.whl':
        (302681, 'c3bbc6d119c581d3f90a5c3cfc97025e6ae2ccc5bfc87a2fa68fe3d72ec2e631'),
    'pyyaml-6.0.5-cp314-cp314-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl':
        (820452, '33a42822785818bfb7622680a044ac602ff6552c4fd42b126d6ffeee0829e041'),
}
WHEEL_LOCK = 'requirements-linux.lock'
SIGNATURE_NAMESPACE = 'retrovault-linux-release-v2'
RVDB_PATH = 'data/rvdb/rvdb.bundle.json'

# Required even in a working-tree build where Git does not yet list the SDK.
# Never sweep the checkout for untracked modules, native cores or user data.
# Signed v2 packages from the preceding manager predate the companion.
_PRIOR_MANAGER = '600572830813dac1c9b055292d4fb59ddef35eb7063137400810896a34d4b401'
_BEFORE_CORE_MANAGER = '2fcba26200b91dc483a051ff3b03a5cbb5470d3e2e813ef21b3782fc82710800'
_BEFORE_ON_DEMAND = '3664106d89b5d529ceff01ec43155473815bafa2f4f280c68b352e3ee8abf7df'
_BEFORE_PRIVATE_SOURCE = '1c7616f3942adc179d01ffcf0f2237682210ccc89846fcd7ff5c63ae611efd04'
_PRIVATE_SOURCE = 'services/emulators/core_source.py'
_ON_DEMAND_FILES = frozenset((
    'services/emulators/on_demand.py', 'services/retroarch/core_download.py',
    'ui/widgets/core_download.py',
))
_GUARD_SOURCE = 'services/file_guard.py'
_CORE_MANAGER_FILES = frozenset((
    'services/emulators/core_manager.py', 'ui/pages/core_manager.py',
    'services/libretro_runtime/cartridge_formats.py',
))
MANAGED_SOURCES = frozenset({
    _GUARD_SOURCE,
    _PRIVATE_SOURCE,
    'scripts/desktop_trial.py', 'services/libretro_runtime/desktop_catalog.json',
    *_CORE_MANAGER_FILES,
    *_ON_DEMAND_FILES,
    *(f'services/emulators/{name}.py' for name in (
        'desktop_player', 'direct_handoff', 'libretro_direct', 'managed_archive', 'managed_desktop', 'trial_runtime',
    )),
    *(f'services/libretro_runtime/{name}.py' for name in (
        '__init__', 'abi', 'artifact_staging', 'audio', 'cleanup_diagnostics', 'core',
        'core_acquisition', 'core_profiles', 'core_selection', 'desktop_catalog', 'desktop_entry',
        'desktop_link', 'desktop_recovery', 'desktop_sandbox', 'desktop_wire', 'desktop_worker',
        'environment', 'gameplay_trace', 'input', 'launch_boundary', 'library_admission',
        'library_lease', 'library_manager', 'library_runtime', 'library_stream', 'library_supervisor',
        'linux_backing_store', 'models', 'pcm_resample', 'profiled_protocol', 'profiled_request',
        'protocol', 'save_limits', 'save_storage', 'socket_io', 'video', 'worker_clock',
        'worker_persistence', 'worker_save_transport',
    )),
})

# Exercise the same window construction as app.py. Older archives predate
# create_window and still need their original offline install/rollback path.
_WINDOW_CHECK = """
from PyQt6.QtWidgets import QApplication
import app

qt = QApplication([])
if hasattr(app, 'create_window'):
    from services.emulators.desktop_player import DesktopPlayer
    from services.emulators.managed_archive import resolve_archive
    from services.libretro_runtime import desktop_catalog
    from services.libretro_runtime.desktop_recovery import TrialLease
    from services.libretro_runtime.desktop_sandbox import _runtime
    # Older installed versions only exposed their primary player.
    for route in getattr(desktop_catalog, 'ROUTES', desktop_catalog.PLATFORMS):
        desktop_catalog.entry(route)
    _runtime()
    window = app.create_window()
else:
    from ui.main_window import MainWindow
    window = MainWindow()
if window.shutdown_runtime() is False:
    raise RuntimeError('Application startup check did not shut down cleanly')
window.close()
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _requirement(filename):
    name, version, _ = filename.split('-', 2)
    return name.replace('_', '-') + '==' + version


def wheel_lock(*, include_installer=True):
    return ''.join(
        f'{_requirement(name)} --hash=sha256:{digest}\n'
        for name, (_, digest) in sorted(WHEEL_PINS.items())
        if include_installer or name != PIP_WHEEL
    ).encode('ascii')


def _validate_requirements(data):
    pins = sorted(_requirement(name) for name in WHEEL_PINS if name != PIP_WHEEL)
    if sorted(data.decode('ascii').lower().splitlines()) != pins:
        raise ValueError('Application requirements differ from the reviewed Linux wheels')


def _bounded_file(path, maximum):
    return guard.read(path, maximum)


def _wheel_files(directory):
    files = {}
    with guard.directory(directory) as folder:
        if set(os.listdir(folder.fd)) != set(WHEEL_PINS):
            raise ValueError('Offline wheel directory must contain exactly the reviewed wheels')
        original = guard.scan(folder.fd)
        for name, (size, digest) in WHEEL_PINS.items():
            data = folder.read(name, size, expected=original[name])
            if len(data) != size or sha(data) != digest:
                raise ValueError(f'Wheel does not match reviewed bytes: {name}')
            files['wheels/' + name] = data
        guard.verify_tree(folder.fd, original)
        folder.check()
    return files


def safe_name(name):
    if not isinstance(name, str) or not name or name == '.' or '\0' in name:
        return False
    p=PurePosixPath(name)
    return bool(name) and not p.is_absolute() and '..' not in p.parts and str(p)==name and '\\' not in name


def release_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}',value):
        raise ValueError('Invalid release identifier')
    return value


def atomic(path, payload, *, mode=None):
    with guard.directory(path.parent, create=True) as folder:
        folder.write(path.name, payload, mode=mode, expected=folder.info(path.name), prefix='.release-')


def archive_bytes(files, release, provenance, *, version):
    release_id(release)
    if any(not safe_name(n) or n=='release.json' for n in files):raise ValueError('Invalid payload path')
    manifest={'format':version,'release':release,'target':TARGET,'provenance':provenance,
              'files':{n:sha(v) for n,v in sorted(files.items())}}
    content=dict(files,**{'release.json':(json.dumps(manifest,sort_keys=True,indent=2)+'\n').encode()})
    buffer=io.BytesIO()
    with gzip.GzipFile(fileobj=buffer,mode='wb',mtime=0,filename='') as gz:
        with tarfile.open(fileobj=gz,mode='w') as archive:
            for name,payload in sorted(content.items()):
                info=tarfile.TarInfo(name);info.size=len(payload);info.mode=0o644;info.mtime=0
                archive.addfile(info,io.BytesIO(payload))
    return buffer.getvalue()


def make_archive(files,output,release,provenance,*,version=1):
    data = archive_bytes(files, release, provenance, version=version)
    atomic(Path(output), data)
    return sha(data)


def _pinned_archive(path, expected):
    data = _bounded_file(path, 1024**3 + 16 * 1024**2)
    if not re.fullmatch('[0-9a-f]{64}',expected or '') or sha(data)!=expected:raise ValueError('Release checksum mismatch')
    return data


def _unpack(data):
    files={}
    with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as archive:
        total=0
        for member in archive:
            total+=member.size
            if (not member.isfile() or not safe_name(member.name) or member.name in files
                    or total>1024**3):raise ValueError('Unsafe or oversized release archive')
            files[member.name]=archive.extractfile(member).read()
    manifest=json.loads(files.pop('release.json'))
    if (not isinstance(manifest, dict) or type(manifest.get('format')) is not int
            or manifest['format'] not in (1, 2) or manifest.get('target')!=TARGET):
        raise ValueError('Unsupported release target/format')
    release_id(manifest['release'])
    if manifest.get('files')!={n:sha(v) for n,v in files.items()}:raise ValueError('Release inventory mismatch')
    return manifest,files


def read_archive(path, expected):
    """Inspect a pinned archive offline. This alone never authorizes installation."""
    return _unpack(_pinned_archive(path, expected))


@contextmanager
def _sealed_input(name, data):
    fd = os.memfd_create(name, os.MFD_ALLOW_SEALING | os.MFD_CLOEXEC)
    try:
        if os.write(fd, data) != len(data):
            raise OSError('Incomplete publisher input')
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_SEAL | fcntl.F_SEAL_WRITE |
                    fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK)
        os.lseek(fd, 0, os.SEEK_SET)
        yield fd
    finally:
        os.close(fd)


def _verify_publisher(data, publisher_key, signature):
    """Authenticate the same bytes we will unpack using a separately trusted key."""
    if not publisher_key or not signature:
        raise ValueError('An independent publisher public key and detached signature are required')
    lines = _bounded_file(publisher_key, 4096).splitlines()
    fields = lines[0].split() if len(lines) == 1 else []
    if len(fields) < 2 or fields[0] != b'ssh-ed25519':
        raise ValueError('Expected a single Ed25519 publisher public key')
    key = base64.b64decode(fields[1], validate=True)
    if len(key) != 51 or not key.startswith(b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20'):
        raise ValueError('Invalid Ed25519 publisher key')
    proof = _bounded_file(signature, 16384)
    if (not proof.startswith(b'-----BEGIN SSH SIGNATURE-----\n')
            or not proof.endswith(b'-----END SSH SIGNATURE-----\n')
            or proof.count(b'-----BEGIN SSH SIGNATURE-----') != 1
            or proof.count(b'-----END SSH SIGNATURE-----') != 1):
        raise ValueError('Expected one detached SSH signature')
    # Construct a single exact principal. Never take signer options, patterns,
    # key paths or a trust store from the release or its detached signature.
    signers = b'retrovault ssh-ed25519 ' + base64.b64encode(key) + b'\n'
    with _sealed_input('allowed-signers', signers) as allowed, _sealed_input('archive.sig', proof) as detached:
        result = subprocess.run(
            ['/usr/bin/ssh-keygen', '-Y', 'verify', '-f', f'/proc/self/fd/{allowed}', '-I', 'retrovault',
             '-n', SIGNATURE_NAMESPACE, '-s', f'/proc/self/fd/{detached}'],
            input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            pass_fds=(allowed, detached), cwd='/', env={'PATH': os.defpath, 'LANG': 'C'},
        )
        if result.returncode:
            raise ValueError('Release publisher signature verification failed')
    fingerprint = base64.b64encode(hashlib.sha256(key).digest()).decode().rstrip('=')
    return {'key': 'SHA256:' + fingerprint, 'signature_sha256': sha(proof),
            'namespace': SIGNATURE_NAMESPACE}


def check_publishable(provenance, files):
    """Validate the v2 release contract on both sides of publisher signing."""
    fields = {'source_dirty', 'additional_sources', 'source_commit', 'rvdb_commit',
              'rvdb_source_sha256', 'rvdb_sha256', 'rvdb_omitted_rom_paths'}
    if not isinstance(provenance, dict) or set(provenance) != fields:
        raise ValueError('Incomplete or unexpected release provenance')
    if provenance['source_dirty'] is not False or provenance['additional_sources'] != []:
        raise ValueError('Publication requires clean, fully tracked source')
    for field, length in (('source_commit', 40), ('rvdb_commit', 40), ('rvdb_source_sha256', 64)):
        value = provenance[field]
        if not isinstance(value, str) or len(value) != length or not re.fullmatch('[0-9a-f]+', value):
            raise ValueError('Invalid source identity: ' + field)
    omitted = provenance['rvdb_omitted_rom_paths']
    if type(omitted) is not int or omitted < 0:
        raise ValueError('Invalid RVDB transform receipt')
    if RVDB_PATH not in files or sha(files[RVDB_PATH]) != provenance['rvdb_sha256']:
        raise ValueError('Portable RVDB pin mismatch')
    required = {'app.py', 'scripts/check_startup.py', 'scripts/linux_release.py', 'requirements.txt'}
    required.update(MANAGED_SOURCES)
    manager = sha(files.get('scripts/linux_release.py', b''))
    if manager == _PRIOR_MANAGER:
        required.discard(_GUARD_SOURCE)
    if manager in (_PRIOR_MANAGER, _BEFORE_CORE_MANAGER):
        required.difference_update(_CORE_MANAGER_FILES)
    if manager in (_PRIOR_MANAGER, _BEFORE_CORE_MANAGER, _BEFORE_ON_DEMAND):
        required.difference_update(_ON_DEMAND_FILES)
    if manager in (_PRIOR_MANAGER, _BEFORE_CORE_MANAGER, _BEFORE_ON_DEMAND, _BEFORE_PRIVATE_SOURCE):
        required.discard(_PRIVATE_SOURCE)
    if not required.issubset(files):
        raise ValueError('Incomplete version 2 application')
    for name in files:
        if (name not in TOP and name != WHEEL_LOCK
                and PurePosixPath(name).parts[0] not in ROOTS | {'wheels'}):
            raise ValueError('Unexpected version 2 payload path: ' + name)
    _validate_requirements(files['requirements.txt'])
    if files.get(WHEEL_LOCK) != wheel_lock():
        raise ValueError('Release wheel lock differs from trusted manager')
    wheels = {name for name in files if PurePosixPath(name).parts[0] == 'wheels'}
    if wheels != {'wheels/' + name for name in WHEEL_PINS}:
        raise ValueError('Release wheel inventory mismatch')
    for name, (size, digest) in WHEEL_PINS.items():
        data = files['wheels/' + name]
        if len(data) != size or sha(data) != digest:
            raise ValueError('Release wheel identity mismatch: ' + name)


def authenticate_archive(archive, expected, publisher_key, signature):
    data = _pinned_archive(archive, expected)
    receipt = _verify_publisher(data, publisher_key, signature)
    manifest, files = _unpack(data)
    if manifest['format'] != 2 or set(manifest) != {'format', 'target', 'release', 'files', 'provenance'}:
        raise ValueError('Expected a version 2 release')
    check_publishable(manifest['provenance'], files)
    receipt.update(archive_sha256=expected, release=manifest['release'])
    return manifest, files, receipt


def _application_files(repo):
    tracked = set(subprocess.check_output(['git', 'ls-files', '-z'], cwd=repo).decode().split('\0'))
    files = {}
    required = set(MANAGED_SOURCES)
    # A developer archive can be built before new GUI sources enter Git.
    # Include only these imports, never a recursive copy of untracked files.
    if 'ui/pages/visuals_page.py' in tracked:
        required.update(f'services/game_catalog/{module}.py' for module in (
            '__init__', 'pins', 'thumbnail_pins', 'platforms', 'readers', 'media', 'build',
            'supplement', 'store', 'sync', 'library', 'browse'))
        required.update({'ui/pages/game_catalog.py', 'services/game_catalog/platform_names.json',
                         'services/game_catalog/fronts.json.gz'})
        required.update({'services/media_paks.py', 'ui/pages/media_paks.py', 'ui/widgets/media_preview.py',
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
                         'ui/library/widgets/studio_editors.py', 'ui/library/widgets/studio_assets.py'})
    for name in sorted((tracked | required) - {''}):
        if name in TOP or PurePosixPath(name).parts[0] in ROOTS:
            path = repo / name
            if path.resolve() != path or not path.is_file():
                raise ValueError(f'Missing or linked application source: {name}')
            files[name] = guard.read(path, single=False)
    return files, sorted(required - tracked)


def _portable_bundle(payload):
    """Use the Desktop Trial's portable graph without changing the producer file."""
    graph = json.loads(payload)
    omitted = 0
    for node in graph['nodes'].values():
        metadata = node.get('metadata')
        if isinstance(metadata, dict) and 'rom_path' in metadata:
            del metadata['rom_path']
            omitted += 1
    if omitted:
        payload = (json.dumps(graph, sort_keys=True, separators=(',', ':')) + '\n').encode()
    return payload, omitted


def _checked_bundle(payload, bundle_sha):
    if sha(payload) != bundle_sha:
        raise ValueError('RVDB pin mismatch')
    from services.rvdb import RVDBError, RVDBConsumer
    try:
        RVDBConsumer.decode(payload)
    except RVDBError as error:
        raise ValueError('Invalid producer bundle') from error
    return _portable_bundle(payload)


def check_manager_sources(files):
    for name, trusted in (('scripts/linux_release.py', __file__), (_GUARD_SOURCE, guard.__file__)):
        if files.get(name) != guard.read(trusted, single=False):
            raise ValueError(f'Release manager differs from application source: {name}')


def build(repo,bundle,wheels,output,release,bundle_sha,producer_commit):
    repo=Path(repo).resolve()
    if not re.fullmatch('[0-9a-f]{40}',producer_commit):raise ValueError('Full producer commit required')
    dependencies = _wheel_files(wheels)
    payload, omitted = _checked_bundle(guard.read(bundle, single=False), bundle_sha)
    files, extra_sources = _application_files(repo)
    _validate_requirements(files['requirements.txt'])
    check_manager_sources(files)
    files[RVDB_PATH] = payload
    files[WHEEL_LOCK] = wheel_lock()
    files.update(dependencies)
    provenance={'source_commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=repo,text=True).strip(),
                'source_dirty':bool(extra_sources or subprocess.check_output(['git','status','--porcelain'],cwd=repo)),
                'additional_sources':extra_sources,
                'rvdb_commit':producer_commit, 'rvdb_source_sha256':bundle_sha,
                'rvdb_omitted_rom_paths':omitted, 'rvdb_sha256':sha(payload)}
    return make_archive(files,output,release,provenance,version=2)


def check_host():
    info=platform.freedesktop_os_release()
    if (info.get('ID')!='ubuntu' or info.get('VERSION_ID')!='26.04'
            or platform.machine()!='x86_64' or sys.version_info[:2]!=(3,14)):
        raise ValueError('Requires Ubuntu 26.04 x86-64 with Python 3.14')


def root_path(root):
    root = Path(root).expanduser().absolute()
    if root in (Path.home(), Path('/')) or '..' in root.parts or root.anchor != '/':
        raise ValueError('Use a dedicated non-symlink installation directory')
    return root


@contextmanager
def _ownership(root, create=False):
    with guard.directory(root_path(root), create=create, lock=fcntl.LOCK_EX) as owner:
        name = '.retrovault-release-root'
        marker = owner.info(name)
        if create and marker is None:
            if os.listdir(owner.fd):
                raise ValueError('Installation directory must be empty or owned')
            marker = owner.write(name, MARKER.encode(), expected=None)
            if os.listdir(owner.fd) != [name]:
                raise guard.Changed('Installation directory changed while creating its marker')
        if owner.read(name, len(MARKER), expected=marker) != MARKER.encode():
            raise ValueError('Not a managed installation')
        with guard.locked_file(owner, '.lock', create=create) as check_lock:
            def check():
                check_lock()
                owner.verify(name, marker)

            check()
            yield owner, check


@contextmanager
def owned_root(root, create=False):
    with _ownership(root, create) as (owner, check):
        yield owner.path
        check()


def _state(owner):
    current = owner.info('state.json')
    if current is None:
        return {'current': None, 'previous': None}, None
    state = json.loads(owner.read('state.json', 4096, expected=current))
    if not isinstance(state, dict) or state.keys() != {'current', 'previous'}:
        raise ValueError('Invalid installation state')
    if state['current'] is None or state['previous'] == state['current']:
        raise ValueError('Invalid active release')
    for value in state.values():
        if value is not None:
            release_id(value)
    return state, current


def read_state(root):
    with guard.directory(root_path(root)) as owner:
        return _state(owner)[0]


def _record(parent, name, info):
    if stat.S_ISLNK(info.st_mode):
        return {'link': os.readlink(name, dir_fd=parent)}
    if stat.S_ISDIR(info.st_mode):
        return {'directory': True}
    with guard.regular(parent, name, expected=info) as (stream, _):
        digest = guard.fingerprint(stream.fileno(), info.st_size).hex()
    return {'sha256': digest, 'mode': stat.S_IMODE(info.st_mode)}


def environment_inventory(directory):
    """Record the generated environment without following its interpreter links."""
    with guard.directory(directory) as folder:
        try:
            with folder.child('.venv') as venv:
                entries = {}

                def collect(parent, name, relative, info):
                    entries[relative] = _record(parent, name, info)

                pins = guard.scan(venv.fd, collect)
                guard.verify_tree(venv.fd, pins)
                venv.check()
        except FileNotFoundError as exc:
            raise ValueError('Missing or invalid release environment') from exc
    return entries


def _inspect_version(folder):
    receipt = folder.info('release.json')
    if receipt is None:
        raise ValueError('Missing or invalid release manifest')
    manifest = json.loads(folder.read('release.json', 64 * 1024**2, expected=receipt))
    if not isinstance(manifest, dict) or not isinstance(manifest.get('files'), dict):
        raise ValueError('Invalid installed inventory')
    if (manifest.get('release') != release_id(folder.path.name) or manifest.get('target') != TARGET
            or type(manifest.get('format')) is not int or manifest['format'] not in (1, 2)
            or 'app.py' not in manifest['files']):
        raise ValueError('Invalid installed release identity')
    if manifest['format'] == 2:
        publisher = manifest.get('publisher')
        if (not isinstance(publisher, dict) or publisher.get('namespace') != SIGNATURE_NAMESPACE
                or publisher.get('release') != folder.path.name
                or not re.fullmatch(r'SHA256:[a-zA-Z0-9+/]{43}', str(publisher.get('key')))
                or any(not re.fullmatch('[0-9a-f]{64}', str(publisher.get(f)))
                       for f in ('archive_sha256', 'signature_sha256'))):
            raise ValueError('Invalid installed publisher receipt')

    # Every path has one type and owner. A manifest cannot whitelist arbitrary
    # additions by pointing at a directory, the receipt itself or the venv.
    allowed = set()
    for relative in manifest['files']:
        if (not safe_name(relative) or relative == 'release.json'
                or PurePosixPath(relative).parts[0] == '.venv'):
            raise ValueError('Invalid installed path')
        allowed.update(str(p) for p in PurePosixPath(relative).parents if str(p) != '.')
    application, environment = {}, {}
    recorded = manifest.get('environment')

    def inspect(parent, name, relative, info):
        if relative == 'release.json':
            guard.require(relative, receipt, info)
        elif relative == '.venv' and recorded is not None and stat.S_ISDIR(info.st_mode):
            return
        elif relative.startswith('.venv/') and recorded is not None:
            environment[relative[6:]] = _record(parent, name, info)
        elif relative in manifest['files'] and stat.S_ISREG(info.st_mode):
            application[relative] = _record(parent, name, info)['sha256']
        elif relative not in allowed or not stat.S_ISDIR(info.st_mode):
            raise ValueError('Unexpected installed entry: ' + relative)

    pins = guard.scan(folder.fd, inspect)
    if application != manifest['files'] or 'release.json' not in pins:
        raise ValueError('Installed release differs from manifest')
    if recorded is not None and (environment != recorded or '.venv' not in pins):
        raise ValueError('Installed environment differs from receipt')
    guard.verify_tree(folder.fd, pins)
    folder.check()
    return manifest, pins


def verify_version(directory):
    with guard.directory(directory) as folder:
        return _inspect_version(folder)[0]


@contextmanager
def _interrupt_guard():
    """Defer cancellation until the child handle is owned and through cleanup."""
    pending = None
    original = {}

    def cancel(signum, frame):
        nonlocal pending
        if pending is None:
            pending = signal.Signals(signum).name

    def check():
        if pending:
            raise InterruptedError(f'Installation interrupted by {pending}')

    try:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                handler = signal.getsignal(sig)
                if handler in (signal.SIG_DFL, signal.default_int_handler):
                    original[sig] = signal.signal(sig, cancel)
        yield check
    finally:
        for sig, handler in original.items():
            signal.signal(sig, handler)


def _group_alive(group):
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    return True


def _stop_step(process, failure):
    """Only target our new session's group. Reap the leader even on signal errors."""
    group = process.pid
    if group <= 1 or group == os.getpgrp():
        failure.add_note('Refused to signal an unowned installer process group.')
        return False
    for sig, grace in ((signal.SIGTERM, 2), (signal.SIGKILL, 3)):
        try:
            if process.poll() is not None:
                if not _group_alive(group):
                    return True
                # A surviving child can retain the group after its leader exits.
                # If that PID itself exists again, its identity is no longer ours.
                try:
                    os.getsid(group)
                except ProcessLookupError:
                    pass
                else:
                    failure.add_note(f'Installer PID {group} was reused. No signal sent.')
                    return False
            os.killpg(group, sig)
        except ProcessLookupError:
            pass
        except OSError as error:
            failure.add_note(f'{sig.name} for installer group {group} failed: {error}')
        end = time.monotonic() + grace
        while time.monotonic() < end:
            try:
                if process.poll() is not None and not _group_alive(group):
                    return True
            except OSError as error:
                failure.add_note(f'Installer cleanup readback failed: {error}')
                break
            time.sleep(0.025)
    failure.add_note(f'Could not confirm exit of installer process group {group}.')
    return False


def _run_step(label, command, *, cwd, env, timeout, anchors=None):
    with _interrupt_guard() as check:
        deadline = time.monotonic() + timeout
        process = None
        try:
            check()
            options = {}
            if anchors is not None:
                # Keep argv[0] in the venv for Python prefix discovery, but
                # always execute the trusted host Python. chdir uses the open
                # candidate. A replaced parent cannot redirect these arguments.
                folder, scratch = anchors
                folder.check()
                scratch.check()
                prefix = str(folder.path) + '/'
                command = ['./' + item[len(prefix):] if item.startswith(prefix) else item for item in command]
                cwd = f'/proc/self/fd/{folder.fd}'
                env = {key: value.replace(str(scratch.path), f'/proc/self/fd/{scratch.fd}', 1)
                       if value.startswith(str(scratch.path)) else value for key, value in env.items()}
                if command[-1] == _WINDOW_CHECK and folder.info('services') is not None:
                    # Bind the exact inherited scratch descriptor in this one
                    # subprocess. Older candidates use their original guard.
                    with folder.child('services') as modules:
                        if modules.info('file_guard.py') is not None:
                            command[-1] = (
                                'from services import file_guard as _profile_guard\n'
                                'from contextlib import nullcontext as _empty\n'
                                f'with getattr(_profile_guard, "installer_profile", _empty)({scratch.fd}):\n'
                                + indent(_WINDOW_CHECK, '    '))
                options.update(executable=sys.executable, pass_fds=(folder.fd, scratch.fd))
            process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                       start_new_session=True, **options)
            while process.poll() is None:
                check()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    process.wait(timeout=min(0.1, remaining))
                except subprocess.TimeoutExpired:
                    continue
            check()
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(command, timeout)
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode, command)
            if _group_alive(process.pid):
                raise RuntimeError('Installer step exited with a running descendant')
        except BaseException as failure:
            failure.add_note(f'Installation step: {label}')
            if process is not None:
                try:
                    failure.cleanup_incomplete = not _stop_step(process, failure)
                except BaseException as cleanup:
                    failure.add_note(f'Process cleanup failed: {cleanup}')
                    failure.cleanup_incomplete = True
            raise


def _check_installed_dependencies(directory):
    from importlib.metadata import distributions
    site = directory / '.venv/lib' / ('python' + TARGET['python']) / 'site-packages'
    expected = sorted(_requirement(name) for name in WHEEL_PINS if name != PIP_WHEEL)
    observed = []
    for item in distributions(path=[str(site)]):
        if not item.name or not item.version:
            raise ValueError('Incomplete distribution metadata')
        observed.append(re.sub(r'[-_.]+', '-', item.name.lower()) + '==' + item.version)
    if sorted(observed) != expected:
        raise ValueError('Installed distributions differ from the reviewed runtime')


def _check_wheel_contents(files, environment):
    """Compare site-packages with the signed wheels, never the installed RECORDs."""
    prefix = f'lib/python{TARGET["python"]}/site-packages/'
    installed = {name[len(prefix):]: entry.get('sha256')
                 for name, entry in environment.items()
                 if name.startswith(prefix) and not entry.get('directory')}
    for filename in WHEEL_PINS:
        if filename == PIP_WHEEL:
            continue
        project, version, _ = filename.split('-', 2)
        info = f'{project}-{version}.dist-info/'
        record = info + 'RECORD'
        with zipfile.ZipFile(io.BytesIO(files['wheels/' + filename])) as wheel:
            members = {m.filename for m in wheel.infolist() if not m.is_dir()}
            rows = csv.reader(io.StringIO(wheel.read(record).decode('utf-8')))
            for name, digest, size in rows:
                if name not in members or not safe_name(name):
                    raise ValueError('Unexpected wheel record: ' + name)
                members.remove(name)
                actual = installed.pop(name, None)
                if not actual:
                    raise ValueError('Missing or linked installed dependency: ' + name)
                if name == record:
                    # pip rewrites this one file to describe the installation.
                    continue
                encoded = base64.urlsafe_b64encode(bytes.fromhex(actual)).decode().rstrip('=')
                if digest != 'sha256=' + encoded or size != str(wheel.getinfo(name).file_size):
                    raise ValueError('Installed dependency differs from wheel: ' + name)
            if members:
                raise ValueError('Unrecorded wheel contents: ' + filename)
        if (installed.pop(info + 'INSTALLER', None) != sha(b'pip\n')
                or installed.pop(info + 'REQUESTED', None) != sha(b'')):
            raise ValueError('Unexpected installation metadata: ' + filename)
    if installed:
        raise ValueError('Unapproved site-packages entry: ' + min(installed))


def _check_staged(folder, pins, scratch=None):
    """Only setup's private scratch and generated environment may be new."""
    folder.check()
    actual = guard.scan(folder.fd)
    for relative, original in pins.items():
        if relative != '.':
            guard.require(relative, original, actual.get(relative))
    extras = {'.venv'}
    if scratch is not None:
        scratch.check()
        extras.add(scratch.path.name)
    for entry in actual.keys() - pins.keys():
        if entry.split('/', 1)[0] not in extras:
            raise guard.Changed('Unexpected candidate entry: ' + entry)
    return actual


def _prepare_environment(directory, *, verified_files=None, staged=None):
    with guard.directory(directory) as folder:
        pins = staged if staged is not None else guard.scan(folder.fd)
        guard.verify_tree(folder.fd, pins)
        name = '.setup-' + secrets.token_hex(16)
        with folder.child(name, create=True, exclusive=True) as work:
            def cleanup():
                work.check()
                guard.remove_tree(folder, name, guard.scan(work.fd))

            try:
                _setup_steps(folder, work, pins, verified_files)
            except BaseException as failure:
                if not getattr(failure, 'cleanup_incomplete', False):
                    try:
                        cleanup()
                    except BaseException as secondary:
                        failure.add_note(f'Setup cleanup failed: {secondary}')
                        failure.cleanup_incomplete = True
                raise
            cleanup()


def _setup_steps(folder, work, pins, verified_files):
    directory, scratch = folder.path, work.path
    env = dict(HOME=str(scratch), TMPDIR=str(scratch), PATH=os.defpath, LANG='C.UTF-8',
               PIP_CONFIG_FILE=os.devnull, PIP_DISABLE_PIP_VERSION_CHECK='1',
               PIP_NO_INPUT='1', PIP_NO_INDEX='1', PYTHONDONTWRITEBYTECODE='1',
               PYTHONNOUSERSITE='1', QT_QPA_PLATFORM='offscreen')
    for name in ('CONFIG', 'CACHE', 'DATA', 'STATE'):
        env['XDG_'+name+'_HOME'] = str(scratch/name.lower())
    runtime = scratch/'runtime'
    os.mkdir(runtime.name, mode=0o700, dir_fd=work.fd)
    env['XDG_RUNTIME_DIR'] = str(runtime)
    python = str(directory/'.venv/bin/python')
    create = [sys.executable, '-I', '-B', '-m', 'venv']
    installer = [python, '-I', '-B']
    requirements = directory/'requirements.txt'
    if verified_files is not None:
        # Keep the pinned installer outside site-packages. The application
        # needs no host ensurepip, setuptools or package manager at runtime.
        create.append('--without-pip')
        bootstrap = directory/'wheels'/PIP_WHEEL
        installer.extend([str(bootstrap/'pip'), 'install', '--require-hashes', '--no-compile'])
        requirements = scratch/'runtime.lock'
        lock = work.write(requirements.name, wheel_lock(include_installer=False), expected=None)
    else:
        installer.extend(['-m', 'pip', 'install'])
    installed = None
    created = None

    def check_environment(tree):
        for entry in ('.venv', '.venv/bin', '.venv/lib'):
            item = tree.get(entry)
            if item is None or not stat.S_ISDIR(item.st_mode):
                raise guard.Changed('Missing or linked environment directory: ' + entry)
            if created is not None and guard.inode(item) != guard.inode(created[entry]):
                raise guard.Changed('Replaced environment directory: ' + entry)
        for entry in ('.venv/pyvenv.cfg', '.venv/bin/python'):
            if entry not in tree or (entry.endswith('.cfg') and not stat.S_ISREG(tree[entry].st_mode)):
                raise guard.Changed('Missing or unsafe environment entry: ' + entry)
            if created is not None:
                guard.require(entry, created[entry], tree[entry])
        if installed is not None:
            with folder.child('.venv') as environment:
                guard.verify_tree(environment.fd, installed)

    for label, seconds, command in (
        ('environment', 90, [*create, str(directory/'.venv')]),
        ('offline dependencies', 180, [*installer,
                                       '--no-index', '--no-cache-dir', '--only-binary=:all:',
                                       '--find-links', str(directory/'wheels'),
                                       '-r', str(requirements)]),
        ('startup', 30, [python, '-B', '-m', 'scripts.check_startup']),
        ('window and managed runtime', 45, [python, '-B', '-c', _WINDOW_CHECK]),
    ):
        before = _check_staged(folder, pins, work)
        if created is None:
            folder.verify('.venv', None)
        else:
            check_environment(before)
        check_wheels = verified_files is not None and label == 'offline dependencies'
        if check_wheels:
            work.verify(requirements.name, lock)
            size, digest = WHEEL_PINS[PIP_WHEEL]
            if sha(_bounded_file(bootstrap, size)) != digest:
                raise ValueError('Installer wheel changed before setup')
        _run_step(label, command, cwd=directory, env=env, timeout=seconds, anchors=(folder, work))
        after = _check_staged(folder, pins, work)
        check_environment(after)
        if label == 'environment':
            created = after
        if label == 'offline dependencies':
            with folder.child('.venv') as environment:
                installed = guard.scan(environment.fd)
        if check_wheels:
            _check_wheel_contents(verified_files, environment_inventory(directory))
            _check_installed_dependencies(directory)


_PREVIOUS_LAUNCHER = b'''#!/usr/bin/python3.14 -IB
import json, os, pathlib, re
root = pathlib.Path(__file__).resolve().parent
state = root/'state.json'
if state.is_symlink() or (root/'releases').is_symlink():
    raise SystemExit('Invalid RetroVault installation path')
version = json.loads(state.read_text())['current']
if not isinstance(version, str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,79}', version):
    raise SystemExit('Invalid RetroVault version')
folder = root/'releases'/version
if any(path.is_symlink() for path in (folder, folder/'app.py', folder/'.venv', folder/'.venv/bin')):
    raise SystemExit('Invalid RetroVault version path')
python = str(folder/'.venv/bin/python')
os.execv(python, [python, '-E', '-s', '-B', str(folder/'app.py')])
'''


# A stable, self-contained launcher. It must acquire both shared locks before
# looking up state. Installers take the same locks exclusively. Keep the locks
# in the app process even after exec, without passing them to emulators.
_LAUNCHER = br'''#!/usr/bin/python3.14 -IB
import fcntl, json, os, pathlib, re, stat, sys

def opened(parent, name, directory=False):
    flags = os.O_CLOEXEC | os.O_NOFOLLOW
    if directory:
        return os.open(name, flags | os.O_DIRECTORY, dir_fd=parent)
    handle = os.open(name, flags | os.O_PATH, dir_fd=parent)
    try:
        item = os.fstat(handle)
        if not stat.S_ISREG(item.st_mode) or item.st_nlink != 1:
            raise SystemExit('Invalid RetroVault installation entry')
        return os.open(f'/proc/self/fd/{handle}', os.O_RDONLY | os.O_CLOEXEC)
    finally:
        os.close(handle)

root = opened(None, '/', True)
for part in pathlib.Path(__file__).absolute().parent.parts[1:]:
    parent, root = root, opened(root, part, True)
    os.close(parent)
try:
    fcntl.flock(root, fcntl.LOCK_SH | fcntl.LOCK_NB)
    lock = opened(root, '.lock')
    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
except BlockingIOError:
    raise SystemExit('An installation change is in progress. Try again when it finishes.')
if os.read(opened(root, '.retrovault-release-root'), 128) != b'RetroVault user-local release root v1\n':
    raise SystemExit('Unrecognized RetroVault installation')
state = opened(root, 'state.json')
seen = os.fstat(state)
if seen.st_size > 4096:
    raise SystemExit('Invalid RetroVault state')
version = json.loads(os.read(state, 4097))['current']
if not isinstance(version, str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,79}', version):
    raise SystemExit('Invalid RetroVault version')
folder = opened(opened(root, 'releases', True), version, True)
app = opened(folder, 'app.py')
env = opened(folder, '.venv', True)
binary = opened(env, 'bin', True)
if not os.path.samestat(os.stat('python', dir_fd=binary), os.stat(sys.executable)):
    raise SystemExit('Invalid RetroVault interpreter')
current = os.stat('state.json', dir_fd=root, follow_symlinks=False)
if not os.path.samestat(current, seen) or current.st_ctime_ns != seen.st_ctime_ns:
    raise SystemExit('RetroVault installation changed during launch')
os.fchdir(folder)
for fd in (root, lock, app):
    os.set_inheritable(fd, True)
start = """
import os, runpy, sys
root, lock, app = map(int, sys.argv[1:])
for fd in (root, lock, app):
    os.set_inheritable(fd, False)
sys.path.insert(0, os.getcwd())
sys.argv[1:] = []
runpy.run_path(f'/proc/self/fd/{app}', run_name='__main__')
"""
os.execv(sys.executable, ['./.venv/bin/python', '-IB', '-c', start, str(root), str(lock), str(app)])
'''


def _runnable(folder):
    manifest, pins = _inspect_version(folder)
    if manifest.get('environment') is None:
        raise ValueError('Missing recorded release environment. Legacy release needs review.')
    python = folder.path / '.venv/bin/python'
    if (any(rel not in pins or not stat.S_ISDIR(pins[rel].st_mode) for rel in ('.venv', '.venv/bin'))
            or not python.is_file() or not os.access(python, os.X_OK)):
        raise ValueError('Release environment interpreter is unavailable')
    return manifest, pins


def _launcher(owner, *, optional=False):
    current = owner.info('retrovault')
    if optional and current is None:
        return None
    if (current is None or not current.st_mode & 0o100
            or owner.read('retrovault', len(_LAUNCHER), expected=current)
            not in (_LAUNCHER, _PREVIOUS_LAUNCHER)):
        raise ValueError('Unrecognized launcher. Preserve the installation for review.')
    return current


def _recheck(folder, pins):
    folder.check()
    guard.verify_tree(folder.fd, pins)


@contextmanager
def _selected(root):
    with _ownership(root) as (owner, check):
        state, selected = _state(owner)
        if not state['current']:
            raise ValueError('No valid active release')
        launcher = _launcher(owner)
        with owner.child('releases') as releases, releases.child(state['current']) as active:
            manifest, pins = _runnable(active)
            yield manifest
            _recheck(active, pins)
            owner.verify('state.json', selected)
            owner.verify('retrovault', launcher)
            check()


def verify(root):
    """Check the selected installation without executing the installed code."""
    with _selected(root) as installed:
        return installed['release']


def verify_archive(archive, expected, publisher_key, signature, *, root=None):
    """Optionally anchor the installed files to an external signed archive."""
    manifest, files, receipt = authenticate_archive(archive, expected, publisher_key, signature)
    if root is not None:
        with _selected(root) as installed:
            if installed['release'] != manifest['release']:
                raise ValueError('The signed archive is not the selected release')
            environment = installed.pop('environment')
            if installed != dict(manifest, publisher=receipt):
                raise ValueError('Installed files or receipt differ from the signed archive')
            _check_wheel_contents(files, environment)
        return dict(receipt, installed_files_verified=True)
    return receipt


def _activate(owner, selected, current, previous, check):
    data = (json.dumps({'current': current, 'previous': previous}) + '\n').encode()
    receipt = owner.write('state.json', data, expected=selected, check=check, prefix='.release-')
    if owner.read('state.json', 4096, expected=receipt) != data:
        raise guard.Changed('Installation state differs after publication')


def _discard_candidate(owner, versions, folder, pins, selected, check, failure):
    """Only a still-inactive, unchanged candidate may be discarded."""
    retained = f'Retained candidate for inspection: {folder.path}'
    if getattr(failure, 'cleanup_incomplete', False) or not pins:
        failure.add_note(retained)
        return

    def inactive():
        check()
        versions.check()
        owner.verify('state.json', selected)

    try:
        inactive()
        current = _check_staged(folder, pins)
        if current.keys() != pins.keys():
            # An interrupted environment can contain data we never inventoried.
            # Keep it outside the active release set, with an unguessable name.
            name = '.retained-' + secrets.token_hex(16)
            folder.check()
            guard.rename(versions.fd, folder.path.name, owner.fd, name, guard.NOREPLACE)
            if guard.inode(owner.info(name)) != folder.original:
                raise guard.Changed('Retained candidate changed identity')
            failure.add_note(f'Retained incomplete environment: {owner.path / name}')
            os.fsync(versions.fd)
            os.fsync(owner.fd)
            return
        # Setup creates and removes a private scratch directory. Its parent
        # therefore has new timestamps even when every staged entry is intact.
        guard.remove_tree(versions, folder.path.name, current, check=inactive)
    except BaseException as cleanup:
        failure.add_note(f'Candidate cleanup failed for {folder.path}: {cleanup}')
        failure.add_note(retained)


def install(archive, expected, root, *, publisher_key=None, signature=None, legacy=False):
    check_host()
    if legacy:
        if signature is not None or publisher_key is not None:
            raise ValueError('Legacy installation cannot take publisher controls')
        manifest, files = read_archive(archive, expected)
        if manifest['format'] != 1 or WHEEL_LOCK in files or 'publisher' in manifest:
            raise ValueError('Legacy checksum mode is restricted to version 1')
    else:
        manifest, files, receipt = authenticate_archive(archive, expected, publisher_key, signature)
        manifest['publisher'] = receipt
    required={'app.py','requirements.txt','data/rvdb/rvdb.bundle.json','scripts/check_startup.py'}
    if not required.issubset(files):raise ValueError('Incomplete application release')
    if any(PurePosixPath(name).parts[0] == '.venv' for name in files):
        raise ValueError('A release cannot supply its own installation environment')
    with _ownership(root, create=True) as (owner, check), ExitStack() as held:
        state, selected = _state(owner)
        launcher = _launcher(owner, optional=not state['current'])
        versions = held.enter_context(owner.child('releases', create=not state['current']))
        if state['current']:
            active = held.enter_context(versions.child(state['current']))
            previous, old_pins = _runnable(active)
            if legacy and previous['format'] == 2:
                raise ValueError('Cannot replace a signed installation with a legacy archive')

        def unchanged():
            check()
            owner.verify('retrovault', launcher)
            versions.check()
            if state['current']:
                _recheck(active, old_pins)

        unchanged()
        owner.verify('state.json', selected)
        version = manifest['release']
        if versions.info(version) is not None:
            raise ValueError('Release already installed; choose a new release ID')
        candidate = held.enter_context(versions.child(version, create=True, exclusive=True))
        pins = None
        try:
            initial = (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode()
            pins = guard.populate(candidate, dict(files, **{'release.json': initial}))
            unchanged()
            owner.verify('state.json', selected)
            _prepare_environment(candidate.path, verified_files=None if legacy else files, staged=pins)
            _check_staged(candidate, pins)
            manifest['environment'] = environment_inventory(candidate.path)
            if not legacy:
                _check_wheel_contents(files, manifest['environment'])
            candidate.write('release.json', (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode(),
                            expected=pins['release.json'], check=unchanged)
            verified, final = _runnable(candidate)
            if verified != manifest:
                raise guard.Changed('Installed manifest changed during setup')
            pins = final
            os.fsync(versions.fd)
            owner.verify('state.json', selected)
            if launcher is None:
                # During this write the launcher itself is the guarded destination.
                launcher = owner.write('retrovault', _LAUNCHER, expected=None, mode=0o755, check=check)

            def ready():
                unchanged()
                _recheck(candidate, pins)

            _activate(owner, selected, version, state['current'], ready)
        except BaseException as failure:
            _discard_candidate(owner, versions, candidate, pins, selected, check, failure)
            raise
    return version


def rollback(root):
    with _ownership(root) as (owner, check):
        state, selected = _state(owner)
        if not state['previous']:
            raise ValueError('No previous release')
        launcher = _launcher(owner)
        with owner.child('releases') as versions, versions.child(state['previous']) as target:
            _, pins = _runnable(target)

            def ready():
                check()
                owner.verify('retrovault', launcher)
                _recheck(target, pins)

            _activate(owner, selected, state['previous'], None, ready)
            return state['previous']


def remove(root):
    """Retire only checked release entries. The lock, marker and user data stay."""
    with _ownership(root) as (owner, check), ExitStack() as held:
        _, selected = _state(owner)
        launcher = _launcher(owner, optional=True)
        versions = owner.info('releases')
        if versions is not None:
            with owner.child('releases') as releases:
                guard.require('releases', versions, os.fstat(releases.fd))
                pins = guard.scan(releases.fd)
                for name in os.listdir(releases.fd):
                    with releases.child(name) as version:
                        _inspect_version(version)
                _recheck(releases, pins)
        check()
        retired = {}
        for name, before in (('state.json', selected), ('retrovault', launcher)):
            if before is not None:
                retired[name] = held.enter_context(guard.detached(owner.fd, name, before))

        def check_retired():
            check()
            owner.verify('retrovault', None)
            owner.verify('state.json', None)
            for temporary, info in retired.values():
                owner.verify(temporary, info)

        check_retired()
        if versions is not None:
            guard.remove_tree(owner, 'releases', pins, check=check_retired)
        check_retired()
        for temporary, info in retired.values():
            owner.verify(temporary, info)
            os.unlink(temporary, dir_fd=owner.fd)
        os.fsync(owner.fd)


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('wheel-lock', help='print the reviewed Linux download requirements')
    b=sub.add_parser('build');b.add_argument('--repo',default='.');b.add_argument('--bundle',required=True);b.add_argument('--wheels',required=True);b.add_argument('--output',required=True);b.add_argument('--release',required=True);b.add_argument('--bundle-sha',required=True);b.add_argument('--producer-commit',required=True)
    for name in ('verify-archive', 'install'):
        action = sub.add_parser(name)
        action.add_argument('archive')
        action.add_argument('--sha256', dest='expected', required=True)
        action.add_argument('--publisher-key', help='independently trusted Ed25519 public key file')
        action.add_argument('--signature', help='detached SSH signature over the exact archive')
        action.add_argument('--root', required=name == 'install',
                            help='installation to create or compare to the signed archive')
        if name == 'install':
            action.add_argument('--legacy-sha256-only', dest='legacy', action='store_true',
                                help='only for a separately pinned historical version 1 archive')
    for name in ('verify','rollback','remove'):
        sub.add_parser(name).add_argument('--root',required=True)
    args=vars(p.parse_args());command=args.pop('command')
    try:
        if command == 'wheel-lock':
            sys.stdout.buffer.write(wheel_lock())
            return
        if command=='build':result=build(**args)
        elif command=='verify-archive':
            result = json.dumps(verify_archive(**args), sort_keys=True)
        elif command=='install':result=install(**args)
        elif command=='verify':result=verify(args['root'])
        elif command=='rollback':result=rollback(args['root'])
        else:result=remove(args['root'])
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError,
            tarfile.TarError, zipfile.BadZipFile, csv.Error) as exc:
        p.exit(1, '\n'.join([str(exc), *getattr(exc, '__notes__', ())]) + '\n')
    if result is not None:print(result)


if __name__=='__main__':main()
