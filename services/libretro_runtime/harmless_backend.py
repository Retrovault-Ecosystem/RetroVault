"""Fixed SDK qualification session with no native library or game content."""

from struct import pack
from types import SimpleNamespace

from .models import OVERRIDES


class HarmlessSession:
    def __init__(self, request):
        request.validate()
        self.environment = self
        self.failure = None
        self.stop_requested = False
        self.frames = 0
        self.prepared = False
        self.closed = False
        self.av = SimpleNamespace(timing=SimpleNamespace(fps=60),
                                  geometry=SimpleNamespace(base_width=1, base_height=1))

    def prepare(self):
        if self.prepared or self.closed:
            raise RuntimeError('Fixture session is single-use')
        self.prepared = True
        return self.av

    def effective_options(self):
        return dict(OVERRIDES)

    def run_frame(self):
        if not self.prepared or self.closed or self.failure:
            raise RuntimeError('Fixture frame outside an active session')
        self.frames += 1

    def fail(self, reason):
        if self.failure is None:
            self.failure = reason

    def close(self):
        self.closed = True
        return ()


class HarmlessQtSession(HarmlessSession):
    """Synthetic RGB and PCM for the production Qt presentation path."""

    WIDTH, HEIGHT = 64, 48
    COLORS = ((224, 32, 48), (32, 192, 64), (32, 80, 224), (224, 192, 32))
    SAMPLE_FRAMES = 800

    def __init__(self, request):
        from .audio import PCMQueue

        super().__init__(request)
        width, height = self.WIDTH, self.HEIGHT
        self.av.geometry = SimpleNamespace(base_width=width, base_height=height,
                                           aspect_ratio=width / height)
        self.audio = PCMQueue()
        self.video = SimpleNamespace(frame=None, count=0)
        top, bottom = (bytes(self.COLORS[i]) * (width // 2) + bytes(self.COLORS[i+1]) * (width // 2)
                       for i in (0, 2))
        self.picture = (width, height, top * (height // 2) + bottom * (height // 2))
        self.pcm_blocks = tuple(self._pcm_block(phase * self.SAMPLE_FRAMES) for phase in range(3))
        self.input = SimpleNamespace(clear=lambda: None, set_button=lambda *_: None)

    @classmethod
    def _pcm_block(cls, offset):
        audio = bytearray()
        for frame in range(offset, offset + cls.SAMPLE_FRAMES):
            sample = -1024 if (frame // 24) % 2 else 1024
            audio += pack('<hh', sample, sample)
        return bytes(audio)

    def run_frame(self):
        super().run_frame()
        self.audio.enqueue_pcm(self.pcm_blocks[(self.frames - 1) % len(self.pcm_blocks)])
        self.video.frame = self.picture
        self.video.count += 1
