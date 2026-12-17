from PyQt6.QtWidgets import (
    QWidget,
    QLabel,
    QVBoxLayout,
)

from zlib import crc32

from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPixmap, QFont, QPainterPath
from PyQt6.QtCore import (
    Qt,
    pyqtSignal,
    QRectF,
)



CARD_SIZES = {"small": (170, 140, 175), "default": (190, 160, 200), "large": (230, 200, 250)}


def short_system(game):
    """Keep familiar short names on compact surfaces, full names in Game info."""
    return {
        'Nintendo Entertainment System': 'NES',
        'Super Nintendo Entertainment System': 'SNES',
        'Sega Mega Drive / Genesis': 'Sega Genesis',
        'Nintendo Game Boy Advance': 'Game Boy Advance',
        'Nintendo Game Boy Color': 'Game Boy Color',
    }.get(str(game.platform), str(game.platform))


class _Line(QLabel):
    """Keep the complete title available to assistive tools and the play bar."""

    def paintEvent(self, event):
        rect = self.contentsRect()
        if self.fontMetrics().horizontalAdvance(self.text()) <= rect.width():
            return super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setPen(self.palette().windowText().color())
            painter.drawText(rect, self.alignment(), self.fontMetrics().elidedText(
                self.text(), Qt.TextElideMode.ElideRight, rect.width()))


# A locally drawn fallback, not a cached substitute for actual cover art.
# Palette order is sky, horizon, sun, distant ridge, silhouette, water.
_COVERS = (
    ('#292555', '#ee7981', '#ffda91', '#984173', '#1b1c46', '#6d4f87'),
    ('#062d45', '#28abb2', '#e3f4be', '#217585', '#062132', '#077289'),
    ('#291852', '#b968ed', '#ffcfb8', '#733bb8', '#1d1743', '#4c3092'),
    ('#0b2756', '#77abff', '#fff1be', '#4169ad', '#0b2048', '#185393'),
    ('#4b203d', '#fa9557', '#ffefbf', '#b95356', '#321532', '#ae4765'),
    ('#122c39', '#6bb396', '#ffeaa8', '#366d66', '#0b2731', '#2d7269'),
)


