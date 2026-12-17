"""Polled RetroPad state for the runtime's two supported player assignments."""

from .abi import RETRO_DEVICE_JOYPAD


class Joypad:
    def __init__(self, ports=1):
        if type(ports) is not int or not 1 <= ports <= 2:
            raise ValueError('One or two joypad ports required')
        self._pressed = [0] * ports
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
        self._pressed[:] = [0] * len(self._pressed)
        self.poll()

    def poll(self):
        self._snapshot = tuple(self._pressed)

    def polled_mask(self, port=0):
        if type(port) is not int or not 0 <= port < len(self._snapshot):
            raise ValueError('Invalid polled joypad port')
        return self._snapshot[port]

    def state(self, port, device, index, button):
        if (device != RETRO_DEVICE_JOYPAD or index != 0 or not 0 <= port < len(self._snapshot)
                or not 0 <= button < 16):
            return 0
        return (self._snapshot[port] >> button) & 1
