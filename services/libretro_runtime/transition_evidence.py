"""Static predecessor/termination evidence checks; no process actions.
Historical ordering and completeness remain externally authenticated obligations.
"""
from dataclasses import dataclass,asdict
import math
from .journal_binding import reconcile,Delivery,Closure
from .manager_reconciliation import ManagerObservation
from .launch_boundary import digest,hex_digest
from .operation_journal import wire
import hashlib

@dataclass(frozen=True)
class BoundOperation:
    operation: object
    intent: bytes
    result: bytes
    incidents: tuple
    observation: ManagerObservation
    deliveries: tuple
    closure: Closure

@dataclass(frozen=True)
class ReapedEvidence:
    invocation_token: str
    release_inventory: str
    observation_sha256: str
    transition_id: str
    exit_code: int
    all_processes_reaped: bool
    authority_assessment: str


def check(plan,create,release,publisher,destination,now,current=None,reaped=None,deliveries=(),closure=None):
    denied={'status':'WITHHELD','execution_authorized':False,'replay_authorized':False,'operational_qualification':False}
    try:
        if type(create) is not BoundOperation or type(release) is not BoundOperation:raise ValueError('Both predecessor records required')
        if create.operation.kind!='CREATE' or release.operation.kind!='RELEASE' or create.operation.reservation!=release.operation.reservation:
            raise ValueError('Foreign or wrong predecessor operation')
        if type(now) not in (int,float) or not math.isfinite(now):raise ValueError('Invalid clock')
        times=[create.observation.observed_at,release.observation.observed_at]
        if any(type(x) not in (int,float) or not math.isfinite(x) for x in times) or not 0<=times[0]<=times[1]<=now:
            raise ValueError('Predecessor ordering mismatch')
        answers=[]
        for item in (create,release):
            # Historical snapshots validated at their recorded cutoff, not treated
            # as fresh current observations. Clock provenance is external.
            a=reconcile(plan,item.operation,item.intent,item.result,item.incidents,item.observation,
                        item.deliveries,item.closure,publisher,destination,item.observation.observed_at)
            if a['status']!='OBSERVED':raise ValueError('Predecessor evidence withheld: '+a.get('reason',''))
            answers.append(a)
        if current is None:
            if reaped is not None or deliveries or closure is not None:raise ValueError('Partial transition evidence')
            if now-times[1]>1:raise ValueError('Release observation stale')
            return dict(denied,status='CHAIN_CONSISTENT',reason='Bound CREATE and RELEASE snapshots',
                        create_inventory=answers[0]['inventory_sha256'],release_inventory=answers[1]['inventory_sha256'])
        if type(current) is not ManagerObservation or type(reaped) is not ReapedEvidence:raise ValueError('Exact reaping evidence required')
        token=release.operation.reservation.identity.token
        if current.invocation_token!=token or reaped.invocation_token!=token or current.state!='REAPED':raise ValueError('Foreign/non-reaped transition')
        if type(current.observed_at) not in (int,float) or not math.isfinite(current.observed_at) or not times[1]<=current.observed_at<=now or now-current.observed_at>1:raise ValueError('Reaping observation ordering/freshness')
        if any(not hex_digest(x) for x in (current.observation_id,current.authority_assessment,reaped.transition_id,reaped.authority_assessment)):raise ValueError('Missing authority identity')
        obs_sha=hashlib.sha256(wire(asdict(current))).hexdigest()
        if reaped.release_inventory!=answers[1]['inventory_sha256'] or reaped.observation_sha256!=obs_sha:raise ValueError('Transition digest mismatch')
        if reaped.all_processes_reaped is not True or type(reaped.exit_code) is not int or not -255<=reaped.exit_code<=255:raise ValueError('Unestablished reaping/exit')
        hashes=(obs_sha,hashlib.sha256(wire(asdict(reaped))).hexdigest())
        if type(deliveries) is not tuple or len(deliveries)!=2 or any(type(d) is not Delivery for d in deliveries):raise ValueError('Missing transition deliveries')
        if len({d.receipt_id for d in deliveries})!=2 or {d.record_sha256 for d in deliveries}!=set(hashes):raise ValueError('Transition receipt binding')
        for d in deliveries:
            if not hex_digest(d.receipt_id) or d.publisher!=publisher or d.destination!=destination or d.acknowledged is not True:raise ValueError('Unconfirmed transition delivery')
        bound=digest({'domain':'d1-reaped-chain-v1','create':answers[0]['inventory_sha256'],
                      'release':answers[1]['inventory_sha256'],'observation':asdict(current),
                      'reaped':asdict(reaped),'deliveries':[asdict(d) for d in deliveries]})
        if type(closure) is not Closure or closure.complete is not True or not hex_digest(closure.authority_assessment) or closure.inventory_sha256!=bound:raise ValueError('Transition inventory not closed')
        return dict(denied,status='REAPED_OBSERVED',reason='Bound reaping assertion; not successful execution',inventory_sha256=bound,exit_code=reaped.exit_code)
    except (ValueError,TypeError,AttributeError,KeyError) as exc:return dict(denied,reason=str(exc)[:256])