class CoverLabel(QLabel):
    """Small original pixel landscape when a game has no usable artwork."""
    seed = 0

    def set_missing(self, game):
        title = str(getattr(game, 'name', ''))
        self.seed = crc32(title.encode('utf-8', errors='replace'))
        self.setText('🎮')
        self.setAccessibleName('No cover art for ' + title)
        self.setToolTip('RetroVault placeholder · No cover image found')

    def paintEvent(self, event):
        if self.text() != '🎮':
            return super().paintEvent(event)
        seed = self.seed
        ink, light, sun, hill, near, water = map(QColor, _COVERS[seed % len(_COVERS)])
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            box = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
            width = min(box.width(), box.height() * .8)
            height = width * 1.25
            p.translate(box.center().x()-width/2, box.center().y()-height/2)
            p.scale(width/80, height/100)
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(0, 0, 80, 100), 3.5, 3.5)
            p.setClipPath(shape)
            sky = QLinearGradient(0, 0, 0, 66)
            sky.setColorAt(0, ink)
            sky.setColorAt(1, light)
            p.fillRect(0, 0, 80, 100, sky)
            p.setPen(Qt.PenStyle.NoPen)
            for i in range(19):
                p.fillRect((seed//(i+1)+13*i) % 77 + 1, (19*i+seed//(i+13)) % 34 + 2, 1, 1,
                           QColor(255, 254, 222, 88 + i % 3 * 55))
            cx, cy, r = 22 + (seed//7) % 37, 30 + (seed//113) % 17, 10 + (seed//31) % 7
            p.setBrush(sun)
            p.drawEllipse(cx-r, cy-r, 2*r, 2*r)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            for y in range(cy+2, cy+r, 3):
                p.fillRect(cx-r-1, y, r*2+2, 1, sky)
            skyline = (seed >> 12) % 3
            for layer, color in enumerate((hill, near)):
                stride = 3 if skyline == 1 else 2
                for i in range(0, 81, stride):
                    value = ((seed >> (i % 20)) + i*37 + layer*13) % 23
                    if skyline == 1:
                        y = 37 + value + layer*11
                    else:
                        ridge = abs((i + seed//16 + 11*layer) % 38 - 19)
                        y = 41 + layer*12 + ridge*3//4 + value % 4
                    p.fillRect(i, y, stride, 100-y, color)
                    if skyline == 1 and layer and value % 2 == 0:
                        p.fillRect(i+1, y+2, 1, 2, light)
            if skyline != 1:
                p.fillRect(0, 66, 80, 34, water)
                for y in range(67, 99, 2):
                    span = 4 + (seed//y + 3*y) % 12
                    p.fillRect(cx-span//2 + y % 3, y, span, 1, sun if y < 76 else light)
                    p.fillRect((seed+y*23)%77, y, 10, 1, hill)
                for i in range(0, 80, 2):
                    y = 90 - abs(41-i)//2 + ((i+seed)%7)
                    p.fillRect(i, y, 2, 100-y, near)
            # Keep the library mark legible against water and reflections.
            shade = QLinearGradient(0, 80, 0, 100)
            shade.setColorAt(0, QColor(8, 16, 28, 0))
            shade.setColorAt(1, QColor(8, 16, 28, 221))
            p.fillRect(0, 80, 80, 20, shade)
            # The mark distinguishes the fallback from a box scan.
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QColor(255, 255, 255, 206))
            font = QFont(self.font())
            font.setPixelSize(5)
            font.setBold(True)
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.3)
            p.setFont(font)
            p.drawText(QRectF(0, 85, 80, 14), Qt.AlignmentFlag.AlignCenter, 'RETROVAULT')


class GameCard(QWidget):


    clicked = pyqtSignal()



    def __init__(self, game, card_size="default"):

        super().__init__()


        self.game = game
        self.card_size = card_size
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(str(game.name))
        self.setToolTip(str(game.name) + "\n" + str(game.platform))

        self.setObjectName(
            "LibraryGameCard"
        )


        layout = QVBoxLayout()


        layout.setContentsMargins(10, 11, 10, 10)
        layout.setSpacing(4)
        self.cover = CoverLabel()

        self.cover.setObjectName(
            "LibraryGameCover"
        )


        self.cover.setFixedSize(*CARD_SIZES[card_size][1:])


        self.cover.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )


        self.load_cover()



        self.title = _Line(
            game.name
        )

        self.title.setObjectName(
            "LibraryGameTitle"
        )


        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )



        favorite = ""

        if getattr(
            game,
            "favorite",
            False
        ):

            favorite = " ⭐"



        self.info = _Line(

            f"{short_system(game)} • "
            f"{game.year or ''}"
            f"{favorite}"

        )


        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.info.setObjectName(
            "LibraryGameInfo"
        )


        variants = list(
            getattr(
                self.game,
                "variants",
                [],
            )
            or []
        )

        self.edition_count = QLabel()

        self.edition_count.setObjectName(
            "LibraryGameEditionCount"
        )

        self.edition_count.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        if len(variants) > 1:
            self.edition_count.setText(
                f"{len(variants)} Editions"
            )
            self.edition_count.setVisible(
                True
            )
        else:
            self.edition_count.setText("")
            self.edition_count.setVisible(
                False
            )



        layout.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title.setMinimumWidth(0)
        self.info.setMinimumWidth(0)


        layout.addWidget(
            self.title
        )


        layout.addWidget(
            self.info
        )

        layout.addWidget(
            self.edition_count
        )


        self.setLayout(
            layout
        )



        self.setFixedWidth(CARD_SIZES[card_size][0])
        self._fit_candidate_labels()






    def set_card_size(self, card_size):
        width, cover_width, cover_height = CARD_SIZES[card_size]
        self.card_size = card_size
        self.setFixedWidth(width)
        self.cover.setFixedSize(cover_width, cover_height)
        self.load_cover()
        self._fit_candidate_labels()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_candidate_labels()

    def _fit_candidate_labels(self):
        if not hasattr(self, "title"):
            return
        # Keep approved Default text rendering unchanged. Candidate sizes use
        # bounded labels and tooltips rather than clipping the middle of a title.
        if self.card_size == "default":
            self.title.setText(self.game.name)
            self.title.setToolTip("")
            return
        margins = self.layout().contentsMargins()
        available = max(1, self.width() - margins.left() - margins.right())
        self.title.setText(self.title.fontMetrics().elidedText(
            self.game.name, Qt.TextElideMode.ElideRight, available))
        self.title.setToolTip(self.game.name)

    def load_cover(self):
        self.cover.clear()
        self.cover.setToolTip("")
        self.cover.setAccessibleName("Cover for " + str(self.game.name))


        if getattr(
            self.game,
            "artwork",
            None
        ):


            pixmap = QPixmap(
                self.game.artwork
            )


            if not pixmap.isNull():


                self.cover.setPixmap(

                    pixmap.scaled(

                        self.cover.width(),

                        self.cover.height(),

                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,

                    )

                )


                return



        self.cover.set_missing(self.game)



    def mousePressEvent(self, event):

        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
        else:
            super().mousePressEvent(event)

    def set_selected(self, selected):
        if bool(self.property('selected')) != selected:
            self.setProperty('selected', selected)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()
