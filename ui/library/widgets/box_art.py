"""Rotate actual cover scans in perspective, including on the software Qt backend."""
from math import cos, radians, sin
from hashlib import sha256
from pathlib import Path

from PyQt6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import (QColor, QImage, QImageReader, QLinearGradient, QPainter, QPen,
                         QPixmap, QPolygonF, QRadialGradient, QTransform)
from PyQt6.QtWidgets import QWidget

from services import file_guard
from services.artwork.collection import FORMATS, MANAGED, MAX_BYTES, face_set, valid_dimensions


def picture(path, size):
    path = Path(path)
    if path.suffix.lower() not in FORMATS or not path.is_file():
        return QImage()
    if path.parent.name == 'pictures' and path.parent.parent.name == MANAGED:
        try:
            raw = file_guard.read(path, limit=MAX_BYTES)
        except (OSError, ValueError):
            return QImage()
        if sha256(raw).hexdigest() != path.stem:
            return QImage()
        source = QBuffer()
        source.setData(raw)
        source.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(source)
    else:
        reader = QImageReader(str(path))
    reader.setAutoDetectImageFormat(False)
    reader.setFormat(path.suffix.lower()[1:].encode())
    reader.setAutoTransform(True)
    actual = reader.size()
    if not valid_dimensions(actual.width(), actual.height()):
        return QImage()
    fitted = actual.scaled(size, Qt.AspectRatioMode.KeepAspectRatio)
    if fitted.isEmpty():
        return QImage()
    if fitted.width() < actual.width():
        reader.setScaledSize(fitted)
    image = reader.read()
    if image.isNull():
        return image
    return image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _texture(label):
    surface = QImage(500, 670, QImage.Format.Format_RGB32)
    surface.fill(QColor('#172435'))
    with QPainter(surface) as p:
        p.setPen(QPen(QColor('#364e62'), 2))
        p.drawRect(21, 21, 458, 628)
        p.drawRect(28, 28, 444, 614)
        p.setPen(QColor('#96b4c9'))
        font = p.font()
        font.setPixelSize(24)
        font.setBold(True)
        p.setFont(font)
        p.drawText(surface.rect(), Qt.AlignmentFlag.AlignCenter, label)
    return surface


def _polygon(painter, polygon, image, color, shade):
    painter.save()
    painter.setBrush(QColor(color))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawPolygon(polygon)
    if image and not image.isNull():
        w, h = image.width(), image.height()
        source = QPolygonF([QPointF(), QPointF(w, 0), QPointF(w, h), QPointF(0, h)])
        transform = QTransform()
        if QTransform.quadToQuad(source, polygon, transform):
            painter.save()
            painter.setWorldTransform(transform, True)
            painter.drawImage(QPointF(), image)
            painter.restore()
    shine = QLinearGradient(polygon[0], polygon[1])
    shine.setColorAt(0, QColor(240, 250, 255, 58))
    shine.setColorAt(.027, QColor(12, 20, 32, 38))
    shine.setColorAt(.24, QColor(255, 255, 245, 8))
    shine.setColorAt(.97, QColor(4, 8, 16, shade))
    shine.setColorAt(1, QColor(5, 9, 14, shade + 42))
    painter.setBrush(shine)
    painter.setPen(QPen(QColor(233, 248, 255, 63), .85))
    painter.drawPolygon(polygon)
    painter.restore()


class Box:
    """A rigid six-face box. Each visible face has its own planar projection."""

    def __init__(self, pictures, selected, bound, *, thumb=False):
        faces = face_set(pictures, selected)
        self.images = {side: picture(item.path, bound) if item else QImage()
                       for side, item in faces.items() if not thumb or side != 'back'}
        self.missing = {side for side, img in self.images.items() if img.isNull()}
        good = next((v for k, v in self.images.items() if k != 'spine' and not v.isNull()), None)
        self.ratio = max(.50, min(1.75, good.width() / good.height())) if good is not None else .74
        if not thumb:
            for k in self.missing & {'front', 'back'}:
                self.images[k] = _texture('No ' + k + ' cover')

    def draw(self, p, rect, angle):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        theta = radians(angle)
        c, s = cos(theta), sin(theta)
        # Coordinates normalized to a unit height. Camera looks down slightly.
        w, h, d = self.ratio * .5, .5, .074
        scale = min(rect.width() / (2 * w + .18), rect.height() / (1.12 + .09 * w))
        center = rect.center()
        tilt = radians(6)

        def project(x, y, z):
            x, z = x * c + z * s, z * c - x * s
            y, z = y * cos(tilt) + z * sin(tilt), z * cos(tilt) - y * sin(tilt)
            k = scale * 6 / (6 - z)
            return QPointF(center.x() + x * k, center.y() + y * k)

        def face(side, vertices, base, dim):
            pts = QPolygonF([project(*v) for v in vertices])
            a, b = pts[1] - pts[0], pts[3] - pts[0]
            if a.x() * b.y() - a.y() * b.x() > .1:
                _polygon(p, pts, self.images.get(side), base, dim)

        face('top', [(-w, -h, -d), (w, -h, -d), (w, -h, d), (-w, -h, d)], '#8492a3', 40)
        face('spine', [(-w, -h, -d), (-w, -h, d), (-w, h, d), (-w, h, -d)], '#294461', 75)
        face('edge', [(w, -h, d), (w, -h, -d), (w, h, -d), (w, h, d)], '#293346', 80)
        face('back', [(w, -h, -d), (-w, -h, -d), (-w, h, -d), (w, h, -d)], '#131e2b', 12)
        face('front', [(-w, -h, d), (w, -h, d), (w, h, d), (-w, h, d)], '#131e2b', 12)
        p.restore()


