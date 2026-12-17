"""RetroVault desktop palettes. Game pixels and system status colors stay unchanged."""
from dataclasses import dataclass
import re

from PyQt6.QtGui import QColor


@dataclass(frozen=True)
class Palette:
    name: str
    hint: str
    ground: str
    panel: str
    accent: str
    selection: str
    hue: int
    saturation: float


PALETTES = {
    'midnight': Palette('Midnight', 'Deep navy and ice blue', '#0b1119', '#101b29', '#55c7e8', '#133955', 210, 1),
    'lagoon': Palette('Lagoon', 'Petrol and sea glass', '#081715', '#102522', '#67e1c5', '#114438', 167, .87),
    'violet': Palette('Afterglow', 'Plum and soft lilac', '#130e1d', '#20182f', '#c6adff', '#412e62', 264, .91),
    'ember': Palette('Ember', 'Espresso and apricot', '#19120f', '#281d18', '#ffb278', '#56341f', 24, .77),
}
_HEX = re.compile(r'#[\da-fA-F]{6}\b')


def themed(sheet, key):
    if key == 'midnight' or key not in PALETTES:
        return sheet
    palette = PALETTES[key]
    tokens = {
        '#0b1119': palette.ground, '#101b29': palette.panel,
        '#55c7e8': palette.accent, '#133955': palette.selection,
    }

    def tone(match):
        value = match[0].lower()
        if value not in tokens:
            hue, sat, light, _ = QColor(value).getHslF()
            if 178 <= hue * 360 <= 239 or (sat < .15 and light < .60):
                saturation = max(.10, sat * palette.saturation)
                value_for_theme = QColor.fromHslF(palette.hue / 360, saturation, light).name()
                tokens[value] = value_for_theme
            else:
                tokens[value] = value
        return tokens[value]

    return _HEX.sub(tone, sheet)
