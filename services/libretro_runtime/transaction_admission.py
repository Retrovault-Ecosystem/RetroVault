"""Bounded transaction client, with no database or operational authentication.

Trusted construction supplies frozen operations/bindings and session epoch.
store.atomic(callback) must serialize, commit all writes before returning, and
never replay callbacks. tx.read/insert operate on immutable byte slots. Any
exception may mean commit occurred. Epoch validation/revocation, authorization,
durability, rollback protection and deadlines are external obligations.
"""
from dataclasses import dataclass
from .operation_journal import Operation,OperationJournal,wire
from .launch_boundary import hex_digest,digest

@dataclass(frozen=True)
class EligibilityAssessment:
    request_digest: str
    epoch: str
    eligible: bool
    assessment_id: str

@dataclass(frozen=True)
class ExpectedOperation:
    operation: Operation
    binding: str

class TransactionAdmission:
    def __init__(self,plan,create,release,epoch,store,eligibility=None):
        if type(create) is not ExpectedOperation or type(release) is not ExpectedOperation:
            raise ValueError('Frozen expectations required')
        if (type(create.operation) is not Operation or type(release.operation) is not Operation or
            create.operation.kind!='CREATE' or release.operation.kind!='RELEASE' or
            create.operation.reservation!=release.operation.reservation or not hex_digest(epoch)):
            raise ValueError('Invalid authority configuration')
        if not hex_digest(create.binding) or type(release.binding) is not str or not 0<len(release.binding)<=128:
            raise ValueError('Invalid expected binding')
        self.store=store;self.entries={};self.attempted=set()
        self.epoch=epoch;self.eligibility=eligibility;self.busy=False
        for e in (create,release):
            op=e.operation;intent=op.intent(plan)
            ack=wire({'version':1,'domain':'d1-fresh-journal-admission','intent':intent.hex(),'binding':e.binding,'fresh':True})
            owner=wire({'epoch':epoch,'claim':ack.hex()})
            result=OperationJournal(None).result_bytes(plan,op,'COMPLETED')
            self.entries[op.key]=(intent,ack,owner,result)
        self.create_key=create.operation.key;self.release_key=release.operation.key

    def claim_once(self,key,raw,ack,predecessor):
        if type(key) is not str or key not in self.entries:raise ValueError('Unknown slot')
        intent,expected,owner,result=self.entries[key]
        prior=self.entries[self.create_key]
        if (type(raw) is not bytes or raw!=intent or type(ack) is not bytes or ack!=expected or
            (key==self.create_key and predecessor is not None) or
            (key==self.release_key and (type(predecessor) is not bytes or predecessor!=prior[1]))):
            raise ValueError('Claim differs from independent expectation')
        self._once(key,'claim')
        def claim(tx):
            if any(tx.read(key+'/'+s) is not None for s in ('intent','result','owner')):
                raise RuntimeError('Existing operation; no fresh authority')
            if key==self.release_key:
                for suffix,value in zip(('intent','owner','result'),(prior[0],prior[2],prior[3])):
                    if tx.read(self.create_key+'/'+suffix)!=value:raise RuntimeError('Predecessor unavailable')
            tx.insert(key+'/intent',intent);tx.insert(key+'/owner',owner)
            return expected
        answer=self._transaction(key,'claim',claim)
        if type(answer) is not bytes or answer!=expected:raise RuntimeError('Uncertain commit acknowledgment')
        return answer

    def finish_once(self,key,claim,raw):
        if type(key) is not str or key not in self.entries:raise ValueError('Unknown slot')
        intent,expected,owner,result=self.entries[key]
        if type(claim) is not bytes or claim!=expected or type(raw) is not bytes or raw!=result:
            raise ValueError('Completion differs from independent expectation')
        self._once(key,'finish')
        def finish(tx):
            if tx.read(key+'/intent')!=intent or tx.read(key+'/owner')!=owner:
                raise RuntimeError('Claim owner mismatch')
            if tx.read(key+'/result') is not None:raise RuntimeError('Completion already recorded')
            tx.insert(key+'/result',result)
            tx.insert(key+'/completion-event',wire({'owner':owner.hex(),'result':result.hex()}))
            return result
        answer=self._transaction(key,'finish',finish)
        if type(answer) is not bytes or answer!=result:raise RuntimeError('Uncertain completion acknowledgment')
        return answer

    def _once(self,key,phase):
        if (key,phase) in self.attempted:raise RuntimeError('Attempt consumed')
        self.attempted.add((key,phase))

    def _transaction(self,key,phase,callback):
        if self.busy:raise RuntimeError('Reentrant transaction')
        request=digest({'domain':'d1-transaction-eligibility-v1','key':key,
                        'phase':phase,'epoch':self.epoch,
                        'records':[x.hex() for x in self.entries[key]],
                        'predecessor':[x.hex() for x in self.entries[self.create_key]]})
        def check():
            if self.eligibility is None:raise RuntimeError('Eligibility authority required')
            a=self.eligibility.assess(request,self.epoch)
            if (type(a) is not EligibilityAssessment or a.request_digest!=request or
                a.epoch!=self.epoch or a.eligible is not True or not hex_digest(a.assessment_id)):
                raise RuntimeError('Request eligibility unavailable')
        self.busy=True;calls=0;completed=False;active=True;violation=False
        def guarded(tx):
            nonlocal calls,completed,violation
            calls+=1
            if not active or calls!=1:
                violation=True
                raise RuntimeError('Transaction callback replay or late call')
            check()
            result=callback(tx)
            check();completed=True
            return result
        try:
            check()
            answer=self.store.atomic(guarded)
            if calls!=1 or not completed or violation:raise RuntimeError('Store callback contract violated')
            check() # Revocation after commit withholds acknowledgment; never rolls back history.
            return answer
        finally:
            active=False;self.busy=False
