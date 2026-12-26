from fractions import Fraction
from math import floor
from struct import Struct
from unittest.mock import Mock

import pytest

from services.libretro_runtime import pcm_resample
from services.libretro_runtime.audio import PCMQueue
from services.libretro_runtime.pcm_resample import PCMRateAdapter


FRAME = Struct('<hh')


def encode(frames):
    return b''.join(FRAME.pack(*frame) for frame in frames)


def reference(frames, rate):
    count = (len(frames) - 1) * 48000 // rate + 1
    result = []
    for index in range(count):
        position = Fraction(index * rate, 48000)
        left = floor(position)
        fraction = position - left
        right = min(left + 1, len(frames) - 1)
        result.append(tuple(
            floor(start * (1 - fraction) + end * fraction + Fraction(1, 2))
            for start, end in zip(frames[left], frames[right])
        ))
    return encode(result)


def converted(frames, rate, chunk_lengths):
    queue = PCMQueue()
    adapter = PCMRateAdapter(rate, queue)
    start = 0
    for length in chunk_lengths:
        assert adapter.enqueue_pcm(encode(frames[start:start + length])) == length
        start += length
    assert start == len(frames)
    return b''.join(queue.chunks), queue.accepted_frames


@pytest.mark.parametrize('rate', pcm_resample.SUPPORTED_RATES)
def test_stereo_samples_match_reference_across_single_frame_and_mixed_boundaries(rate):
    frames = [(32767, -32768), (-32768, 32767)] + [
        (index * 397 % 65536 - 32768, 32767 - index * 113 % 65536) for index in range(241)
    ]
    expected = reference(frames, rate)
    expected_frames = len(expected) // FRAME.size
    assert converted(frames, rate, [len(frames)]) == (expected, expected_frames)
    assert converted(frames, rate, [1] * len(frames)) == (expected, expected_frames)
    assert converted(frames, rate, [0, 1, 8, 13, 144, 0, 77]) == (expected, expected_frames)


def test_48_khz_passthrough_queues_the_exact_original_bytes():
    queue = PCMQueue(2)
    adapter = PCMRateAdapter(48000, queue)
    pcm = encode([(-32768, 0), (1, 32767)])
    assert adapter.enqueue_pcm(pcm) == 2
    assert queue.chunks[0] is pcm
    assert queue.accepted_frames == 2


