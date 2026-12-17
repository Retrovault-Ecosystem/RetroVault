"""Snapshot eligibility over a recomputed chain; no execution or persistence.
Clock-domain and inventory attestations require external authentication. Historical
assessments are never mutated; callers must not reuse them after a new cutoff.
"""
from dataclasses import dataclass,asdict
import math
from .launch_boundary import digest,hex_digest
from .transition_evidence import check,BoundOperation,ReapedEvidence
from .manager_reconciliation import ManagerObservation
from .journal_binding import Closure,Delivery

@dataclass(frozen=True)
class ChainEvidence:
    create: BoundOperation
    release: BoundOperation
    current: object = None
    reaped: object = None
    deliveries: tuple = ()
    closure: object = None

@dataclass(frozen=True)
class LateEvent:
    sequence: int
    event_id: str
    invocation_token: str
    subject_digest: str
    clock_domain: str
    observed_at: float
    kind: str

@dataclass(frozen=True)
class EligibilitySnapshot:
    snapshot_id: str
    clock_domain: str
    clock_assessment: str
    inventory_assessment: str
    cutoff: float
    head_sequence: int
    inventory_sha256: str
    complete: bool


def chain_digest(chain):
    # Bytes are domain-separated hex in the canonical JSON commitment.
    def encode(value):
        if type(value) is bytes:return {'bytes_hex':value.hex()}
        if type(value) is dict:return {k:encode(v) for k,v in value.items()}
        if type(value) in (tuple,list):return [encode(v) for v in value]
        return value
    return digest({'domain':'d1-current-chain-v1','chain':encode(asdict(chain))})


def snapshot_digest(chain,events,snapshot,publisher,destination):
    fields=asdict(snapshot);fields.pop('inventory_sha256')
    return digest({'domain':'d1-current-eligibility-v1','chain':chain_digest(chain),
                   'events':[asdict(x) for x in events],'snapshot':fields,
                   'publisher':publisher,'destination':destination})


def assess_current(plan,chain,events,snapshot,publisher,destination,expected_clock,now):
    base={'status':'WITHHELD','execution_authorized':False,'replay_authorized':False,
          'release_authorized':False,'operational_qualification':False}
    try:
        if type(chain) is not ChainEvidence or type(chain.create) is not BoundOperation or type(chain.release) is not BoundOperation:raise ValueError('Exact chain required')
        if type(events) is not tuple or len(events)>128 or any(type(x) is not LateEvent for x in events):raise ValueError('Invalid event inventory')
        if type(snapshot) is not EligibilitySnapshot or snapshot.complete is not True:raise ValueError('Incomplete snapshot')
        if any(not hex_digest(x) for x in (snapshot.snapshot_id,snapshot.clock_domain,snapshot.clock_assessment,snapshot.inventory_assessment,snapshot.inventory_sha256,expected_clock)):raise ValueError('Missing snapshot authority identity')
        if snapshot.clock_domain!=expected_clock:raise ValueError('Wrong clock domain')
        if type(now) not in (int,float) or type(snapshot.cutoff) not in (int,float) or not math.isfinite(now) or not math.isfinite(snapshot.cutoff) or not 0<=snapshot.cutoff<=now or now-snapshot.cutoff>1:raise ValueError('Snapshot cutoff stale/future')
        if type(snapshot.head_sequence) is not int or snapshot.head_sequence!=len(events):raise ValueError('Incomplete event sequence')
        token=chain.release.operation.reservation.identity.token
        subjects={chain_digest(chain),chain.create.closure.inventory_sha256,chain.release.closure.inventory_sha256}
        if chain.closure is not None:subjects.add(chain.closure.inventory_sha256)
        ids=set();last_time=0.;adverse=False
        for index,event in enumerate(events,1):
            if type(event.sequence) is not int or event.sequence!=index or not hex_digest(event.event_id) or event.event_id in ids:raise ValueError('Duplicate/gapped event identity')
            ids.add(event.event_id)
            if event.invocation_token!=token or event.subject_digest not in subjects or event.clock_domain!=expected_clock:raise ValueError('Foreign event binding')
            if type(event.observed_at) not in (int,float) or not math.isfinite(event.observed_at) or not last_time<=event.observed_at<=snapshot.cutoff:raise ValueError('Event ordering/cutoff mismatch')
            last_time=event.observed_at
            if type(event.kind) is not str or event.kind not in ('ADVERSE','UNKNOWN','INFORMATIONAL'):raise ValueError('Unsupported event type')
            adverse |= event.kind in ('ADVERSE','UNKNOWN')
        if snapshot_digest(chain,events,snapshot,publisher,destination)!=snapshot.inventory_sha256:raise ValueError('Snapshot evidence commitment mismatch')
        answer=check(plan,chain.create,chain.release,publisher,destination,snapshot.cutoff,
                     chain.current,chain.reaped,chain.deliveries,chain.closure)
        base.update(snapshot_id=snapshot.snapshot_id,inventory_sha256=snapshot.inventory_sha256,
                    chain_status=answer['status'])
        if answer['status'] not in ('CHAIN_CONSISTENT','REAPED_OBSERVED'):raise ValueError('Predecessor chain withheld')
        if adverse:raise ValueError('Late adverse/unknown evidence withholds current reliance')
        return dict(base,status='ELIGIBLE_WITHIN_SNAPSHOT',reason='Supplied snapshot only; no operational authority')
    except (ValueError,TypeError,AttributeError,KeyError,RecursionError) as exc:return dict(base,reason=str(exc)[:256])
