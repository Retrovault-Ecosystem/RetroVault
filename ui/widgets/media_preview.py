"""Optional local-only presentations shared by the Library and Media Paks."""
from PyQt6.QtCore import QBuffer, QIODevice, QRect, QSize, Qt, QUrl
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout,
)

from services.media_paks import frame_data, frame_dimensions


def _opening(image):
    """Find one clear central opening, never interpret setup-file geometry."""
    if not image.hasAlphaChannel():
        raise ValueError('This picture has no transparent opening for the game.')
    alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
    w, h, stride = alpha.width(), alpha.height(), alpha.bytesPerLine()
    # Ignore only near-transparent antialiasing. Padded bytes are excluded.
    mask = alpha.constBits().asstring(alpha.sizeInBytes()).translate(b'\0' * 13 + b'\1' * 243)
    middle = (h // 2) * stride
    center = middle + w // 2
    if mask[center]:
        raise ValueError('The middle of this frame covers the game. Choose a PNG with an open center.')
    row = mask[middle:middle+w]
    column = mask[w//2::stride]
    left = row.rfind(b'\1', 0, w//2) + 1
    top = column.rfind(b'\1', 0, h//2) + 1
    right = (row + b'\1').find(b'\1', w//2)
    bottom = (column + b'\1').find(b'\1', h//2)
    if not any(b'\1' in mask[y*stride:y*stride+w] for y in range(h)):
        raise ValueError('The frame picture is completely clear.')
    # Rounded corners are common. Keep shrinking around the same center
    # until the entire game rectangle is unobstructed, with bounded work.
    for step in range(31):
        dx, dy = (right-left) * step // 100, (bottom-top) * step // 100
        x, y, width, height = left + dx, top + dy, right - left - 2*dx, bottom - top - 2*dy
        if width < w * .30 or height < h * .40:
            break
        if all(mask.find(b'\1', line*stride+x, line*stride+x+width) == -1
               for line in range(y, y + height)):
            return x, y, width, height
    raise ValueError('The open area is too small for play. Try a frame with a larger, clear center.')


class Bezel:
    """Decode once, scale on resize only. The game is drawn last in its original aspect."""

    def __init__(self, data, opening=None):
        size = frame_dimensions(data)
        image = QImage.fromData(data, 'PNG')
        if image.isNull() or (image.width(), image.height()) != size:
            raise ValueError('This frame could not be opened. Check the PNG file.')
        self.opening = QRect(*(opening or _opening(image)))
        if self.opening.isEmpty() or not image.rect().contains(self.opening):
            raise ValueError('This frame does not fit the picture.')
        self.image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        self._scaled = QImage()

    @classmethod
    def saved(cls, console, selection):
        return cls(*frame_data(console, selection))

    def paint(self, painter, area):
        fitted = self.image.size().scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio)
        if fitted.isEmpty():
            return area
        canvas = QRect(area.x() + (area.width() - fitted.width()) // 2,
                       area.y() + (area.height() - fitted.height()) // 2,
                       fitted.width(), fitted.height())
        cache_size = fitted.boundedTo(QSize(4096, 4096))
        if self._scaled.size() != cache_size:
            self._scaled = self.image.scaled(cache_size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
        if self._scaled.isNull():
            return area
        painter.drawImage(canvas, self._scaled)
        sx, sy = fitted.width()/self.image.width(), fitted.height()/self.image.height()
        box = self.opening
        screen = QRect(canvas.x() + round(box.x()*sx), canvas.y() + round(box.y()*sy),
                       max(1, round(box.width()*sx)), max(1, round(box.height()*sy)))
        painter.fillRect(screen, Qt.GlobalColor.black)
        return screen.intersected(area)


class FramePreview(QFrame):
    def __init__(self):
        super().__init__()
        self.frame = None
        self.setMinimumHeight(175)
        self.setAccessibleName('Preview of the frame around a sample screen')

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor('#070b10'))
            area = self.frame.paint(p, self.rect()) if self.frame is not None else self.rect()
            # The preview is deliberately not a screenshot of a particular game.
            width = min(area.width(), round(area.height() * 4/3))
            field = QRect(0, 0, width, min(area.height(), round(width * .75)))
            field.moveCenter(area.center())
            p.fillRect(field, QColor('#173041'))
            p.setPen(QColor('#24465a'))
            for i in range(1, 10):
                x, y = field.x() + i*field.width()//10, field.y() + i*field.height()//10
                p.drawLine(x, field.top(), x, field.bottom())
                p.drawLine(field.left(), y, field.right(), y)
            p.setPen(QColor('#d4f3ff'))
            p.drawText(field, Qt.AlignmentFlag.AlignCenter, 'Game screen')


class MoviePreview(QDialog):
    """Feed only the inspected bytes to Qt. No file reopening, URL or playlist."""

    def __init__(self, parent, title, movie):
        payload = movie.read()
        super().__init__(parent)
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PyQt6.QtMultimediaWidgets import QVideoWidget

        self.setWindowTitle('Movie preview')
        self.resize(790, 510)
        box = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setText(str(title))
        self.status.setWordWrap(True)
        self.status.setObjectName('SectionTitle')
        box.addWidget(self.status)
        self.video = QVideoWidget(self)
        box.addWidget(self.video, 1)
        row = QHBoxLayout()
        self.toggle = QPushButton('Pause')
        self.position = QSlider(Qt.Orientation.Horizontal)
        self.position.setRange(0, 0)
        self.position.setAccessibleName('Preview position')
        self.mute = QPushButton('Mute')
        done = QPushButton('Close')
        for widget in (self.toggle, self.position, self.mute, done):
            row.addWidget(widget)
        box.addLayout(row)
        self.device = QBuffer(self)
        self.device.setData(payload)
        if not self.device.open(QIODevice.OpenModeFlag.ReadOnly):
            raise ValueError('The preview could not be opened.')
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(.45)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.player.errorOccurred.connect(self._failed)
        self.player.durationChanged.connect(lambda n: self.position.setMaximum(min(n, 2**31-1)))
        self.player.positionChanged.connect(
            lambda n: self.position.setValue(n) if not self.position.isSliderDown() else None)
        self.position.sliderMoved.connect(self.player.setPosition)
        self.player.playbackStateChanged.connect(
            lambda state: self.toggle.setText('Pause' if state == QMediaPlayer.PlaybackState.PlayingState else 'Play'))
        self.toggle.clicked.connect(lambda: self.player.pause() if self.player.isPlaying() else self.player.play())
        self.mute.clicked.connect(lambda: self.audio.setMuted(not self.audio.isMuted()))
        self.audio.mutedChanged.connect(lambda muted: self.mute.setText('Unmute' if muted else 'Mute'))
        done.clicked.connect(self.accept)
        self.player.setSourceDevice(self.device, QUrl())

    def _failed(self, *args):
        self.status.setText('This movie cannot play here. Try a local MP4 with H.264 video and AAC sound.')
        self.toggle.setEnabled(False)

    def play(self):
        try:
            self.player.play()
            self.exec()
        finally:
            self.player.stop()
            self.player.setSource(QUrl())
            self.device.close()
            self.deleteLater()
