"""Supervisor startup gate for verified private core and content paths."""

from dataclasses import asdict, dataclass
import re

from .artifact_staging import StagingReceipt
from .boundary_supervisor import BoundarySupervisor
from .worker_artifact_paths import WorkerPathObservation, verify_worker_mapping


@dataclass(frozen=True)
class WorkerPathStartupObservation:
    process_token: str
    boundary_observation_id: str
    plan_sha256: str
    staging_sha256: str
    mount_namespace: str
    observed_at: float
    workload_gate_closed: bool
    artifacts: tuple[WorkerPathObservation, WorkerPathObservation]


class WorkerPathSupervisor(BoundarySupervisor):
    """Require acknowledged mapping evidence before asking the broker to release.

    The trusted observer must resolve the namespace of the owned process while
    its gate is closed and measure the effective paths there. The authority must
    retain that same namespace and mount layout until release. Matching Python
    records alone cannot authenticate the observer or enforce that continuity.
    """

    def __init__(self, plan, authority, evidence, clock, *, staging, observe_worker_paths):
        super().__init__(plan, authority, evidence, clock)
        if type(staging) is not StagingReceipt:
            raise ValueError('Worker path startup requires an exact staging receipt.')
        if not callable(observe_worker_paths):
            raise ValueError('Worker path startup requires a trusted path observer.')
        self._staging = staging
        self._observe_worker_paths = observe_worker_paths

    def _check_observation_window(self, boundary, paths, now):
        self._check_admission_deadline(now)
        boundary.compare(self.plan, self.token, now)
        if (type(paths.observed_at) not in (int, float)
                or not self.started_at <= boundary.observed_at <= paths.observed_at <= now
                or now - paths.observed_at > 1):
            raise ValueError('Worker path observation is stale or has invalid timing.')

    def _verify_before_release(self, boundary):
        now = self.now()
        self._check_admission_deadline(now)
        boundary.compare(self.plan, self.token, now)
        if (type(boundary.mount_namespace) is not str
                or re.fullmatch(r'mnt:\[[1-9][0-9]{0,19}\]', boundary.mount_namespace) is None):
            raise ValueError('Trusted boundary observation is missing a mount namespace identity.')
        staging_sha256 = self._staging.sha256
        paths = self._observe_worker_paths(self.token, boundary.observation_id,
                                           self.plan, staging_sha256)
        if (type(paths) is not WorkerPathStartupObservation
                or type(paths.process_token) is not str or paths.process_token != self.token
                or type(paths.boundary_observation_id) is not str
                or paths.boundary_observation_id != boundary.observation_id
                or type(paths.plan_sha256) is not str or paths.plan_sha256 != self.plan.sha256
                or type(paths.staging_sha256) is not str or paths.staging_sha256 != staging_sha256
                or type(paths.mount_namespace) is not str
                or paths.mount_namespace != boundary.mount_namespace
                or paths.workload_gate_closed is not True):
            raise ValueError('Invalid worker path observation or gate binding.')
        self._check_observation_window(boundary, paths, self.now())
        mapping = verify_worker_mapping(self.plan, self._staging, paths.artifacts)
        self.record('worker_paths_verified', {
            'process_token': paths.process_token,
            'boundary_observation_id': paths.boundary_observation_id,
            'mount_namespace': paths.mount_namespace,
            'observed_at': paths.observed_at,
            'mapping_sha256': mapping.sha256,
            'mapping': asdict(mapping),
        })
        if self.state != 'ADMITTING':
            raise RuntimeError('Worker gate is no longer pending.')
        # Evidence publication can outlast an otherwise valid observation.
        self._check_observation_window(boundary, paths, self.now())