def box_thumbnail(game, size):
    active = next((p for p in game.artwork_items if p.path == game.artwork), None)
    box = Box(game.artwork_items, active, size, thumb=True)
    if 'front' in box.missing:
        return QPixmap()
    result = QPixmap(size)
    result.fill(Qt.GlobalColor.transparent)
    with QPainter(result) as painter:
        box.draw(painter, QRectF(result.rect()), 27)
    return result


class ArtView(QWidget):
    angle_changed = pyqtSignal(int)

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(180, 220)
        self.setAccessibleName('Artwork viewer')
        self.box, self.image = None, QImage()
        self.angle, self.zoom = 27, 1
        self.drag = None
        self.offset = QPointF()

    def choose(self, images, selected, rotating):
        self.zoom = 1
        self.offset = QPointF()
        bound = QSize(2048, 2048)
        self.box = Box(images, selected, bound) if rotating else None
        self.image = picture(selected.path, bound) if selected and not rotating else QImage()
        self.setAccessibleDescription('Drag or use arrow keys to rotate the box.' if self.box else
                                      'Use the mouse wheel or + and − to zoom. Drag to pan.')
        self.setCursor(Qt.CursorShape.OpenHandCursor if self.box else Qt.CursorShape.ArrowCursor)
        self.update()

    def turn(self, angle):
        self.angle = round(angle) % 360
        self.angle_changed.emit(self.angle)
        self.update()

    def magnify(self, more):
        self.zoom = max(1, min(5, self.zoom + (.5 if more else -.5)))
        if self.zoom == 1:
            self.offset = QPointF()
        self.setCursor(Qt.CursorShape.OpenHandCursor if self.zoom > 1 else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        self.drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor if self.box or self.zoom > 1 else Qt.CursorShape.ArrowCursor)

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            delta = event.position() - self.drag
            self.drag = event.position()
            if self.box:
                self.turn(self.angle + 360 * delta.x() / self.width())
            elif self.zoom > 1:
                self.offset += delta
                self.update()

    def wheelEvent(self, event):
        direction = event.angleDelta().y()
        if self.box:
            self.turn(self.angle + (12 if direction > 0 else -12))
        else:
            self.magnify(direction > 0)

    def keyPressEvent(self, event):
        key = event.key()
        if self.box and key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.turn(self.angle + (15 if key == Qt.Key.Key_Right else -15))
        elif self.box and key in (Qt.Key.Key_Home, Qt.Key.Key_End):
            self.turn(0 if key == Qt.Key.Key_Home else 180)
        elif not self.box and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self.magnify(key != Qt.Key.Key_Minus)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        area = QRectF(self.rect())
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            glow = QRadialGradient(area.center(), max(area.width(), area.height()) * .7)
            glow.setColorAt(0, QColor('#233b50'))
            glow.setColorAt(1, QColor('#070e18'))
            p.setBrush(glow)
            p.setPen(QPen(QColor('#22374c'), 1))
            p.drawRoundedRect(area.adjusted(.5, .5, -.5, -.5), 12, 12)
            if self.box:
                self.box.draw(p, area.adjusted(12, 12, -12, -12), self.angle)
            elif not self.image.isNull():
                size = self.image.size().scaled(self.size() - QSize(22, 22), Qt.AspectRatioMode.KeepAspectRatio)
                target = QRectF(0, 0, size.width() * self.zoom, size.height() * self.zoom)
                limit_x = max(0, (target.width() - self.width()) / 2)
                limit_y = max(0, (target.height() - self.height()) / 2)
                self.offset = QPointF(min(limit_x, max(-limit_x, self.offset.x())),
                                      min(limit_y, max(-limit_y, self.offset.y())))
                target.moveCenter(area.center() + self.offset)
                p.setClipRect(area.adjusted(1, 1, -1, -1))
                p.drawImage(target, self.image)
            else:
                p.setPen(QColor('#bbcede'))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, 'Picture unavailable')