@pytest.mark.parametrize('rate', [pcm_resample.JAGUAR_NTSC_RATE, pcm_resample.GAMETANK_RATE, 32040.5])
def test_fractional_sample_clock_matches_exact_rational_stream(rate):
    assert pcm_resample.JAGUAR_NTSC_RATE == 800 * (1_000_000 / (524 * 31.777777777))
    assert pcm_resample.GAMETANK_RATE == 315000000.0 / 88 / 81
    frames = [(i * 197 % 65536 - 32768, 32767 - i * 119 % 65536) for i in range(4001)]
    expected = reference(frames, Fraction(rate))
    assert converted(frames, rate, [800] * 5 + [1]) == (expected, len(expected) // 4)
    assert converted(frames, rate, [0, 1, 800, 2500, 700])[0] == expected
    for wrong in (round(rate) if rate != 32040.5 else 32041, rate + .001, 48000.0, True):
        with pytest.raises(ValueError, match='sample rate'):
            PCMRateAdapter(wrong, PCMQueue())


@pytest.mark.parametrize('rate', [31200, 31400, 31440, 32040, 32768, 44100, 65536])
def test_one_second_of_sample_intervals_has_exact_48_khz_clock(rate):
    queue = PCMQueue()
    adapter = PCMRateAdapter(rate, queue)
    pcm = FRAME.pack(123, -456)
    sink = Mock()
    sink.write.side_effect = len
    remaining = rate + 1  # Samples at both endpoints of an exact second.
    while remaining:
        frames = min(remaining, 913)
        assert adapter.enqueue_pcm(pcm * frames) == frames
        queue.drain(sink, queue.capacity)
        remaining -= frames
    assert queue.bytes == 0
    assert queue.accepted_frames == 48001
    assert b''.join(call.args[0] for call in sink.write.call_args_list) == pcm * 48001


@pytest.mark.parametrize('rate', [32040, 44100])
def test_queue_overflow_fails_before_allocation_and_preserves_phase(rate, monkeypatch):
    queue = PCMQueue(2)
    adapter = PCMRateAdapter(rate, queue)
    first, rest = [(-100, 80)], [(300, -85), (0, 1000)]
    adapter.enqueue_pcm(encode(first))
    allocator = Mock(side_effect=AssertionError('conversion allocated before capacity check'))
    with monkeypatch.context() as patch:
        patch.setattr(pcm_resample, 'bytearray', allocator, raising=False)
        with pytest.raises(ValueError, match='available queue capacity'):
            adapter.enqueue_pcm(encode(rest))
    allocator.assert_not_called()
    assert queue.bytes == FRAME.size
    assert queue.accepted_frames == 1

    sink = Mock()
    sink.write.side_effect = len
    queue.drain(sink, queue.capacity)
    assert adapter.enqueue_pcm(encode(rest)) == len(rest)
    assert sink.write.call_args.args[0] + b''.join(queue.chunks) == reference(first + rest, rate)


def test_partial_device_write_leaves_capacity_measured_in_bytes():
    queue = PCMQueue(1)
    adapter = PCMRateAdapter(44100, queue)
    adapter.enqueue_pcm(FRAME.pack(10, -20))
    sink = Mock()
    sink.write.side_effect = len
    queue.drain(sink, FRAME.size - 1)
    assert queue.bytes == 1
    with pytest.raises(ValueError, match='available queue capacity'):
        adapter.enqueue_pcm(FRAME.pack(30, -40))
    queue.drain(sink, 1)
    assert adapter.enqueue_pcm(FRAME.pack(30, -40)) == 1
    assert queue.bytes == FRAME.size


@pytest.mark.parametrize('block', [b'\0', b'\0' * (12001 * FRAME.size), bytearray(4)])
def test_rejects_unaligned_oversized_and_nonbytes_source_blocks(block):
    queue = PCMQueue()
    adapter = PCMRateAdapter(32040, queue)
    with pytest.raises(ValueError, match='source PCM block'):
        adapter.enqueue_pcm(block)
    assert queue.bytes == queue.accepted_frames == 0


@pytest.mark.parametrize('rate', [0, -1, 31999, 32001, 96000, True, 44100.0, '44100'])
def test_rejects_unapproved_or_inexact_source_rate(rate):
    with pytest.raises(ValueError, match='sample rate'):
        PCMRateAdapter(rate, PCMQueue())


@pytest.mark.parametrize('clock,hz,lines', [(48681812, 60, 526), (48628316, 60, 525), (49656530, 50, 625)])
def test_n64_uses_only_an_exact_dac_divisor_and_matches_fractional_reference(clock, hz, lines):
    fps = clock / (lines * (clock // hz // lines))
    assert pcm_resample.n64_clock(fps) == clock
    with pytest.raises(ValueError):
        pcm_resample.n64_clock(fps + .000001)
    rate = Fraction(clock, 1537)
    queue = PCMQueue()
    adapter = PCMRateAdapter.for_n64(float(rate), queue, clock)
    source = [(n, -n) for n in range(-10000, 11000, 97)]
    for start in range(0, len(source), 17):
        chunk = source[start:start+17]
        assert adapter.enqueue_pcm(encode(chunk)) == len(chunk)
    assert b''.join(queue.chunks) == reference(source, rate)
    for invalid in (float(rate) + .000001, float('nan'), float('inf'), clock / 2, clock / 12000, True):
        with pytest.raises(ValueError):
            PCMRateAdapter.for_n64(invalid, queue, clock)
    with pytest.raises(ValueError):
        PCMRateAdapter(float(rate), queue)


@pytest.mark.parametrize("platform", ["platform.nintendo.game.boy", "platform.nintendo.game.boy.color"])
def test_mgba_handheld_allows_only_exact_repeat_of_initial_timing_in_frame(platform):
    import ctypes as C
    from threading import current_thread
    from services.emulators.models import GBA
    from services.libretro_runtime import abi, desktop_catalog
    from services.libretro_runtime.core import CoreSession

    target = CoreSession(desktop_catalog._request(platform + '@mgba'))
    target._native_owner = current_thread()
    target._frame_ceiling = 160, 144
    target.av = abi.AVInfo(abi.Geometry(160, 144, 160, 144, 160/144), abi.Timing(4194304 / 70224, 131072))
    original = bytes(target.av)
    adapter = target._pcm_adapter
    update = target.environment.callback
    with pytest.raises(RuntimeError, match='owning thread'):
        update(32, C.addressof(target.av))
    target._inside_frame = True
    data = abi.AVInfo.from_buffer_copy(original)
    assert update(32, C.addressof(data))
    for field in ('timing', 'geometry'):
        for key, _ in getattr(data, field)._fields_:
            changed = abi.AVInfo.from_buffer_copy(original)
            section = getattr(changed, field)
            setattr(section, key, getattr(section, key) + 1)
            with pytest.raises(ValueError, match='changed'):
                update(32, C.addressof(changed))
            assert bytes(target.av) == original and target._pcm_adapter is adapter
    with pytest.raises(ValueError, match='outside'):
        CoreSession(desktop_catalog._request(GBA)).environment.callback(32, C.addressof(data))


def test_st_color_scan_rate_switches_only_during_a_frame_and_keeps_audio_clock():
    import ctypes as C
    from threading import current_thread
    from services.emulators.models import ATARI_ST
    from services.libretro_runtime import abi, desktop_catalog
    from services.libretro_runtime.core import CoreSession

    target = CoreSession(desktop_catalog._request(ATARI_ST))
    target._native_owner = current_thread()
    target.av = abi.AVInfo()
    target._frame_ceiling = 1024, 1024
    target.av.timing.sample_rate = 48000
    target.av.timing.fps = 50
    data = abi.AVInfo()
    data.geometry = abi.Geometry(320, 200, 1024, 1024, 1.6)
    data.timing.sample_rate = 48000
    update = target.environment.callback
    with pytest.raises(RuntimeError, match='owning thread'):
        update(32, C.addressof(data))
    target._inside_frame = True
    adapter = target._pcm_adapter
    for fps in (60, 50):
        data.timing.fps = fps
        assert update(32, C.addressof(data))
        assert target.av.timing.fps == fps and target.av.geometry.base_width == 320
    before = bytes(target.av)
    for field, attr, val in (
        ('timing', 'fps', 71), ('timing', 'fps', 50.001),
        ('timing', 'sample_rate', 44100), ('geometry', 'max_width', 1025),
        ('geometry', 'base_height', 1025), ('geometry', 'aspect_ratio', float('nan')),
    ):
        changed = abi.AVInfo.from_buffer_copy(data)
        setattr(getattr(changed, field), attr, val)
        with pytest.raises(ValueError):
            update(32, C.addressof(changed))
        assert bytes(target.av) == before and target._pcm_adapter is adapter


def test_n64_updates_in_frame_on_owner_only_and_cannot_expand_or_switch_tv_standard():
    import ctypes as C
    from threading import current_thread
    from services.emulators.models import N64, NES
    from services.libretro_runtime import abi, desktop_catalog
    from services.libretro_runtime.core import CoreSession

    target = CoreSession(desktop_catalog._request(N64))
    normal = CoreSession(desktop_catalog._request(NES))
    target._native_owner = current_thread()
    target.av = abi.AVInfo()
    target._frame_ceiling = 640, 480
    target.av.timing.fps = 48681812 / (525 * (48681812 // 60 // 525))
    target.av.timing.sample_rate = 32040
    data = abi.AVInfo()
    data.geometry = abi.Geometry(640, 240, 640, 480, 4/3)
    data.timing.fps = 48681812 / (526 * (48681812 // 60 // 526))
    data.timing.sample_rate = 48681812 / 1537
    with pytest.raises(RuntimeError, match='owning thread'):
        target.environment.callback(32, C.addressof(data))
    with pytest.raises(ValueError, match='outside'):
        normal.environment.callback(32, C.addressof(data))
    target._inside_frame = True
    assert target.environment.callback(32, C.addressof(data))
    assert target.av.timing.fps == data.timing.fps
    assert target.av.geometry.base_height == 240
    accepted, rate = target._pcm_adapter, data.timing.sample_rate
    for field, key, invalid in (
        ('timing', 'fps', 49656530 / (625 * (49656530 // 50 // 625))),
        ('timing', 'sample_rate', 49656530 / 1537),
        ('geometry', 'max_width', 641), ('geometry', 'max_height', 481),
        ('geometry', 'base_width', 641), ('geometry', 'aspect_ratio', float('nan')),
    ):
        changed = abi.AVInfo.from_buffer_copy(data)
        setattr(getattr(changed, field), key, invalid)
        with pytest.raises(ValueError):
            target.environment.callback(32, C.addressof(changed))
        assert target.av.timing.sample_rate == rate and target._pcm_adapter is accepted
        assert target.av.timing.fps == data.timing.fps and target._frame_ceiling == (640, 480)
