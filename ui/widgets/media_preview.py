"""Optional local-only presentations shared by the Library and Media Packs."""
from PyQt6.QtCore import QBuffer, QIODevice, QRect, QSize, Qt, QUrl
from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter
from PyQt6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout,
)

from services.media_paks import DISPLAY_SYSTEMS, THEME_FRAMES, frame_data, frame_dimensions
from ui.themes import PALETTES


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


def _skyline(theme):
    """Draw the two sides of a RetroVault landscape once, outside the game."""
    colors = PALETTES[theme]
    image = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ValueError('Not enough space for a themed frame.')
    night, hill = QColor(colors.ground), QColor(colors.selection)
    light = QColor(colors.accent)
    horizon = QLinearGradient(0, 0, 0, 1080)
    horizon.setColorAt(0, night)
    horizon.setColorAt(.43, hill)
    horizon.setColorAt(.61, light.darker(126))
    horizon.setColorAt(.62, hill)
    horizon.setColorAt(1, night)
    with QPainter(image) as p:
        p.fillRect(image.rect(), horizon)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(132):
            x, y = (71 * i + 31) % 1920, (53 * i + i * i) % 462
            p.fillRect(x, y, 2 + i % 4, 2 + i % 4, light.lighter(114))
        # Striped sun on the left, a small moon above the right ridge.
        p.setBrush(light)
        p.drawEllipse(32, 330, 190, 190)
        p.drawEllipse(1762, 226, 58, 58)
        for line in range(9):
            p.fillRect(32, 424 + line * 12, 190, 2 + line, horizon)
        for side in (0, 1):
            for i in range(36):
                x = i * 8 if side == 0 else 1912 - i * 8
                for j, ink in enumerate((hill, QColor(colors.panel), night)):
                    peak = abs((i + 11 * side + j * 17) % 35 - 18)
                    y = min(678, 408 + j * 67 + (peak + (i * 19 + j) % 4) * 8)
                    p.fillRect(x, y, 8, 678 - y, ink)
            for i in range(50):
                x = (19 * i + i * i) % 246
                p.fillRect(x if not side else 1656 + x, 688 + 7 * i, 10 + i % 11, 3, hill)
        for line in range(19):
            span = 97 - line * 4
            p.fillRect(127 - span // 2 + (line * 7) % 21, 686 + line * 9, span, 4, light)
        p.fillRect(256, 10, 1408, 1060, light)
        p.fillRect(258, 12, 1404, 1056, night)
    return image, (264, 18, 1392, 1044)


class Bezel:
    """Decode once, scale on resize only. The game is drawn last in its original aspect."""

    def __init__(self, data, opening=None):
        size = frame_dimensions(data)
        image = QImage.fromData(data, 'PNG')
        if image.isNull() or (image.width(), image.height()) != size:
            raise ValueError('This frame could not be opened. Check the PNG file.')
        self._prepare(image, opening or _opening(image))

    def _prepare(self, image, opening):
        self.opening = QRect(*opening)
        if self.opening.isEmpty() or not image.rect().contains(self.opening):
            raise ValueError('This frame does not fit the picture.')
        self.image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        self._scaled = QImage()

    @classmethod
    def saved(cls, console, selection):
        if console in DISPLAY_SYSTEMS and selection in THEME_FRAMES:
            frame = cls.__new__(cls)
            frame._prepare(*_skyline(THEME_FRAMES[selection]))
            return frame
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


def _sample(painter, rect, frame, *, console='', hint='', portrait=False):
    """Fit the guide inside the same opening as the game, keeping the cabinet upright."""
    painter.fillRect(rect, Qt.GlobalColor.black)
    screen = frame.paint(painter, rect) if frame is not None else rect
    if screen.isEmpty():
        return
    aspect = .75 if portrait else 4 / 3
    width = min(screen.width(), round(screen.height() * aspect))
    height = min(screen.height(), round(screen.width() / aspect))
    field = QRect(screen.x() + (screen.width() - width) // 2,
                  screen.y() + (screen.height() - height) // 2, width, height)
    painter.setClipRect(field)
    sky = QLinearGradient(0, field.top(), 0, field.bottom())
    sky.setColorAt(0, QColor('#102135'))
    sky.setColorAt(1, QColor('#173c4b'))
    painter.fillRect(field, sky)
    painter.setPen(QColor('#264455'))
    for i in range(1, 16):
        x = field.left() + width * i // 16
        painter.drawLine(x, field.top(), x, field.bottom())
    for i in range(1, 12):
        y = field.top() + height * i // 12
        painter.drawLine(field.left(), y, field.right(), y)
    ink = QColor('#83e1e8')
    length, stroke = max(4, width // 28), max(1, width // 380)
    for x in (field.left(), field.right() + 1 - length):
        for y in (field.top(), field.bottom() + 1 - length):
            painter.fillRect(x, y if y == field.top() else y + length - stroke, length, stroke, ink)
            painter.fillRect(x if x == field.left() else x + length - stroke, y, stroke, length, ink)
    painter.setPen(QColor('#e2f9ff'))
    center = Qt.AlignmentFlag.AlignCenter
    if not console:
        painter.drawText(field, center, 'Game screen')
        return
    font = painter.font()
    font.setBold(True)
    font.setPixelSize(max(16, width // 24))
    painter.setFont(font)
    painter.drawText(field, center, 'RetroVault')
    font.setPixelSize(max(12, width // 58))
    font.setBold(False)
    painter.setFont(font)
    ratio = '3:4' if portrait else '4:3'
    painter.drawText(field.translated(0, height // 15), center, f'{console}   ·   {ratio} preview')
    if painter.fontMetrics().horizontalAdvance(hint) > width - 12:
        hint = hint.replace('      ·      ', '\n')
    painter.drawText(field.translated(0, height * 2 // 5), center, hint)
    bar = max(4, width // 42)
    for i, tone in enumerate(('#70dfcd', '#60baff', '#b49dfe', '#ff8e97', '#f9bb7d', '#ffdf8e')):
        painter.fillRect(field.center().x() + (i - 3) * bar, field.center().y() - height // 10,
                         bar - 1, bar // 2, QColor(tone))


class FullScreenPreview(QDialog):
    """A display-only comparison. It has no settings writer or launch authority."""
    def __init__(self, parent, console, frame, *, portrait=False):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setWindowTitle(f'{console} full-screen preview')
        self.console, self.frame = console, frame
        self.portrait = portrait
        self.show_frame = frame is not None
        self._describe()

    def _describe(self):
        self.hint = 'Esc or click to return'
        if self.frame is not None:
            choice = 'Hide' if self.show_frame else 'Show'
            self.hint = f'F10   {choice} frame      ·      ' + self.hint
        self.setAccessibleDescription(self.hint)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            _sample(painter, self.rect(), self.frame if self.show_frame else None,
                    console=self.console, hint=self.hint, portrait=self.portrait)

    def keyPressEvent(self, event):
        if event.isAutoRepeat():
            return
        if event.key() == Qt.Key.Key_F10 and self.frame is not None:
            self.show_frame = not self.show_frame
            self._describe()
            self.update()
        elif event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_F11, Qt.Key.Key_Return, Qt.Key.Key_Space):
            self.reject()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        self.reject()


class FramePreview(QFrame):
    def __init__(self):
        super().__init__()
        self.frame = None
        self.portrait = False
        self.setMinimumHeight(175)
        self.setAccessibleName('Preview of the frame around a sample screen')

    def set_portrait(self, enabled):
        self.portrait = enabled
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            _sample(p, self.rect(), self.frame, portrait=self.portrait)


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
