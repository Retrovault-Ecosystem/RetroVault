"""Frozen D1 launch specification and admission comparison.

This module does not observe the host, authenticate attestations or create a
sandbox. A future independently trusted authority must supply the observations.
The current production launcher remains unavailable. Structural PASS is not proof.
"""
from dataclasses import dataclass, asdict
import hashlib
import json
from pathlib import PurePosixPath
from .models import LaunchRequest, HEADER_SHA256


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',', ':'),allow_nan=False).encode()).hexdigest()


def hex_digest(value):
    return type(value) is str and len(value)==64 and all(c in '0123456789abcdef' for c in value)


def canonical(path):
    return (type(path) is str and path.startswith('/') and '\0' not in path
            and '..' not in PurePosixPath(path).parts and str(PurePosixPath(path))==path
            and len(path.encode()) < 2048)

@dataclass(frozen=True)
class LaunchPlan:
    request: LaunchRequest
    runtime_tree_sha256: str
    worker_source_sha256: str
    library_content_sha256: str
    admission_receipt_sha256: str
    header_sha256: str = HEADER_SHA256

    def validate(self):
        if type(self.request) is not LaunchRequest:
            raise ValueError('Exact frozen request required')
        self.request.validate()
        for value in (self.runtime_tree_sha256,self.worker_source_sha256,self.library_content_sha256,self.admission_receipt_sha256):
            if not hex_digest(value):raise ValueError('Missing immutable plan identity')
        if self.header_sha256 != HEADER_SHA256:
            raise ValueError('Header identity mismatch')
        if self.library_content_sha256 != self.request.content_sha256:
            raise ValueError('Library selection and staged content differ')
        if self.request.core_path != '/d1/core/fceumm_libretro.so':
            raise ValueError('Core must use fixed private namespace path')
        content = self.request.content_path
        if not canonical(content) or str(PurePosixPath(content).parent) != '/d1/content':
            raise ValueError('Content must be one direct private content entry')
        if self.request.system_directory != '/d1/system' or self.request.save_directory != '/d1/save':
            raise ValueError('Private directory mapping mismatch')
        if type(self.request.absent_options) is not tuple or any(type(x) is not str for x in self.request.absent_options):
            raise ValueError('Invalid conditional options')

    @property
    def sha256(self):
        self.validate()
        return digest({'version':1,'domain':'retrovault-d1-launch-plan',**asdict(self)})

    def requirements(self):
        self.validate()
        return {
            'run_id':self.request.run_id,'plan_sha256':self.sha256,
            'core_sha256':self.request.core_sha256,'content_sha256':self.request.content_sha256,
            'build_manifest_sha256':self.request.build_manifest_sha256,
            'runtime_tree_sha256':self.runtime_tree_sha256,'worker_source_sha256':self.worker_source_sha256,
            'admission_receipt_sha256':self.admission_receipt_sha256,
            'library_content_sha256':self.library_content_sha256,
            'core_path':self.request.core_path,'content_path':self.request.content_path,
            'system_directory':self.request.system_directory,'save_directory':self.request.save_directory,
            'mount_policy':'private-root-no-host-bindings-v1',
            'artifact_policy':'immutable-backing-objects-v1',
            'network_policy':'none','credentials_policy':'distinct-workload-credentials-v1',
            'descriptor_policy':'private-control-pipes-only-v1',
            'display_policy':'private-display-and-audio-proxy-v1',
            'lifetime_policy':'independent-manager-and-watchdog-v1',
            'storage_bytes':67108864,'memory_bytes':536870912,'pids_max':32,
            'cpu_quota_percent':100,'startup_seconds':15,'session_seconds':60,
            'shutdown_seconds':3,'kill_reap_seconds':2,'whole_run_seconds':90,
        }

@dataclass(frozen=True)
class BoundaryObservation:
    """Externally established observation, not a worker assertion.
    Object/mount verification, credential identity, trust and freshness must be
    established by the external authority. Python construction authenticates none.
    """
    process_token: str
    observation_id: str
    observed_at: float
    properties: tuple[tuple[str, object], ...]
    workload_gate_closed: bool
    # The worker-path gate requires the independently observed namespace.
    # Older synthetic boundary and wire records can omit it.
    mount_namespace: str | None = None

    def compare(self, plan, token, now):
        if type(self.process_token) is not str or self.process_token != token:
            raise ValueError('Observation belongs to another process')
        if type(self.observation_id) is not str or not 1<=len(self.observation_id)<=128:
            raise ValueError('Missing observation identity')
        if type(self.observed_at) not in (int,float) or not 0 <= now-self.observed_at <= 1:
            raise ValueError('Stale/future observation')
        if self.workload_gate_closed is not True:
            raise ValueError('Workload already released before verification')
        if type(self.properties) is not tuple or len(self.properties)>64:
            raise ValueError('Invalid property record')
        expected=plan.requirements();actual={}
        for item in self.properties:
            if type(item) is not tuple or len(item)!=2 or type(item[0]) is not str or item[0] in actual:
                raise ValueError('Malformed or duplicate observation property')
            key,value=item;actual[key]=value
        if actual.keys()!=expected.keys():raise ValueError('Incomplete or unexpected observation properties')
        for key,value in expected.items():
            if type(actual[key]) is not type(value) or actual[key]!=value:
                raise ValueError('Boundary mismatch: '+key)
        return True
