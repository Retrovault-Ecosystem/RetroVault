import ctypes
import sys
from unittest import TestCase

from services.libretro_runtime.video import Frames, _rgb_bytes


def channel(value, bits):
    return (value << (8 - bits)) | (value >> (2 * bits - 8))


class VideoPixelTests(TestCase):
    def test_every_rgb1555_and_rgb565_word_matches_reference(self):
        raw = b''.join(word.to_bytes(2, sys.byteorder) for word in range(65536))
        for pixel_format, bits in ((0, 5), (2, 6)):
            with self.subTest(pixel_format=pixel_format):
                expected = bytes(component for pixel in range(65536) for component in (
                    channel((pixel >> (5 + bits)) & 31, 5),
                    channel((pixel >> 5) & ((1 << bits) - 1), bits),
                    channel(pixel & 31, 5),
                ))
                self.assertEqual(_rgb_bytes(raw, 256, 256, 512, pixel_format), expected)

    def test_all_formats_ignore_padding_and_copy_before_return(self):
        for pixel_format, size, white, red, blue in (
            (0, 2, 0x7fff, 0x7c00, 0x001f),
            (1, 4, 0xaaffffff, 0xbbff0000, 0xcc0000ff),
            (2, 2, 0xffff, 0xf800, 0x001f),
        ):
            with self.subTest(pixel_format=pixel_format):
                first = white.to_bytes(size, sys.byteorder) + red.to_bytes(size, sys.byteorder)
                second = blue.to_bytes(size, sys.byteorder) + bytes(size)
                buffer = ctypes.create_string_buffer(first + b'pad' + second)
                frames = Frames()
                self.assertTrue(frames.set_format(pixel_format))
                frames.refresh(ctypes.addressof(buffer), 2, 2, size * 2 + 3)
                ctypes.memset(ctypes.addressof(buffer), 0, ctypes.sizeof(buffer))
                self.assertEqual(frames.frame, (2, 2, bytes.fromhex('ffffffff00000000ff000000')))
                original = frames.frame
                frames.refresh(None, 2, 2, size * 2 + 3)
                self.assertIs(frames.frame, original)
                self.assertEqual((frames.count, frames.duplicates), (1, 1))

    def test_invalid_inputs_leave_last_frame_intact(self):
        frames = Frames()
        with self.assertRaisesRegex(ValueError, 'Duplicate before first'):
            frames.refresh(None, 1, 1, 2)
        frames.refresh(ctypes.addressof(ctypes.create_string_buffer(2)), 1, 1, 2)
        original = frames.frame
        with self.assertRaisesRegex(ValueError, 'Invalid software frame'):
            frames.refresh(1, 2, 1, 2)
        with self.assertRaisesRegex(ValueError, 'Hardware framebuffer'):
            frames.refresh(ctypes.c_void_p(-1).value, 1, 1, 2)
        self.assertIs(frames.frame, original)
        self.assertEqual((frames.count, frames.duplicates), (1, 0))
