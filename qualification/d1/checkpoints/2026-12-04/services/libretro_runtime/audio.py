"""Bounded worker-local PCM queue, not a global memory or device guarantee."""
from collections import deque
from threading import Lock

class PCMQueue:
    def __init__(self, capacity_frames=12000):
        if type(capacity_frames) is not int or not 1 <= capacity_frames <= 12000:
            raise ValueError('Invalid audio capacity')
        self.capacity = capacity_frames * 4
        self.chunks = deque()
        self._bytes = 0
        self.high_water = 0
        self.accepted_frames = 0
        self._lock = Lock()

    @property
    def bytes(self):
        with self._lock:
            return self._bytes

    def batch(self, pointer, frames):
        if frames > self.capacity // 4 or frames < 0 or frames * 4 > self.capacity - self.bytes:
            raise ValueError('Audio overflow; core does not retry short writes')
        if not frames:
            return 0
        if not pointer:
            raise ValueError('Null audio buffer')
        # The harmless Qt fixture queues bytes without opening the native loader.
        from ctypes import string_at
        self.enqueue_pcm(string_at(pointer, frames * 4))
        return frames

    def enqueue_pcm(self, block):
        if type(block) is not bytes or len(block) % 4:
            raise ValueError('Invalid or oversized stereo PCM block')
        if not block:
            return
        with self._lock:
            if len(block) > self.capacity - self._bytes:
                raise ValueError('Invalid or oversized stereo PCM block')
            self.chunks.append(block)
            self._bytes += len(block)
            self.high_water = max(self.high_water, self._bytes)
            self.accepted_frames += len(block) // 4

    def drain(self, device, available):
        """Drain on the single device thread without locking across device I/O."""
        with self._lock:
            budget = min(max(0, available), self._bytes)
        while budget:
            with self._lock:
                block = self.chunks[0]
                offered = min(budget, len(block))
            count = device.write(block[:offered])
            if count < 0 or count > offered:
                raise RuntimeError('Audio device write failure')
            if count == 0:
                break
            with self._lock:
                if count == len(block):
                    self.chunks.popleft()
                else:
                    self.chunks[0] = block[count:]
                self._bytes -= count
            budget -= count
