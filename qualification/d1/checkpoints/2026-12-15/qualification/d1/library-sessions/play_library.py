"""Exercise Play and the managed save dialog in an isolated Library profile.

The launcher supplies a post-readback ticket. No config key accepts a command,
path to a worker, URL, or launch grant. The local profile has no frontend or cores.
"""
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from threading import get_ident

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))
from services.libretro_runtime.library_admission import CartridgeTemplate, LibraryTicket, canonical, document
from services.libretro_runtime.library_stream import LibraryStream, remaining
from services.libretro_runtime.launch_boundary import hex_digest

REMOTE_SERVER = '/var/lib/retrovault-d1-stage/d1-managed-fceumm-32/snapshot/qualification/d1/managed-deployment/library_server.py'
SLOT = 3


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def pin(raw):
    return sha256(raw).hexdigest() if raw is not None else None


def put(path, raw):
    with path.open('xb') as dst:
        if dst.write(raw) != len(raw):
            raise OSError('Incomplete Library evidence')
        dst.flush()
        os.fsync(dst.fileno())
    require(path.read_bytes() == raw, 'Library evidence readback differs')


def isolated(root, platform):
    for name in ('home', 'config', 'cache', 'data', 'run', 'tmp', 'empty-path', 'cores'):
        (root/name).mkdir(mode=0o700)
    for field, name in [('HOME','home'), ('XDG_CONFIG_HOME','config'), ('XDG_DATA_HOME','data'),
                        ('XDG_CACHE_HOME','cache'), ('XDG_RUNTIME_DIR','run'), ('TMPDIR','tmp'),
                        ('PATH','empty-path')]:
        os.environ[field] = str(root/name)
    for key in ('DISPLAY','WAYLAND_DISPLAY','PULSE_SERVER','DBUS_SESSION_BUS_ADDRESS','RETROARCH_CONFIG',
                'QT_PLUGIN_PATH','QT_QPA_PLATFORM_PLUGIN_PATH','SSH_AUTH_SOCK','XAUTHORITY'):
        os.environ.pop(key, None)
    os.environ.update(QT_QPA_PLATFORM='offscreen', QT_ACCESSIBILITY='0', QT_LINUX_ACCESSIBILITY_ALWAYS_ON='0')
    cfg = root/'config'/'retrovault'
    cfg.mkdir(mode=0o700)
    missing = root/'empty-path'/'retroarch'
    put(cfg/'runtime.json', canonical({'retroarch': {'executable': str(missing),
        'cores': {'directory': str(root/'cores')}}, 'emulation': {'libretro_direct_platforms': [platform]}}))
    require(not missing.exists() and shutil.which('retroarch') is None, 'Unexpected RetroArch in proof environment')
    return missing


class LaunchAudit:
    """Allow just the synchronous Popen and its optional CPython spawn event."""

    def __init__(self, channel, faults, started):
        self.channel = channel
        self.argv = tuple(channel.argv)
        self.faults, self.started = faults, started
        self.spawn_seen = False

    def __call__(self, name, args):
        if name in ('subprocess.Popen', 'os.posix_spawn'):
            allowed = (self.channel.opening_thread == get_ident()
                       and self.channel.used and self.channel.process is None
                       and args[0] == '/usr/bin/ssh' and tuple(args[1]) == self.argv
                       and args[-1] == {'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'})
            if allowed and name == 'subprocess.Popen' and args[2] is None and not self.started:
                self.started.append('/usr/bin/ssh')
                return
            if (allowed and name == 'os.posix_spawn' and self.started == ['/usr/bin/ssh']
                    and not self.spawn_seen):
                self.spawn_seen = True
                return
        elif name not in ('os.exec', 'os.system', 'ctypes.dlopen', 'socket.connect'):
            return
        self.faults.append(name)
        raise RuntimeError('Unexpected Library launch path ' + name)


class SSHChannel:
    """Only the root entry at the read-back guest path may be started."""

    def __init__(self, root, ticket, policy_sha256, config, config_pin, known_hosts, known_pin):
        self.root, self.ticket = root, ticket
        self.files = [(config, config_pin), (known_hosts, known_pin)]
        require(hex_digest(policy_sha256) and config.is_absolute() and known_hosts.is_absolute(), 'Invalid SSH controls')
        self.argv = ['/usr/bin/ssh', '-T', '-F', str(config), 'd1library',
                     '/usr/bin/sudo -n /usr/bin/python3.14 -I -S -B ' + REMOTE_SERVER + ' ' + policy_sha256]
        self.process = None
        self.used = False
        self.opening_thread = None

    def __call__(self, ticket, deadline):
        require(ticket == self.ticket and not self.used, 'Spent or unrelated manager channel')
        self.used = True
        for path, expected in self.files:
            require(path.is_file() and not path.is_symlink() and pin(path.read_bytes()) == expected,
                    'SSH inputs differ')
        remaining(deadline)
        with (self.root/'ssh.stderr').open('xb') as stderr:
            self.opening_thread = get_ident()
            try:
                p = self.process = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=stderr, close_fds=True, bufsize=0, env={'LC_ALL':'C','PATH':'/usr/bin:/bin'})
            finally:
                self.opening_thread = None
        return LibraryStream(p.stdout.fileno(), p.stdin.fileno(), ticket.sha256)

    def settle(self):
        if self.process is None:
            return
        p = self.process
        p.stdin.close()
        try:
            status = p.wait(timeout=150)
            tail = p.stdout.read(1024)
            put(self.root/'ssh-exit.json', canonical({'status':status,'extra_bytes':len(tail or b''),
                                                      'stderr_sha256':pin((self.root/'ssh.stderr').read_bytes())}))
            require(status == 0 and tail == b'' and not (self.root/'ssh.stderr').read_bytes(),
                    'Manager SSH exit, stdout tail or stderr differs')
        finally:
            p.stdout.close()


