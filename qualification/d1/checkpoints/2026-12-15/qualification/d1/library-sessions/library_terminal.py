"""Validate the one authenticated input, save, and worker lifetime history."""
from hashlib import sha256
import json
import math

from library_profile import FPS, NES, SNES, GX, INPUT_MASKS, buttons
from managed_qt import verify_diagnostics
from native_observer import require
from native_stage import read_record
from services.libretro_runtime.library_admission import canonical
from services.libretro_runtime.library_pins import PLATFORM, BUILD_SHA256, INERT

PREFIX = b'D1_LIBRARY_LIFECYCLE '
SUCCESS = [[step, 'returned'] for step in ('cdll', 'init', 'load_game', 'unload_game', 'deinit')]


def verify_native_terminal(raw, exchange):
    lines = raw.splitlines(keepends=True)
    records = [line[len(PREFIX):] for line in lines if line.startswith(PREFIX)]
    require(len(records) == 1 and 0 < len(records[0]) <= 2048, 'Missing or duplicate worker telemetry')
    row = json.loads(records[0])
    bound = exchange['binding']
    expected = {k: bound[k] for k in ('run_id', 'core_sha256', 'content_sha256', 'plan_sha256')}
    expected['manifest_sha256'] = BUILD_SHA256
    terminal = exchange['terminal']
    require(type(row) is dict and canonical(row) == records[0]
            and set(row) == {*expected, 'frames', 'video_callbacks', 'video_callback', 'steps',
                             'edges', 'boundaries', 'max_lag'}
            and all(row[k] == v for k, v in expected.items())
            and row['steps'] == ([] if INERT else SUCCESS)
            and type(row['frames']) is type(row['video_callbacks']) is int
            and 0 < row['video_callbacks'] <= row['frames'] == terminal['frames'] <= 480
            and terminal['primary'] == 'STOPPED' and terminal['cleanup'] == []
            and type(row['max_lag']) is float and math.isfinite(row['max_lag'])
            and 0 <= row['max_lag'] <= 4 / FPS[PLATFORM], 'Invalid worker lifecycle or timing')
    fmt, width, height, pitch = row['video_callback']
    require(all(type(n) is int for n in row['video_callback']) and (width, height) == (256, 224)
            and ((PLATFORM == NES and fmt == 1 and pitch == 1024)
                 or (PLATFORM == SNES and fmt == 2 and 512 <= pitch <= 4096 and pitch % 2 == 0)
                 or (PLATFORM == GX and fmt == 2 and pitch == 1440)), 'Unexpected frame callback')
    notices = [line for line in lines if not line.startswith(PREFIX)]
    if PLATFORM == SNES and not INERT and b'Map_LoROMMap\n' in notices:
        notices.remove(b'Map_LoROMMap\n')
    diagnostics = verify_diagnostics(b''.join(notices))
    return row, diagnostics, {'edges': row['edges'], 'boundaries': row['boundaries'],
                              'frames': row['frames'], 'callbacks': row['video_callbacks']}


def verify_gameplay_input(directory, exchange, trace):
    second = exchange['saves']['second']
    plan = buttons(PLATFORM, second)
    receipts, holds = [], []
    for role, output in (('x11_evidence', receipts), ('frame_boundaries', holds)):
        pin = exchange['gameplay'][role]
        data = read_record(directory / pin['path'], 32768)
        require(sha256(data).hexdigest() == pin['sha256'] and len(data) == pin['bytes'],
                'Input receipt digest mismatch')
        output.extend(json.loads(data))
    edges = trace['edges']
    require(len(holds) * 2 == len(receipts) == len(plan) == len(edges) - 1 and edges[0][0::2] == [1, 0]
            and len(trace['boundaries']) == 1, 'Input count or initial state differs')
    state_frame, state_callback = trace['boundaries'][0]
    state_index = 0 if second else 6
    require(all(type(x) is int for x in (state_frame, state_callback))
            and edges[state_index][0] + 5 <= state_frame < edges[state_index + 1][0]
            and edges[state_index][1] <= state_callback < edges[state_index + 1][1],
            'State did not execute on the required neutral frame')
    binding = exchange['binding']
    last = 0.0
    for i, (key, receipt) in enumerate(zip(plan, receipts, strict=True)):
        pressed = i % 2 == 0
        frame, callback, mask = edges[i + 1]
        require(all(type(n) is int for n in (frame, callback, mask))
                and all(receipt[k] == binding[k] for k in ('run_id', 'worker_pid', 'invocation', 'boot_id'))
                and receipt['fixture_sha256'] == binding['content_sha256'] and receipt['step'] == key
                and receipt['keycode'] == (53 if key[0] == 'X' else 52)
                and receipt['window_id'] == receipt['focus_confirmed'] == receipts[0]['window_id']
                and receipt['fake_request_attempted'] is True and receipt['key_may_be_held'] is pressed
                and receipt['server_transition'] == 'OBSERVED'
                and last <= receipt['started_at'] <= receipt['completed_at']
                and receipt['completed_at'] - receipt['started_at'] <= .066556
                and edges[i][1] < callback <= trace['callbacks'] and frame <= trace['frames'],
                'Unbound input transition')
        last = receipt['completed_at']
        if pressed:
            require(frame - edges[i][0] >= (16 if i == 0 else 6)
                    and mask == INPUT_MASKS[key[0]], 'Unexpected key or missing neutral interval')
        else:
            held = holds[i // 2]
            require(mask == 0 and frame - edges[i][0] == 6 and callback - edges[i][1] == 6
                    and held['frames'] == frame - 1 and held['callback'] == callback - 1
                    and held['plan'] == binding['plan_sha256'] and held['edge'] == i + 1
                    and held['mask'] == edges[i][2] and held['deadline_ns'] > int(last * 1e9),
                    'Missing exact six-frame press and release')
    require(trace['frames'] - edges[-1][0] >= 5, 'Missing final neutral gameplay')
    return dict(result='PASS', transitions=plan, frames=trace['frames'], window=receipts[0]['window_id'])
