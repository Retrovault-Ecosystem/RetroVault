"""Polled RetroPad state for the runtime's two supported player assignments."""

from .abi import RETRO_DEVICE_JOYPAD


_RETRO_DEVICE_ANALOG = 5
_RETRO_DEVICE_POINTER = 6


class Joypad:
    def __init__(self, ports=1):
        if type(ports) is not int or not 1 <= ports <= 2:
            raise ValueError('One or two joypad ports required')
        self._pressed = [0] * ports
        self.stick = self._axes = None
        self.touch = self._point = None
        self._snapshot = tuple(self._pressed)

    def set_button(self, button, down, *, port=0):
        if (type(port) is not int or not 0 <= port < len(self._pressed)
                or type(button) is not int or not 0 <= button < 16 or type(down) is not bool):
            return
        mask = 1 << button
        if down:
            self._pressed[port] |= mask
        else:
            self._pressed[port] &= ~mask

    def clear(self):
        self.stick = None
        self.touch = None
        self._pressed[:] = [0] * len(self._pressed)
        self.poll()

    def poll(self):
        self._axes = self.stick
        self._point = self.touch
        self._snapshot = tuple(self._pressed)

    def polled_mask(self, port=0):
        if type(port) is not int or not 0 <= port < len(self._snapshot):
            raise ValueError('Invalid polled joypad port')
        return self._snapshot[port]

    def state(self, port, device, index, button):
        if (device == _RETRO_DEVICE_ANALOG and port == index == 0
                and button in (0, 1) and self._axes is not None):
            return self._axes[button]
        if device == _RETRO_DEVICE_POINTER and port == 0 and index == 0 and self._point is not None:
            # Libretro uses signed coordinates over both screens. Target
            # pixel centers so that the core's inverse mapping is exact.
            x, y = self._point
            return {0: x * 256 + 128 - 32768, 1: (2*y + 1)*32768//384, 2: 1, 3: 1}.get(button, 0)
        if (device != RETRO_DEVICE_JOYPAD or index != 0 or not 0 <= port < len(self._snapshot)
                or not 0 <= button < 16):
            return 0
        return (self._snapshot[port] >> button) & 1
