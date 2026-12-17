"""Worker-side frame evidence for the pinned NES gameplay fixture."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath
import re

from .models import LaunchRequest


CORE_SHA256 = '11813e035cf5b2055025762677a1ce87424856f3784a5dbbdb51e825fa3a6e54'
FIXTURE_SHA256 = 'f3233ceb6cbdd6c7ccd41981c2365dbe3e0c231bd5f6276d1ae3232a3bb4ffd5'
TRACE_FRAMES = 16 + 4 * 6
_LAST_FRAME = 480
_WIDTH, _HEIGHT = 256, 224


@dataclass(frozen=True, slots=True)
class GameplayFrameEvidence:
    run_id: str
    core_sha256: str
    content_sha256: str
    frame: int
    callback_sequence: int
    polled_mask: int | None
    queried_mask: int
    returned_mask: int
    width: int
    height: int
    rgb_sha256: str


class GameplayTrace:
    """Emit a fixed consecutive frame window to a caller-provided bounded sink.

    The sink receives immutable worker observations and exact RGB bytes. Its
    retention and the external X11 transition/clock checks belong to the
    trusted controller. Constructing a trace does not authorize core loading.
    """

    def __init__(self, run_id, retain, *, first_frame=1):
        if (type(run_id) is not str or re.fullmatch(r'[a-f0-9]{32}', run_id) is None
                or run_id == '0' * 32 or not callable(retain)):
            raise ValueError('Expected a frozen gameplay run and bounded evidence sink')
        if type(first_frame) is not int or not 1 <= first_frame <= _LAST_FRAME - TRACE_FRAMES + 1:
            raise ValueError('Gameplay trace starts outside its frame bound')
        self._run_id = run_id
        self._retain = retain
        self._first_frame = first_frame
        self._bound = False
        self._failed = False
        self._current = None
        self.count = 0

    @property
    def active(self):
        return self._current is not None

    def bind(self, request):
        if self._bound or type(request) is not LaunchRequest:
            raise ValueError('Expected a single-use v1 gameplay trace binding')
        request.validate()
        content = PurePosixPath(request.content_path)
        if (request.run_id != self._run_id or request.core_sha256 != CORE_SHA256
                or request.content_sha256 != FIXTURE_SHA256
                or request.core_path != '/d1/core/fceumm_libretro.so'
                or content.parent != PurePosixPath('/d1/content') or str(content) != request.content_path):
            raise ValueError('Gameplay trace differs from the exact run, core or fixture')
        self._bound = True

    def begin(self, frame, video):
        if not self._bound or self._failed or self.active:
            raise RuntimeError('Gameplay trace is unbound, incomplete or already active')
        if frame < self._first_frame or self.count == TRACE_FRAMES:
            return
        if frame != self._first_frame + self.count:
            raise ValueError('Gameplay trace frame sequence is not consecutive')
        self._current = (frame, video.count, video.duplicates)
        self._mask = None
        self._queried = self._returned = 0

    def observe_poll(self, mask):
        if not self.active or self._mask is not None or type(mask) is not int or not 0 <= mask <= 0xffff:
            raise ValueError('Unexpected or repeated gameplay input poll')
        self._mask = mask

    def observe_query(self, button, value):
        bit = 1 << button
        if not self.active or self._mask is None or value != int(bool(self._mask & bit)):
            raise ValueError('Gameplay input query differs from the native poll')
        self._queried |= bit
        if value:
            self._returned |= bit

    def complete(self, video):
        if not self.active:
            return
        frame, previous_sequence, previous_duplicates = self._current
        if video.count != previous_sequence + 1 or video.duplicates != previous_duplicates or video.frame is None:
            raise ValueError('Gameplay frame has no unique fresh video callback')
        width, height, rgb = video.frame
        if (width, height) != (_WIDTH, _HEIGHT) or type(rgb) is not bytes or len(rgb) != width * height * 3:
            raise ValueError('Gameplay video differs from the pinned fixture geometry')
        record = GameplayFrameEvidence(
            self._run_id, CORE_SHA256, FIXTURE_SHA256, frame, video.count,
            self._mask, self._queried, self._returned, width, height, sha256(rgb).hexdigest(),
        )
        self._current = None
        try:
            self._retain(record, rgb)
        except BaseException:
            self.abort()
            raise
        self.count += 1

    def abort(self):
        self._current = None
        self._failed = True
