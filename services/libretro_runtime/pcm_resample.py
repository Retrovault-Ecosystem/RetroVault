"""Convert approved core audio rates to the worker's 48 kHz PCM queue."""

from struct import Struct

from .audio import PCMQueue


_FRAME = Struct('<hh')
_SINK_RATE = 48000
SUPPORTED_RATES = (55930, 262144, 187500, 22050, 131072, 50000, 15734, 31200, 31400, 31440, 32000, 32040, 32768, 44100, _SINK_RATE, 65536,
                   53203424 // 240, 53693175 // 240)
# The original bsnes ports also report an exact half-Hz source rate.
# The Jaguar emits 800 pairs per NTSC field. Keep the exact double
# returned by the pinned core. A rounded source rate drifts over time.
JAGUAR_NTSC_FPS = 1000000.0 / (524 * 31.777777777)
JAGUAR_NTSC_RATE = 800 * JAGUAR_NTSC_FPS
# The GameTank DAC emits one sample per 81 system clocks.
GAMETANK_RATE = 315000000.0 / 88 / 81
_MAX_BATCH_FRAMES = 12000


_N64_CLOCKS = {
    clock / (lines * (clock // hz // lines)): clock
    for clock, hz, center in ((48681812, 60, 525), (48628316, 60, 525), (49656530, 50, 625))
    for lines in range(center - 16, center + 17)
}


def n64_clock(fps):
    if type(fps) is not float or fps not in _N64_CLOCKS:
        raise ValueError(f'Unexpected Nintendo 64 video clock {fps!r}')
    return _N64_CLOCKS[fps]


def supported_rate(value):
    return ((type(value) is int and value in SUPPORTED_RATES)
            or (type(value) is float and value in (JAGUAR_NTSC_RATE, GAMETANK_RATE, 32040.5)))


class PCMRateAdapter:
    """Convert interleaved stereo PCM16LE batches in a single session thread.

    Integer linear interpolation retains one source frame and the fractional
    position across batches. It emits only positions backed by real samples.
    The caller creates a fresh adapter and queue when starting a new stream.
    """

    def __init__(self, source_rate: int | float, queue: PCMQueue) -> None:
        if not supported_rate(source_rate):
            raise ValueError('Unsupported source PCM sample rate.')
        self._configure(*source_rate.as_integer_ratio(), queue)

    @classmethod
    def for_n64(cls, rate, queue, clock):
        """Recognize only the exact regional oscillator / AI divisor pairs.

        A zero DACRATE selects the core's documented 44100 Hz fallback.
        Use the original fraction to avoid rounding drift. No other profile
        gets a larger rate allowlist.
        """
        if type(rate) is float and rate == 44100.:
            return cls(int(rate), queue)
        if type(rate) is float and 8000 <= rate <= 96000:
            if type(clock) is int and clock in (48681812, 49656530, 48628316):
                divisor = round(clock / rate)
                if 2 <= divisor <= 16384 and clock / divisor == rate:
                    result = cls.__new__(cls)
                    result._configure(clock, divisor, queue)
                    return result
        raise ValueError('Unrecognized Nintendo 64 DAC rate')

    def _configure(self, numerator, denominator, queue):
        if type(queue) is not PCMQueue:
            raise TypeError('Expected a PCMQueue.')
        self._source_rate = numerator
        self._ticks = _SINK_RATE * denominator
        self._queue = queue
        self._previous = None
        self._phase = self._source_rate

    def enqueue_pcm(self, block: bytes) -> int:
        """Enqueue converted audio and return the accepted input frame count."""
        if (type(block) is not bytes or len(block) % _FRAME.size
                or len(block) > _MAX_BATCH_FRAMES * _FRAME.size):
            raise ValueError('Invalid or oversized source PCM block.')
        input_frames = len(block) // _FRAME.size
        ticks = self._ticks
        if not input_frames or self._source_rate == ticks:
            self._queue.enqueue_pcm(block)
            return input_frames

        previous = self._previous
        phase = self._phase
        seed_frames = int(previous is None)
        intervals = input_frames - seed_frames
        # Each source interval spans 48,000 * denominator ticks. Output positions
        # are source_rate ticks apart. Count output before allocating bytes.
        output_frames = seed_frames + (intervals * ticks + self._source_rate - phase) // self._source_rate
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
            while phase <= ticks:
                remaining = ticks - phase
                # Round to nearest with exact halves rounded toward +infinity.
                mixed_left = (previous_left * remaining + left * phase + ticks // 2) // ticks
                mixed_right = (previous_right * remaining + right * phase + ticks // 2) // ticks
                _FRAME.pack_into(output, offset, mixed_left, mixed_right)
                offset += _FRAME.size
                phase += self._source_rate
            previous = left, right
            phase -= ticks

        self._queue.enqueue_pcm(bytes(output))
        self._previous = previous
        self._phase = phase
        return input_frames
