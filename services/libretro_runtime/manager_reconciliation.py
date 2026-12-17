"""Mockable append-only incident publication and invocation observation checks.
No service calls, process control, authentication or durable store implementation.
"""
from dataclasses import dataclass,asdict
import math
from .launch_boundary import digest,hex_digest

@dataclass(frozen=True)
class ConflictIncident:
    incident_id: str
    invocation_token: str
    operation_key: str
    expected_digest: str
    observed_digest: str

    def record(self):
        fields=asdict(self)
        if any(not hex_digest(v) for v in fields.values()):raise ValueError('Invalid incident identity')
        return {'version':1,'kind':'operation_conflict',**fields}

class IncidentPublisher:
    def __init__(self,store):self.store=store;self.attempted=set();self.records=[]
    def publish(self,incident):
        if type(incident) is not ConflictIncident:raise ValueError('Exact incident required')
        record=incident.record()
        if incident.incident_id in self.attempted:raise RuntimeError('Incident cannot be rewritten or retried')
        self.attempted.add(incident.incident_id);self.records.append(record)
        try:
            ack=self.store.append_once(incident.incident_id,dict(record))
            return type(ack) is str and ack==digest(record)
        except Exception:return False

@dataclass(frozen=True)
class ManagerObservation:
    invocation_token: str
    observation_id: str
    observed_at: float
    state: str
    authority_assessment: str


def assess(invocation_token,operation_key,journal_status,observation,incidents,inventory_closed,now):
    """Caller supplies externally authenticated observations and closed inventory.
    Neither constructor nor positive result establishes either external assertion.
    Any matching conflict permanently withholds this snapshot; no resolution API.
    """
    result={'status':'WITHHELD','reason':'Invalid/incomplete evidence',
            'execution_authorized':False,'replay_authorized':False,'operational_qualification':False}
    try:
        if not hex_digest(invocation_token) or not hex_digest(operation_key):raise ValueError('Invalid expected identity')
        if inventory_closed is not True or type(incidents) is not tuple or len(incidents)>128:raise ValueError('Incomplete incident inventory')
        ids=set()
        for incident in incidents:
            if type(incident) is not ConflictIncident:raise ValueError('Malformed incident')
            incident.record()
            if incident.incident_id in ids:raise ValueError('Duplicate incident identity')
            ids.add(incident.incident_id)
            if incident.invocation_token!=invocation_token or incident.operation_key!=operation_key:raise ValueError('Foreign incident inventory')
        if incidents:raise ValueError('Unresolved conflict incident')
        if type(observation) is not ManagerObservation or observation.invocation_token!=invocation_token:raise ValueError('Foreign manager observation')
        if not hex_digest(observation.observation_id) or not hex_digest(observation.authority_assessment):raise ValueError('Missing assessment identity')
        if type(now) not in (int,float) or type(observation.observed_at) not in (int,float) or not math.isfinite(now) or not math.isfinite(observation.observed_at) or not 0<=now-observation.observed_at<=1:raise ValueError('Stale/future observation')
        if journal_status not in ('COMPLETED','FAILED','UNKNOWN','WITHHELD') or type(journal_status) is not str:raise ValueError('Invalid journal outcome')
        if observation.state not in ('GATED','RUNNING','REAPED','ABSENT','UNKNOWN') or type(observation.state) is not str:raise ValueError('Invalid manager state')
        if journal_status!='COMPLETED':raise ValueError('Operation completion remains unresolved or failed')
        if observation.state in ('ABSENT','UNKNOWN'):raise ValueError('No affirmative invocation state')
        result.update(status='OBSERVED',reason='Completed journal and fresh invocation observation; no transition authorization',manager_state=observation.state)
    except (ValueError,TypeError) as exc:result['reason']=str(exc)
    return result
