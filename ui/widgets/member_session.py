"""Only public catalog routes go to the private web view. No cookies or credentials come back."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal

from services.emumovies import MEMBER_PACKS, ROOT
from ui.widgets import emumovies_browser


def configure(process, *, collections=False):
    env = QProcessEnvironment()
    system = QProcessEnvironment.systemEnvironment()
    for key in ('HOME', 'USER', 'LOGNAME', 'DISPLAY', 'XAUTHORITY', 'WAYLAND_DISPLAY',
                'XDG_RUNTIME_DIR', 'XDG_SESSION_TYPE', 'XDG_CURRENT_DESKTOP', 'XDG_DATA_DIRS',
                'DBUS_SESSION_BUS_ADDRESS', 'LANG', 'LC_ALL', 'GDK_SCALE', 'GDK_DPI_SCALE'):
        if system.contains(key):
            env.insert(key, system.value(key))
    env.insert('PATH', '/usr/bin:/bin')
    process.setProcessEnvironment(env)
    if not collections:
        process.setStandardInputFile(QProcess.nullDevice())
        process.setStandardOutputFile(QProcess.nullDevice())
    process.setStandardErrorFile(QProcess.nullDevice())


class MemberSession(QObject):
    ready = pyqtSignal()
    completed = pyqtSignal(object)
    closed = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.temporary = TemporaryDirectory(prefix='retrovault-collections-')
        self.state = 'new'
        self.n = 0
        self.folder = None
        self.problem = ''
        self.buffer = bytearray()
        self.process = QProcess(self)
        configure(self.process, collections=True)
        self.process.errorOccurred.connect(self._error)
        self.process.finished.connect(self._finished)
        self.process.readyReadStandardOutput.connect(self._event)
        self.kill_timer = QTimer(self)
        self.kill_timer.setSingleShot(True)
        self.kill_timer.timeout.connect(self.process.kill)

    def start(self):
        self.state = 'opening'
        self.process.start('/usr/bin/python3', ['-IB', str(Path(emumovies_browser.__file__).absolute()),
                                               ROOT, self.temporary.name, 'collections'])

    def request(self, system, kind):
        url = MEMBER_PACKS.get(system, {}).get(kind)
        if self.state != 'idle' or not url or not emumovies_browser.COLLECTION.fullmatch(url):
            raise ValueError('The private session or pack is unavailable.')
        self.n += 1
        self.state = 'waiting'
        command = (url + '\n').encode('ascii')
        if self.process.write(command) != len(command):
            self.stop('Could not open the selected pack.')

    def _event(self):
        if self.state in ('closed', 'stopping'):
            return
        self.buffer.extend(bytes(self.process.read(64)))
        if len(self.buffer) > 40:
            self.stop('Unexpected private window response.')
        elif b'\n' in self.buffer:
            event = bytes(self.buffer)
            self.buffer.clear()
            if self.state == 'opening' and event == b'READY\n':
                self.state = 'idle'
                self.ready.emit()
            elif self.state == 'waiting' and event in (
                    f'FILE {self.n}\n'.encode(), f'SKIP {self.n}\n'.encode()):
                self.state = 'delivered'
                self.folder = Path(self.temporary.name) / str(self.n)
                self.completed.emit(self.folder if event.startswith(b'FILE ') else None)
            else:
                self.stop('The private window did not confirm this pack.')

    def release(self):
        """Called once the reader has closed the current temporary archive."""
        if self.folder is not None:
            if self.folder.exists():
                shutil.rmtree(self.folder)
            self.folder = None
        if self.state == 'delivered':
            self.state = 'idle'
        if self.state == 'closed':
            self.temporary.cleanup()

    def stop(self, problem=''):
        if self.state in ('closed', 'stopping'):
            return
        self.state = 'stopping'
        self.problem = problem
        self.process.closeWriteChannel()
        self.kill_timer.start(2500)

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._finished(4, QProcess.ExitStatus.NormalExit)

    def _finished(self, code, status):
        if self.state == 'closed':
            return
        self.kill_timer.stop()
        if self.state != 'stopping':
            problems = {
                1: 'EmuMovies session closed.',
                3: 'Check that the file is supported, below 4 GB and fits on disk.',
                4: 'The private window needs WebKitGTK 4.1. Use EmuMovies → Choose local file instead.',
            }
            self.problem = ((problems.get(code) if status == QProcess.ExitStatus.NormalExit else None)
                            or 'The private window could not finish. Check access on EmuMovies.')
        self.state = 'closed'
        if self.folder is None:
            try:
                self.temporary.cleanup()
            except OSError:
                self.problem = 'The private download folder could not be cleared.'
        self.closed.emit(self.problem)
