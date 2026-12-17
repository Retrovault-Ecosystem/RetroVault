"""Manager-side dispatch contract; no service, persistence or process execution.

Trusted permit lookup must authenticate journal ownership and current authority.
consumer.consume_and_apply must serialize epoch comparison, durable one-shot
consumption and operation acceptance with revocation. It must never retry the
callback. Failure after consumption is UNKNOWN, never permission to replay.
The application callback must target the permit's immutable invocation.
"""
from dataclasses import dataclass,asdict
from .broker_authority import ProcessIdentity
from .launch_boundary import digest,hex_digest
import hashlib

@dataclass(frozen=True)
class ConsumptionReceipt:
    request_digest: str
    permit_digest: str
    slot: str
    epoch: str
    response_digest: str
    receipt_id: str
    consumed: bool

@dataclass(frozen=True)
class ConsumptionResult:
    response: bytes
    receipt: ConsumptionReceipt

@dataclass(frozen=True)
class ExecutionPermit:
    identity: ProcessIdentity
    operation: str
    binding: str
    epoch: str
    intent_digest: str
    claim_digest: str

    @property
    def slot(self):
        return digest({'domain':'d1-manager-operation-slot-v1',
                       'run':self.identity.run_id,'operation':self.operation})

    @property
    def commitment(self):return digest({'domain':'d1-manager-permit-v1',**asdict(self)})

class ManagerFence:
    def __init__(self,permits,consumer):
        self.permits=permits;self.consumer=consumer;self.attempted=set()
        self.receipts=[]

    def dispatch_payload(self,identity,operation,payload,apply,*,expected_epoch=None):
        """identity comes from authenticated session authority, not payload.
        Envelope/session/sequence verification remains the upstream server's job.
        """
        if type(identity) is not ProcessIdentity or operation not in ('CREATE','RELEASE'):
            raise ValueError('Authenticated invocation required')
        fields={'identity','plan_digest','transfer_commitment'} if operation=='CREATE' else {'identity','observation_id'}
        if type(payload) is not dict or payload.keys()!=fields:raise ValueError('Unexpected payload fields')
        supplied=payload['identity'];expected=asdict(identity)
        if (type(supplied) is not dict or supplied.keys()!=expected.keys() or
            any(type(supplied[k]) is not str or supplied[k]!=v for k,v in expected.items())):
            raise ValueError('Foreign request identity')
        if operation=='CREATE' and payload['plan_digest']!=identity.plan_sha256:
            raise ValueError('Foreign request plan')
        binding=payload['transfer_commitment'] if operation=='CREATE' else payload['observation_id']
        return self.dispatch(identity,operation,binding,apply,expected_epoch=expected_epoch)

    def dispatch(self,identity,operation,binding,apply,*,expected_epoch=None):
        if (type(identity) is not ProcessIdentity or operation not in ('CREATE','RELEASE') or
            type(operation) is not str or type(binding) is not str or not 0<len(binding)<=128):
            raise ValueError('Invalid manager request')
        if operation=='CREATE' and not hex_digest(binding):raise ValueError('Transfer digest required')
        p=self.permits.lookup(identity,operation)
        if (type(p) is not ExecutionPermit or p.identity!=identity or p.operation!=operation or
            p.binding!=binding or not all(hex_digest(x) for x in (p.epoch,p.intent_digest,p.claim_digest))):
            raise RuntimeError('Exact authenticated permit required')
        if expected_epoch is not None and (not hex_digest(expected_epoch) or p.epoch!=expected_epoch):
            raise RuntimeError('Session/permit epoch mismatch')
        if p.slot in self.attempted:raise RuntimeError('Manager attempt already consumed')
        self.attempted.add(p.slot)
        request=digest({'domain':'d1-manager-request-v1','identity':asdict(identity),
                        'operation':operation,'binding':binding})
        calls=0;active=True;violation=False;observed=None
        def once():
            nonlocal calls,violation,observed
            calls+=1
            if not active or calls!=1:
                violation=True;raise RuntimeError('Manager callback replay')
            observed=apply()
            if type(observed) is not bytes or len(observed)>65536:
                raise RuntimeError('Invalid bounded manager response')
            return observed
        try:
            result=self.consumer.consume_and_apply(p,request,once)
            if calls!=1 or violation:raise RuntimeError('Manager acceptance uncertain')
            if type(result) is not ConsumptionResult or type(result.receipt) is not ConsumptionReceipt:
                raise RuntimeError('Consumption receipt required')
            receipt=result.receipt
            if (type(observed) is not bytes or type(result.response) is not bytes or result.response!=observed or
                receipt.request_digest!=request or receipt.permit_digest!=p.commitment or
                receipt.slot!=p.slot or receipt.epoch!=p.epoch or receipt.consumed is not True or
                not hex_digest(receipt.receipt_id) or receipt.response_digest!=hashlib.sha256(observed).hexdigest()):
                raise RuntimeError('Consumption receipt binding mismatch')
            self.receipts.append(receipt)
            return result.response
        finally:active=False
