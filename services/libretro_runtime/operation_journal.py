"""Pure operation-journal decisions. No create/release executor is present.

External journal contract: authenticated, linearizable immutable slot insertion,
complete reads and permanent retention. Mock tests do not establish these facts.
Every returned decision denies execution/replay authority, including COMPLETED.
"""
from dataclasses import dataclass, asdict
import json
import hashlib
from .launch_boundary import digest,hex_digest
from .reservation_ledger import ReservationProposal


def wire(record):
    return json.dumps(record,sort_keys=True,separators=(',', ':'),allow_nan=False).encode()

@dataclass(frozen=True)
class Operation:
    reservation: ReservationProposal
    kind: str
    request_id: str

    def intent(self,plan):
        if type(self.reservation) is not ReservationProposal or self.kind not in ('CREATE','RELEASE') or type(self.kind) is not str or not hex_digest(self.request_id):
            raise ValueError('Invalid operation')
        reservation=self.reservation.bytes(plan)
        return wire({'version':1,'domain':'d1-operation-intent-v1',
                     'reservation_sha256':hashlib.sha256(reservation).hexdigest(),
                     'identity':asdict(self.reservation.identity),'kind':self.kind,'request_id':self.request_id})

    @property
    def key(self):
        return digest({'domain':'d1-operation-slot-v1','reservation_key':self.reservation.key,'kind':self.kind})


class OperationJournal:
    def __init__(self,journal):
        self.journal=journal;self.attempted=set();self.receipts=[]

    def decision(self,status,reason):
        d={'status':status,'reason':reason,'execution_authorized':False,'replay_authorized':False,
           'durability_verified':False}
        self.receipts.append(d);return dict(d)

    def inspect(self,plan,op):
        """Read-only recovery: never inserts and never calls an executor."""
        raw=op.intent(plan)
        self.attempted.add((op.key,'intent'))
        self.attempted.add((op.key,'result'))
        try:
            intent=self.journal.read(op.key+'/intent')
            result=self.journal.read(op.key+'/result')
            if intent is None and result is None:return self.decision('WITHHELD','No authoritative operation history')
            if type(intent) is not bytes or intent!=raw:return self.decision('WITHHELD','Missing/conflicting intent')
            if result is None:return self.decision('UNKNOWN','Intent exists; completion unknown; do not replay')
            if type(result) is not bytes or len(result)>4096:return self.decision('WITHHELD','Invalid completion record')
            # Compare canonical exact bytes, never accept arbitrary JSON fields.
            for outcome in ('COMPLETED','FAILED'):
                expected=self.result_bytes(plan,op,outcome)
                if result==expected:return self.decision(outcome,'Recorded outcome only; current process state unverified')
            return self.decision('WITHHELD','Conflicting completion record')
        except Exception as exc:return self.decision('WITHHELD','Journal unavailable: '+type(exc).__name__)

    def result_bytes(self,plan,op,outcome):
        if outcome not in ('COMPLETED','FAILED') or type(outcome) is not str:raise ValueError('Invalid outcome')
        return wire({'version':1,'domain':'d1-operation-result-v1',
                     'intent_sha256':hashlib.sha256(op.intent(plan)).hexdigest(),'outcome':outcome})

    def _insert(self,key,raw,phase):
        marker=(key,phase)
        if marker in self.attempted:raise RuntimeError('No replay after attempt/recovery')
        self.attempted.add(marker)
        try:
            ack=self.journal.insert_once(key+'/'+phase,raw)
            if type(ack) is not str or ack!=hashlib.sha256(raw).hexdigest():
                return self.decision('WITHHELD','Conflicting or uncertain journal acknowledgment')
            return self.decision('RECORDED','Exact immutable record acknowledged')
        except Exception as exc:return self.decision('UNKNOWN','Publication uncertain: '+type(exc).__name__)

    def record_intent(self,plan,op,create=None):
        raw=op.intent(plan)
        if op.kind=='RELEASE':
            if type(create) is not Operation or create.kind!='CREATE' or create.reservation!=op.reservation:
                return self.decision('WITHHELD','Matching create operation required')
            if self.inspect(plan,create)['status']!='COMPLETED':
                return self.decision('WITHHELD','Create completion not established')
        return self._insert(op.key,raw,'intent')

    def record_result(self,plan,op,outcome):
        raw=self.result_bytes(plan,op,outcome)
        try:
            if self.journal.read(op.key+'/intent')!=op.intent(plan):
                return self.decision('WITHHELD','Exact intent prerequisite missing')
        except Exception as exc:return self.decision('WITHHELD','Intent read unavailable: '+type(exc).__name__)
        # Outcome is an external observer assertion; this module authenticates none.
        return self._insert(op.key,raw,'result')
