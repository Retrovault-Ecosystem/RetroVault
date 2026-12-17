"""Reconstruct one admitted Library edition on either side of the worker boundary.

The template is data. An installed authority pins it independently of the GUI
and the worker. No host path or grant is delivered to the private process.
"""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
import re

from .core_acquisition import PinnedCoreArtifact
from .core_profiles import CoreBuildPin
from .launch_boundary import hex_digest
from .models import Limits
from .profiled_request import ProfiledCoreRequest, ProfiledWorkerPlan

SUPPORTED = ('platform.nintendo.nes', 'platform.nintendo.snes', 'platform.sega.genesis')
RUN_ID = re.compile('[0-9a-f]{32}')
MAX_TEMPLATE = 64 * 1024
_LIMITS = Limits()


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode('ascii')


def document(raw, cap=MAX_TEMPLATE):
    if type(raw) is not bytes or not 0 < len(raw) <= cap:
        raise ValueError('Invalid Library record size')
    try:
        value = json.loads(raw.decode('ascii'))
        if type(value) is not dict or canonical(value) != raw:
            raise ValueError('Expected one canonical Library object')
        return value
    except (RecursionError, UnicodeError, OverflowError) as error:
        raise ValueError('Malformed Library document') from error


def identifier(value):
    return type(value) is str and RUN_ID.fullmatch(value) is not None and value != '0' * 32


@dataclass(frozen=True, slots=True)
class CartridgeTemplate:
    request: ProfiledCoreRequest
    candidate_sha256: str
    content_bytes: int

    def __post_init__(self):
        if (type(self.request) is not ProfiledCoreRequest or self.request.platform_id not in SUPPORTED
                or self.request.run_id != 'unbound' or not hex_digest(self.candidate_sha256)
                or type(self.content_bytes) is not int or not 0 < self.content_bytes <= _LIMITS.rom_bytes):
            raise ValueError('Invalid cartridge template')
        self.request.validate()

    @classmethod
    def from_selection(cls, candidate, request, content_bytes):
        """Freeze a separately verified build and loose physical edition."""
        from .core_selection import DirectCoreCandidate

        if type(candidate) is not DirectCoreCandidate or candidate.content.archive_member:
            raise ValueError('Only a selected loose Library cartridge is eligible')
        candidate.verify_profiled_request(request)
        return cls(replace(request, run_id='unbound'), candidate.sha256, content_bytes)

    @property
    def raw(self):
        return canonical({'version': 1, **asdict(self)})

    @property
    def sha256(self):
        return sha256(self.raw).hexdigest()

    @classmethod
    def decode(cls, raw, expected_sha256):
        data = document(raw)
        if not hex_digest(expected_sha256) or sha256(raw).hexdigest() != expected_sha256:
            raise ValueError('Cartridge template differs from its independent pin')
        try:
            fields = data['request']
            fields['selected_core'] = PinnedCoreArtifact(**fields['selected_core'])
            build = fields['approved_build']
            build['artifact'] = PinnedCoreArtifact(**build['artifact'])
            fields['approved_build'] = CoreBuildPin(**build)
            fields['expected_options'] = tuple(tuple(row) for row in fields['expected_options'])
            template = cls(ProfiledCoreRequest(**fields), data['candidate_sha256'], data['content_bytes'])
        except (TypeError, KeyError, AttributeError) as error:
            raise ValueError('Invalid sealed cartridge request') from error
        if template.raw != raw:
            raise ValueError('Unexpected cartridge fields, type or version')
        return template

    def bind(self, *, run_id, runtime_tree_sha256, worker_source_sha256, admission_receipt_sha256):
        if not identifier(run_id):
            raise ValueError('Invalid Library run ID')
        plan = ProfiledWorkerPlan(replace(self.request, run_id=run_id), runtime_tree_sha256,
                                  worker_source_sha256, admission_receipt_sha256,
                                  candidate_sha256=self.candidate_sha256)
        _ = plan.sha256
        return plan

    def verify_plan(self, plan):
        if type(plan) is not ProfiledWorkerPlan or plan != self.bind(**plan_identities(plan)):
            raise ValueError('Plan is not bound to the admitted edition')

    def private_objects(self):
        r = self.request
        return ((r.core_path, r.selected_core.size, r.core_sha256),
                (r.content_path, self.content_bytes, r.content_sha256))


