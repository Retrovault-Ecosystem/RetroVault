"""Check the exact Library requests offline without opening an emulator."""

import ctypes
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from assemble import require, selection
from services.libretro_runtime.abi import Geometry
from services.libretro_runtime.core import CoreSession


def check(profile, enabled, directory):
    template, _, _, _ = selection(profile, directory)
    session = CoreSession(template.request)
    require(template.request.allow_viewport_updates is enabled, profile)
    viewport = Geometry(256, 224, 512, 480, 4 / 3)
    pointer = ctypes.addressof(viewport)
    with patch.object(CoreSession, '_update_viewport') as update:
        # Install the spy before Environment takes its reference to the method.
        observed = CoreSession(template.request)
        if enabled:
            require(observed.environment.callback(37, pointer) is True, 'viewport rejected')
            update.assert_called_once_with(256, 224, viewport.aspect_ratio)
        else:
            try:
                observed.environment.callback(37, pointer)
            except ValueError:
                pass
            else:
                raise AssertionError('Fixed profile accepted a viewport change')
            update.assert_not_called()
    try:
        session.environment.callback(32, pointer)
    except ValueError:
        pass
    else:
        raise AssertionError('Full AV change accepted')
    return dict(profile=profile, viewport=enabled, dynamic_av=False, template=template.sha256)


if __name__ == '__main__':
    with TemporaryDirectory() as folder, patch.object(ctypes, 'CDLL', side_effect=AssertionError) as loader:
        rows = [check(key, expected, Path(folder))
                for key, expected in [('relay', False), ('nes', False), ('snes', True), ('genesis', True)]]
        loader.assert_not_called()
        print(json.dumps(rows, sort_keys=True))
