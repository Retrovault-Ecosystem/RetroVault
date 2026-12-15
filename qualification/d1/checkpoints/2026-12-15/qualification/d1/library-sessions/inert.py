"""Isolated rehearsal only. No loader or native session imports."""
from types import SimpleNamespace
from .harmless_backend import HarmlessQtSession
from .input import Joypad
from .profiled_protocol import ProfiledTranscript
from .worker import _run_worker
from .worker_persistence import SaveBinding, WorkerSaveSession
from .worker_save_transport import SaveSocketTransport, WorkerSocketSavePort


class InertSession(HarmlessQtSession):
    WIDTH, HEIGHT = 256, 224

    def __init__(self, request):
        super().__init__(request)
        self.request = request
        self.input = Joypad()
        self.av.timing = SimpleNamespace(fps=21477272 / 357366, sample_rate=32040)
        self.av.geometry.aspect_ratio = 1.3333333730697632
        self.video_callback = (2, 256, 224, 512)
        self.native_steps = []
        self.count, self.stored, self.previous = 0, None, 0
        self.av.geometry.base_width = 256
        self.av.geometry.base_height = 224
        self.cached = None
        self.phase = 'preparing'

    def prepare(self):
        av = super().prepare()
        self.phase = 'prepared'
        return av

    def close(self):
        self.phase = 'closed'
        return super().close()

    def effective_options(self):
        return dict(self.request.expected_options)

    def run_frame(self):
        self.phase = 'running'
        self.input.poll()
        mask = self.input.polled_mask()
        rising = mask & ~self.previous
        if rising & 1:
            self.count = (self.count + 1) % 4
        if rising & 256:
            self.stored = self.count
        self.previous = mask
        if (self.count, self.stored) != self.cached:
            self.cached = self.count, self.stored
            upper = bytes((255, 0, 0)) * 128 + bytes((0, 255, 0)) * 128
            volatile = ((0, 0, 255), (0, 255, 255), (255, 0, 255), (255, 255, 255))
            lower = bytes(volatile[self.count]) * 128 + bytes((255 if self.stored is None else 0, 255, 0)) * 128
            self.picture = (256, 224, upper * 112 + lower * 112)
        super().run_frame()

    def snapshot_sram(self):
        if self.stored != 1:
            raise ValueError('Missing synthetic checkpoint')
        return bytes.fromhex('525601fe') + bytes(8188)

    def serialize_state(self):
        return bytes((self.count, self.stored)) + bytes(524286)


def run_admitted_worker(channel, save_socket, plan, template, *, expected_plan_sha256,
                        startup_deadline_ns, observations):
    template.verify_plan(plan)
    transcript = ProfiledTranscript(plan, expected_plan_sha256)
    binding = SaveBinding(plan.request.run_id, expected_plan_sha256)
    transport = SaveSocketTransport(save_socket, binding, (0, 0, 0), role='worker')
    session = WorkerSaveSession(binding, WorkerSocketSavePort(transport))
    return _run_worker(channel, InertSession, headless=False, profiled=transcript, persistence=session,
                       startup_deadline_ns=startup_deadline_ns, observations=observations)
