import ctypes
from types import SimpleNamespace
from unittest import TestCase

from services.libretro_runtime.abi import Geometry
from services.libretro_runtime.environment import Environment
from services.libretro_runtime.video import Frames


class GeometryTests(TestCase):
    request = SimpleNamespace(system_directory='/d1/system', save_directory='/d1/save')

    def test_fixed_worker_rejects_geometry_and_full_av_updates(self):
        environment = Environment(self.request, Frames())
        for command in (32, 37):
            with self.assertRaisesRegex(ValueError, 'outside the fixed D1 session'):
                environment.callback(command, 0)

    def test_opted_in_worker_copies_only_viewport_fields(self):
        updates = []
        environment = Environment(self.request, Frames(), update_geometry=lambda *value: updates.append(value))
        geometry = Geometry(320, 224, 0, 0, 1.25)
        self.assertTrue(environment.callback(37, ctypes.addressof(geometry)))
        geometry.base_width = 256
        self.assertEqual(updates, [(320, 224, 1.25)])

    def test_bad_geometry_never_reaches_update_sink(self):
        environment = Environment(self.request, Frames(), update_geometry=lambda *_: self.fail('Invalid update'))
        with self.assertRaisesRegex(ValueError, 'Null geometry input'):
            environment.callback(37, 0)
        for geometry in (Geometry(0, 224, 0, 0, 0), Geometry(320, 1025, 0, 0, 0),
                         Geometry(320, 224, 0, 0, float('nan')), Geometry(320, 224, 0, 0, -1)):
            with self.assertRaises(ValueError):
                environment.callback(37, ctypes.addressof(geometry))

    def test_session_refusal_propagates_without_acknowledging_update(self):
        def enforce_ceiling(width, height, aspect):
            raise ValueError('Viewport exceeds prepared session ceiling')

        environment = Environment(self.request, Frames(), update_geometry=enforce_ceiling)
        geometry = Geometry(640, 224, 0, 0, 0)
        with self.assertRaisesRegex(ValueError, 'prepared session ceiling'):
            environment.callback(37, ctypes.addressof(geometry))
        with self.assertRaisesRegex(ValueError, 'outside the fixed D1 session'):
            environment.callback(32, ctypes.addressof(geometry))