def exercise(root, store_dir, assembly, policy, connect):
    ticket = LibraryTicket(**policy['ticket'])
    previous = policy['previous']
    meta = document((assembly/'FREEZE.json').read_bytes())
    template = CartridgeTemplate.decode((assembly/'TEMPLATE.json').read_bytes(), ticket.template_sha256)
    ticket.verify_template(template)
    for key in ('candidate_sha256','template_sha256','worker_source_sha256','archive_sha256',
                'runtime_sha256','manifest_sha256'):
        require(meta[key] == getattr(ticket, key), 'Unrelated cartridge assembly ' + key)
    platform = template.request.platform_id
    missing = isolated(root, platform)
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton
    from config import ConfigLoader
    from controllers.game_launch_controller import GameLaunchController
    from services.emulators.models import DIRECT_PLATFORMS
    from services.emulators.session import EmulatorSession
    from services.library.models import Game
    from services.libretro_runtime.core_selection import select_direct_candidate, ResolvedContent
    from services.libretro_runtime.library_lease import EditionLease
    from services.libretro_runtime.library_manager import AdmittedLibraryAuthority
    from services.libretro_runtime.library_runtime import ManagedLibraryRuntime
    from services.libretro_runtime.save_storage import DirectSaveBinding, DirectSaveStore
    from services.presentation.hardware_runtime import HardwareRuntimeOrchestrator
    from services.presentation.hardware_state import HardwareIndicatorPolicy
    from services.presentation.process_lifecycle import ProcessLifecycleAdapter
    from services.retroarch.launcher import RetroArchLauncher
    from ui.library.details.game_details import GameDetails
    from ui.library.widgets.save_manager import ManagedSaveStates
    app = QApplication.instance() or QApplication([])
    events, faults, subprocesses = [], [], []
    def event(kind, **fields):
        row = dict(kind=kind, monotonic_ns=time.monotonic_ns(), **fields)
        put(root/f'{len(events):02}-{kind}.json', canonical(row))
        events.append(row)

    if isinstance(connect, SSHChannel):
        sys.addaudithook(LaunchAudit(connect, faults, subprocesses))
    store = DirectSaveStore(store_dir/'saves')
    authority = AdmittedLibraryAuthority(ticket, template, connect=connect, lease=EditionLease(store_dir/'leases'))
    runtime = ManagedLibraryRuntime(authority, save_store=store)
    session = EmulatorSession(RetroArchLauncher(executable=str(missing)), managed_libretro=runtime)
    controller = GameLaunchController(launcher=session, config_loader=ConfigLoader())
    controller.process_lifecycle = ProcessLifecycleAdapter(HardwareRuntimeOrchestrator(HardwareIndicatorPolicy()), session)
    played = []
    details = GameDetails(launch_controller=controller, played_handler=lambda game: played.append(game.local_file_id))
    edition = meta['edition']
    content = Path(edition['rom'])
    actual = pin(content.read_bytes())
    require(actual == template.request.content_sha256 and content.stat().st_size == template.content_bytes,
            'Library selection has drifted')
    candidate = select_direct_candidate(platform, edition, ResolvedContent(str(content), '', str(content), actual),
                                        template.request.selected_core)
    require(candidate.sha256 == ticket.candidate_sha256, 'Selected edition differs from approval')
    game = Game('Library save diagnostic', dict(DIRECT_PLATFORMS)[platform], 2026, 'Diagnostic',
                candidate.profile.core_id, rom=str(content), rvdb_platform_id=platform,
                local_file_id=edition['local_file_id'])
    def check_files(save_binding):
        return {'sram_sha256': pin(store.load(save_binding,'sram')),
                'state_sha256': pin(store.load(save_binding,'state',slot=SLOT))}
    def unexpected(exc_type, exc, traceback):
        faults.append(exc_type.__name__ + ' ' + str(exc)[:300])
    sys.excepthook = unexpected
    button = 'Load State' if previous else 'Save State'
    result = []
    def modal():
        dialog = app.activeModalWidget()
        if dialog is None:
            return
        try:
            if isinstance(dialog, QMessageBox):
                raise RuntimeError(dialog.text())
            require(isinstance(dialog, ManagedSaveStates) and not result and dialog.owner is session.active_process,
                    'Unexpected save dialog or owner')
            dialog.slot.setValue(SLOT)
            target, = [w for w in dialog.findChildren(QPushButton) if w.text() == button]
            target.click()
            result.append(dialog.status.text())
        except Exception as error:
            faults.append(str(error))
        finally:
            dialog.accept()
    timer = QTimer(details)
    timer.timeout.connect(modal)
    timer.start(10)
    try:
        details.show_game(game)
        details.show()
        require('Managed Libretro' in details.launch_button.text() and details.launch_button.isEnabled(),
                'No managed Play action for the selected game')
        event('play', ticket=ticket.sha256, platform=platform, core=candidate.core.sha256,
              content=actual, edition=candidate.local_file_id, retroarch=shutil.which('retroarch'))
        details.launch_button.click()
        require(not faults and played == [candidate.local_file_id] and details._launch_session_active
                and session.managed_libretro_running(edition_ids={candidate.local_file_id})
                and session.active_process is runtime.active_process,
                [details.launch_status.text(), runtime.last_error, faults])
        run = session.active_process
        binding = DirectSaveBinding.from_profiled_plan(candidate, run.plan, expected_plan_sha256=run.plan_sha256)
        before = check_files(binding)
        require(before == {k:previous[k] if previous else None for k in before}, 'Save store changed before play')
        event('playing', binding=run.bound, startup=before, save_binding=asdict(binding),
              backend=controller.last_result['backend'], played=played)
        def checkpoint(phase):
            target = {'worker_pid':run.worker_pid, 'plan_sha256':run.plan_sha256, 'phase':phase}
            end = time.monotonic_ns()+8_000_000_000
            run._stream.send('CHECKPOINT', target, end)
            _, fields, _ = run._stream.receive({'OBSERVED'}, end)
            proof_pin = fields.pop('evidence_sha256')
            require(canonical(fields) == canonical(target) and hex_digest(proof_pin),
                    'Missing or unrelated guest observation')
            event(phase, receipt_sha256=proof_pin)
        checkpoint('before')
        event('request', operation=button, slot=SLOT, worker_pid=run.worker_pid)
        details.save_button.click()
        require(not faults and result == ['Save state restored.' if previous else 'Save state stored.'],
                [faults, result, runtime.last_error])
        after = check_files(binding)
        require(after['sram_sha256'] == before['sram_sha256'] and hex_digest(after['state_sha256'])
                and (not previous or after == before), 'Unexpected save change while playing')
        event('state', operation=button, slot=SLOT, result=result[0], **after)
        checkpoint('after')
        require(session.stop(), 'No owned stop acknowledgment')
        event('stop')
        deadline = time.monotonic()+120
        while session.process_running():
            require(time.monotonic() < deadline and not runtime.last_error, runtime.last_error or 'Teardown deadline')
            time.sleep(.015)
        require(not runtime.last_error and not faults and run.read_save_finalization() is not None,
                [runtime.last_error, faults])
        final = check_files(binding)
        require(hex_digest(final['sram_sha256']) and final['state_sha256'] == after['state_sha256']
                and (not previous or final == before), 'Unexpected terminal cartridge or state readback')
        event('published', **final, release=asdict(run.read_save_finalization()),
              received=run._stream.received, sent=run._stream.sent)
        session.shutdown()
        require(not session.process_running() and not shutil.which('retroarch') and not faults, 'Unsettled session')
        if isinstance(connect, SSHChannel):
            require(subprocesses == ['/usr/bin/ssh'], 'Unexpected process list')
        return dict(events=events, ticket=ticket.sha256, started=subprocesses, faults=faults, **final)
    except BaseException as error:
        event('failure', error=repr(error)[:1024], last_error=runtime.last_error, faults=faults)
        raise
    finally:
        timer.stop()
        details.close()
        app.processEvents()


def main(control, expected):
    os.umask(0o077)
    raw = control.read_bytes()
    require(pin(raw) == expected and sys.flags.isolated, 'Use isolated Python with pinned controls')
    spec = document(raw)
    root = control.parent/'library-ui'
    root.mkdir(mode=0o700)
    assembly = Path(spec['assembly'])
    require(pin((assembly/'SEALED.json').read_bytes()) == spec['seal_sha256'], 'Assembly seal differs')
    policy_path = control.parent/'library.json'
    policy = document(policy_path.read_bytes())
    require(pin(canonical(policy)) == spec['policy_sha256'], 'Unbound launch policy')
    channel = SSHChannel(root, LibraryTicket(**policy['ticket']), spec['policy_sha256'],
                         Path(spec['ssh']), spec['ssh_sha256'], Path(spec['known']), spec['known_sha256'])
    try:
        receipt = exercise(root, Path(spec['store']), assembly, policy, channel)
    finally:
        channel.settle()
    put(root/'ui-receipt.json', canonical(receipt))


if __name__ == '__main__':
    main(Path(sys.argv[1]), sys.argv[2])
