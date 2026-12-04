"""Convert approved core audio rates to the worker's 48 kHz PCM queue."""

from struct import Struct

from .audio import PCMQueue


_FRAME = Struct('<hh')
_SINK_RATE = 48000
_SUPPORTED_RATES = (32040, 44100, _SINK_RATE)
_MAX_BATCH_FRAMES = 12000


class PCMRateAdapter:
    """Convert interleaved stereo PCM16LE batches in a single session thread.

    Integer linear interpolation retains one source frame and the fractional
    position across batches. It emits only positions backed by real samples.
    The caller creates a fresh adapter and queue when starting a new stream.
    """

    def __init__(self, source_rate: int, queue: PCMQueue) -> None:
        if type(source_rate) is not int or source_rate not in _SUPPORTED_RATES:
            raise ValueError('Unsupported source PCM sample rate.')
        if type(queue) is not PCMQueue:
            raise TypeError('Expected a PCMQueue.')
        self._source_rate = source_rate
        self._queue = queue
        self._previous = None
        self._phase = source_rate

    def enqueue_pcm(self, block: bytes) -> int:
        """Enqueue converted audio and return the accepted input frame count."""
        if (type(block) is not bytes or len(block) % _FRAME.size
                or len(block) > _MAX_BATCH_FRAMES * _FRAME.size):
            raise ValueError('Invalid or oversized source PCM block.')
        input_frames = len(block) // _FRAME.size
        if not input_frames or self._source_rate == _SINK_RATE:
            self._queue.enqueue_pcm(block)
            return input_frames

        previous = self._previous
        phase = self._phase
        seed_frames = int(previous is None)
        intervals = input_frames - seed_frames
        # Each source interval spans 48,000 ticks. Adjacent output positions
        # are source_rate ticks apart. Count output before allocating bytes.
        output_frames = seed_frames + (intervals * _SINK_RATE + self._source_rate - phase) // self._source_rate
        output_bytes = output_frames * _FRAME.size
        if output_bytes > self._queue.capacity - self._queue.bytes:
            raise ValueError('Converted PCM exceeds available queue capacity.')

        output = bytearray(output_bytes)
        source = _FRAME.iter_unpack(block)
        offset = 0
        if previous is None:
            previous = next(source)
            _FRAME.pack_into(output, offset, *previous)
            offset += _FRAME.size
        for left, right in source:
            previous_left, previous_right = previous
            while phase <= _SINK_RATE:
                remaining = _SINK_RATE - phase
                # Round to nearest with exact halves rounded toward +infinity.
                mixed_left = (previous_left * remaining + left * phase + _SINK_RATE // 2) // _SINK_RATE
                mixed_right = (previous_right * remaining + right * phase + _SINK_RATE // 2) // _SINK_RATE
                _FRAME.pack_into(output, offset, mixed_left, mixed_right)
                offset += _FRAME.size
                phase += self._source_rate
            previous = left, right
            phase -= _SINK_RATE

        self._queue.enqueue_pcm(bytes(output))
        self._previous = previous
        self._phase = phase
        return input_frames
