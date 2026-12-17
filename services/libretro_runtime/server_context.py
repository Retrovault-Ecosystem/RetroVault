"""Server mapping and read-only receipt recovery; external authorities required.
No authentication, durable replay ledger, store or operational endpoint provided.
"""
from dataclasses import dataclass,asdict
import hashlib
from .broker_authority import ProcessIdentity
from .authenticated_channel import bounded
from .launch_boundary import hex_digest,digest
from .manager_fence import ConsumptionResult,ConsumptionReceipt,ExecutionPermit

@dataclass(frozen=True)
class ServerContext:
    identity: ProcessIdentity
    caller: str
    session: str
    epoch: str

@dataclass(frozen=True)
class ContextAssessment:
    context_digest: str
    request_digest: str
    sequence: int
    allowed: bool

class ServerMapping:
    def __init__(self,context,authority,fence):
        if (type(context) is not ServerContext or type(context.identity) is not ProcessIdentity or
            not all(hex_digest(x) for x in (context.caller,context.session,context.epoch))):
            raise ValueError('Frozen server context required')
        self.context=context;self.authority=authority;self.fence=fence;self.sequence=0
        self.context_digest=digest(asdict(context))

    def dispatch(self,sequence,operation,payload,apply):
        if type(sequence) is not int or sequence!=self.sequence+1 or sequence>128:
            raise ValueError('Invalid or replayed sequence')
        if operation not in ('CREATE','RELEASE') or type(operation) is not str:
            raise ValueError('Unsupported manager operation')
        raw=bounded({'sequence':sequence,'operation':operation,'payload':payload})
        request=hashlib.sha256(raw).hexdigest()
        self.sequence=sequence # Consume before potentially ambiguous external assessment.
        a=self.authority.assess(self.context,request,sequence)
        if (type(a) is not ContextAssessment or a.context_digest!=self.context_digest or
            a.request_digest!=request or type(a.sequence) is not int or a.sequence!=sequence or a.allowed is not True):
            raise RuntimeError('Server request not authorized')
        # Permit epoch must match the assessed session; manager still fences at consumption.
        return self.fence.dispatch_payload(self.context.identity,operation,payload,apply,expected_epoch=self.context.epoch)


def recover_receipt(reader,permit,receipt_id):
    """Read a trusted immutable record; never accepts a callback or executor.
    Reader authenticates source/completeness; matching fields do not prove either.
    """
    denied={'status':'WITHHELD','execution_authorized':False,'replay_authorized':False}
    if type(permit) is not ExecutionPermit or not hex_digest(receipt_id):return denied
    try:
        result=reader.read(permit.slot,receipt_id)
        if type(result) is not ConsumptionResult or type(result.receipt) is not ConsumptionReceipt:return denied
        r=result.receipt
        request=digest({'domain':'d1-manager-request-v1','identity':asdict(permit.identity),
                        'operation':permit.operation,'binding':permit.binding})
        if (type(result.response) is not bytes or len(result.response)>65536 or
            r.receipt_id!=receipt_id or r.permit_digest!=permit.commitment or r.slot!=permit.slot or
            r.epoch!=permit.epoch or r.request_digest!=request or r.consumed is not True or
            r.response_digest!=hashlib.sha256(result.response).hexdigest()):return denied
        return {**denied,'status':'RECOVERED_RECORD_ONLY','receipt':r,'response':result.response}
    except Exception:return denied