def plan_identities(plan):
    return dict(run_id=plan.request.run_id, runtime_tree_sha256=plan.runtime_tree_sha256,
                worker_source_sha256=plan.worker_source_sha256,
                admission_receipt_sha256=plan.admission_receipt_sha256)


def encode_context(template, plan, *, startup_deadline_ns, now_ns):
    template.verify_plan(plan)
    if (type(now_ns) is not int or now_ns < 0 or type(startup_deadline_ns) is not int or
            not 0 < startup_deadline_ns - now_ns <= _LIMITS.startup_seconds * 1_000_000_000):
        raise ValueError('Library deadline expired or exceeds its bound')
    return canonical({'version': 1, 'scope': 'library-cartridge', **plan_identities(plan),
                      'template_sha256': template.sha256, 'plan_sha256': plan.sha256,
                      'startup_deadline_ns': startup_deadline_ns})


def verify_context(template, raw, *, expected_plan_sha256, startup_deadline_ns, now_ns):
    observed = document(raw, 4096)
    try:
        plan = template.bind(**{name: observed[name] for name in
            ('run_id', 'runtime_tree_sha256', 'worker_source_sha256', 'admission_receipt_sha256')})
    except KeyError as error:
        raise ValueError('Missing Library context binding') from error
    if not hex_digest(expected_plan_sha256) or plan.sha256 != expected_plan_sha256 or raw != encode_context(
            template, plan, startup_deadline_ns=startup_deadline_ns, now_ns=now_ns):
        raise ValueError('Library context differs from the original plan or deadline')
    return plan


@dataclass(frozen=True, slots=True)
class LibraryTicket:
    """Detached, post-readback authority. It never travels with the cartridge."""

    run_id: str
    vm_uuid: str
    boot_id: str
    manifest_sha256: str
    runtime_sha256: str
    archive_sha256: str
    stage_sha256: str
    worker_source_sha256: str
    template_sha256: str
    candidate_sha256: str
    controls_sha256: str

    def __post_init__(self):
        if not identifier(self.run_id):
            raise ValueError('Invalid Library authority run')
        for value in (self.vm_uuid, self.boot_id):
            if (type(value) is not str or not re.fullmatch('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', value)
                    or not identifier(value.replace('-', ''))):
                raise ValueError('Invalid managed machine or boot')
        if not all(hex_digest(value) for name, value in asdict(self).items() if name.endswith('_sha256')):
            raise ValueError('Incomplete Library ticket')

    @property
    def sha256(self):
        return sha256(canonical({'scope': 'library-single-v1', **asdict(self)})).hexdigest()

    def verify_template(self, template):
        if (type(template) is not CartridgeTemplate or self.template_sha256 != template.sha256
                or self.candidate_sha256 != template.candidate_sha256):
            raise ValueError('Ticket does not cover this Library edition')

    def verify_binding(self, template, binding, admission_sha256):
        self.verify_template(template)
        plan = template.bind(run_id=self.run_id, runtime_tree_sha256=self.runtime_sha256,
                             worker_source_sha256=self.worker_source_sha256,
                             admission_receipt_sha256=admission_sha256)
        keys = ('vm_uuid', 'boot_id', 'run_id', 'runtime_sha256', 'manifest_sha256', 'archive_sha256')
        expected = {**{key: getattr(self, key) for key in keys}, 'plan_sha256': plan.sha256,
                    'core_sha256': template.request.core_sha256, 'content_sha256': template.request.content_sha256}
        if (type(binding) is not dict
                or binding.keys() != {*expected, 'invocation', 'observer_pid', 'worker_pid'}
                or not identifier(binding['invocation'])
                or any(type(binding[k]) is not int or not 1 < binding[k] < 2**31
                       for k in ('observer_pid', 'worker_pid'))
                or binding['worker_pid'] == binding['observer_pid']
                or any(binding[k] != v for k, v in expected.items())):
            raise ValueError('Observed worker differs from the approved boot, request, plan or invocation')
        return plan


def live_binding(value):
    return {key: item for key, item in value.items() if key != 'dmi'}


def save_identity(plan, worker_pid):
    return {'plan_sha256': plan.sha256, 'worker_pid': worker_pid}
