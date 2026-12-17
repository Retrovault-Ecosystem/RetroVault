from unittest import TestCase

from services.libretro_runtime.abi import RETRO_DEVICE_JOYPAD
from services.libretro_runtime.input import Joypad


class JoypadTests(TestCase):
    def state(self, joypad, port, button):
        return joypad.state(port, RETRO_DEVICE_JOYPAD, 0, button)

    def test_two_ports_latch_separate_button_states(self):
        joypad = Joypad(2)
        joypad.set_button(8, True)
        joypad.set_button(15, True, port=1)
        self.assertEqual(self.state(joypad, 0, 8), 0)
        self.assertEqual(self.state(joypad, 1, 15), 0)
        joypad.poll()
        self.assertEqual(self.state(joypad, 0, 8), 1)
        self.assertEqual(self.state(joypad, 1, 15), 1)
        self.assertEqual(self.state(joypad, 0, 15), 0)
        self.assertEqual(self.state(joypad, 1, 8), 0)
        joypad.set_button(8, False)
        self.assertEqual(self.state(joypad, 0, 8), 1)
        joypad.poll()
        self.assertEqual(self.state(joypad, 0, 8), 0)
        self.assertEqual(self.state(joypad, 1, 15), 1)

    def test_focus_loss_clears_pending_and_latched_state(self):
        joypad = Joypad(2)
        joypad.set_button(0, True)
        joypad.poll()
        joypad.set_button(9, True, port=1)
        joypad.clear()
        self.assertEqual(self.state(joypad, 0, 0), 0)
        joypad.poll()
        self.assertEqual(self.state(joypad, 1, 9), 0)

    def test_default_port_and_unsupported_queries(self):
        joypad = Joypad()
        joypad.set_button(15, True, port=1)
        joypad.set_button(16, True)
        joypad.set_button(-1, True)
        joypad.set_button(8, 1)
        joypad.set_button(0, True)
        joypad.poll()
        self.assertEqual(self.state(joypad, 0, 0), 1)
        self.assertEqual(self.state(joypad, 0, 8), 0)
        self.assertEqual(self.state(joypad, 1, 15), 0)
        self.assertEqual(self.state(joypad, 0, 256), 0)
        self.assertEqual(joypad.state(0, RETRO_DEVICE_JOYPAD, 1, 0), 0)
        self.assertEqual(joypad.state(0, 5, 0, 0), 0)

    def test_invalid_port_counts(self):
        for ports in (False, 0, 3, '2'):
            with self.subTest(ports=ports), self.assertRaises(ValueError):
                Joypad(ports)
