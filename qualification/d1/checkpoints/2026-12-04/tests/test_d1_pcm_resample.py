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


@pytest.mark.parametrize('rate', [32040, 44100])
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


@pytest.mark.parametrize('rate', [32040, 44100])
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


@pytest.mark.parametrize('rate', [0, -1, 32000, 96000, True, 44100.0, '44100'])
def test_rejects_unapproved_or_inexact_source_rate(rate):
    with pytest.raises(ValueError, match='sample rate'):
        PCMRateAdapter(rate, PCMQueue())
