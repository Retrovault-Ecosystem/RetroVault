"""Copy software pixels before returning to the core. Native pointers remain trusted."""
import ctypes as C
import sys


def _expand(value, bits):
    return (value << (8 - bits)) | (value >> (2 * bits - 8))


_BLUE = bytes(_expand(byte & 31, 5) for byte in range(256))
_RED = {bits: bytes(_expand((byte >> (bits - 3)) & 31, 5) for byte in range(256))
        for bits in (5, 6)}
_GREEN_LOW = {bits: bytes(_expand(byte >> 5, bits) for byte in range(256))
              for bits in (5, 6)}
_GREEN_HIGH = {bits: bytes(_expand((byte & ((1 << (bits - 3)) - 1)) << 3, bits) for byte in range(256))
               for bits in (5, 6)}


def _rgb_bytes(raw, width, height, pitch, pixel_format):
    bpp = 4 if pixel_format == 1 else 2
    row_bytes = width * bpp
    if pitch != row_bytes:
        raw = b''.join(raw[offset:offset + row_bytes] for offset in range(0, height * pitch, pitch))
    rgb = bytearray(width * height * 3)
    if pixel_format == 1:
        red, green, blue = (2, 1, 0) if sys.byteorder == 'little' else (1, 2, 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = raw[red::4], raw[green::4], raw[blue::4]
    else:
        low, high = (raw[::2], raw[1::2]) if sys.byteorder == 'little' else (raw[1::2], raw[::2])
        bits = 6 if pixel_format == 2 else 5
        rgb[0::3], rgb[2::3] = high.translate(_RED[bits]), low.translate(_BLUE)
        # Each source byte contributes disjoint bits to the expanded green
        # byte. A bulk bitwise OR joins the two byte lanes without carries.
        green = int.from_bytes(low.translate(_GREEN_LOW[bits]), 'little')
        green |= int.from_bytes(high.translate(_GREEN_HIGH[bits]), 'little')
        rgb[1::3] = green.to_bytes(width * height, 'little')
    return bytes(rgb)


class Frames:
    def __init__(self):
        self.format = 0
        self.frame = None
        self.count = 0
        self.duplicates = 0

    def set_format(self, value):
        if value not in (0, 1, 2):
            return False
        self.format = value
        return True

    def refresh(self, pointer, width, height, pitch):
        if pointer == C.c_void_p(-1).value:
            raise ValueError('Hardware framebuffer is prohibited')
        if not pointer:
            if self.frame is None:
                raise ValueError('Duplicate before first video frame')
            self.duplicates += 1
            return
        bpp = 4 if self.format == 1 else 2
        if not (1 <= width <= 1024 and 1 <= height <= 1024 and width*bpp <= pitch <= 4096):
            raise ValueError('Invalid software frame dimensions/pitch')
        raw = C.string_at(pointer, (height-1)*pitch + width*bpp)
        self.frame = (width, height, _rgb_bytes(raw, width, height, pitch, self.format))
        self.count += 1
