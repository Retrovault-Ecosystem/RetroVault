"""Keep the Library responsive while opening a large, compressed disk set."""

from PyQt6.QtCore import QEventLoop, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QProgressBar, QVBoxLayout

from services.library.discovery import DiscoveryCancelled, DiscoveryControl


class _OpenDisks(QThread):
    progress = pyqtSignal(object)

    def __init__(self, work):
        super().__init__()
        self.work = work
        self.control = DiscoveryControl(self.progress.emit)
        self.ready = False
        self.error = None

    def run(self):
        try:
            self.work(self.control)
            self.control.check()
            self.ready = True
        except DiscoveryCancelled:
            pass
        except Exception as error:
            self.error = error


class _Progress(QDialog):
    def __init__(self, worker, parent):
        super().__init__(parent)
        self.setWindowTitle('RetroVault · Opening game')
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.control = worker.control
        self.cancelled = False
        self.label = QLabel('Checking game files…')
        worker.progress.connect(self._progress)
        bar = QProgressBar()
        bar.setMinimumWidth(320)
        bar.setRange(0, 0)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(bar)
        layout.addWidget(QLabel('Your original disks stay in place.'))
        layout.addWidget(self.buttons)

    def _progress(self, update):
        if not self.cancelled and update.phase == 'Preparing game files':
            self.label.setText(f'Preparing game file {update.count}…')

    def reject(self):
        # Wait for the extractor and its partial file to settle before returning.
        self.cancelled = True
        self.control.cancel()
        self.buttons.setEnabled(False)
        self.label.setText('Cancelling…')


def prepare_disks(parent, work):
    worker = _OpenDisks(work)
    progress = _Progress(worker, parent)
    loop = QEventLoop()
    worker.finished.connect(loop.quit)
    display = QTimer(progress)
    display.setSingleShot(True)
    display.timeout.connect(progress.show)
    display.start(250)
    worker.start()
    try:
        loop.exec()
    finally:
        display.stop()
        if not worker.isFinished():
            progress.reject()
        worker.wait()
        progress.hide()
        progress.deleteLater()
    if worker.error is not None:
        raise ValueError(f'Could not open this disk set. {worker.error}') from worker.error
    return worker.ready and not progress.cancelled
