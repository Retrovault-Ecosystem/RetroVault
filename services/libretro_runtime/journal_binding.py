"""Exact-byte journal/incident binding. External attestations remain unverified.
No network, ledger mutation, process control or operational authorization.
"""
from dataclasses import dataclass,asdict
import hashlib
from .launch_boundary import digest,hex_digest
from .operation_journal import Operation,wire
from .manager_reconciliation import ConflictIncident,ManagerObservation,assess

@dataclass(frozen=True)
class Delivery:
    record_sha256: str
    receipt_id: str
    publisher: str
    destination: str
    acknowledged: bool

@dataclass(frozen=True)
class Closure:
    inventory_sha256: str
    authority_assessment: str
    complete: bool


def inventory(op,intent,result,incidents,observation,deliveries):
    """Commit every supplied byte and receipt field; closure cannot omit incidents."""
    sha=lambda b:hashlib.sha256(b).hexdigest()
    return digest({'domain':'d1-journal-evidence-v1','operation_key':op.key,
                   'intent':sha(intent),'result':sha(result),
                   'incidents':[sha(wire(x.record())) for x in incidents],
                   'observation':asdict(observation),'deliveries':[asdict(x) for x in deliveries]})


def reconcile(plan,op,intent,result,incidents,observation,deliveries,closure,publisher,destination,now):
    denied={'status':'WITHHELD','execution_authorized':False,'replay_authorized':False,'operational_qualification':False}
    try:
        if type(op) is not Operation or type(intent) is not bytes or type(result) is not bytes or len(intent)>4096 or len(result)>4096:raise ValueError('Invalid journal inputs')
        if type(incidents) is not tuple or len(incidents)>128 or any(type(x) is not ConflictIncident for x in incidents):raise ValueError('Invalid incident inventory')
        if type(observation) is not ManagerObservation:raise ValueError('Invalid observation')
        if type(deliveries) is not tuple or len(deliveries)>131 or any(type(x) is not Delivery for x in deliveries):raise ValueError('Invalid delivery inventory')
        if not hex_digest(publisher) or not hex_digest(destination):raise ValueError('Expected publication authority required')
        if intent!=op.intent(plan):raise ValueError('Original intent bytes mismatch')
        expected=lambda state:wire({'version':1,'domain':'d1-operation-result-v1','intent_sha256':hashlib.sha256(intent).hexdigest(),'outcome':state})
        status='COMPLETED' if result==expected('COMPLETED') else 'FAILED' if result==expected('FAILED') else 'UNKNOWN'
        records=(intent,result)+tuple(wire(x.record()) for x in incidents)+(wire(asdict(observation)),)
        hashes=[hashlib.sha256(x).hexdigest() for x in records]
        if len(set(hashes))!=len(hashes) or len(deliveries)!=len(hashes):raise ValueError('Duplicate or incomplete evidence')
        seen=set();ids=set()
        for d in deliveries:
            if any(not hex_digest(v) for v in (d.record_sha256,d.receipt_id,d.publisher,d.destination)) or d.acknowledged is not True:raise ValueError('Unconfirmed delivery')
            if d.publisher!=publisher or d.destination!=destination or d.record_sha256 not in hashes or d.record_sha256 in seen or d.receipt_id in ids:raise ValueError('Conflicting delivery identity')
            seen.add(d.record_sha256);ids.add(d.receipt_id)
        bound=inventory(op,intent,result,incidents,observation,deliveries)
        if type(closure) is not Closure or closure.complete is not True or not hex_digest(closure.authority_assessment) or closure.inventory_sha256!=bound:raise ValueError('Closure not bound to exact inventory')
        answer=assess(op.reservation.identity.token,op.key,status,observation,incidents,True,now)
        # Current snapshot consistency, not retrospective invalidation of a
        # completion event. Later states require their own transition evidence.
        expected_state={'CREATE':'GATED','RELEASE':'RUNNING'}[op.kind]
        if answer['status']=='OBSERVED' and observation.state!=expected_state:
            answer.update(status='WITHHELD',reason='Current manager state requires additional transition evidence for '+op.kind)
        answer['operation_kind']=op.kind
        answer['expected_manager_state']=expected_state
        answer['inventory_sha256']=bound
        return answer
    except (ValueError,TypeError,AttributeError,KeyError) as exc:
        return dict(denied,reason=str(exc)[:256])
