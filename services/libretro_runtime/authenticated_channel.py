"""Bounded source-level broker/receiver protocol with injected trust authorities.
No socket, credential probe, cryptography, FD transfer or service activation.
The external exchange MUST use the authenticated session, enforce the deadline
while blocked, and never reconnect/fallback/retry. Python verdicts prove nothing.
"""
from dataclasses import dataclass,asdict
import json,hashlib,math
from .launch_boundary import digest,hex_digest

SCOPES={'CONTROL':frozenset(('CREATE','OBSERVE','RELEASE','STATUS')),
        'TERMINATION':frozenset(('TERMINATE',)),
        'RECEIVER':frozenset(('RECEIVE_METADATA','ACK_TRANSFER','REJECT_TRANSFER'))}

@dataclass(frozen=True)
class ChannelPolicy:
    peer_key: str
    endpoint_digest: str
    session_id: str
    invocation_token: str
    plan_digest: str
    purpose: str

@dataclass(frozen=True)
class PeerSession:
    policy_digest: str
    assessment_id: str

@dataclass(frozen=True)
class RequestGrant:
    policy_digest: str
    request_sha256: str
    assessment_id: str
    allowed: bool

@dataclass(frozen=True)
class VerifiedReply:
    policy_digest: str
    request_sha256: str
    reply_sha256: str
    assessment_id: str
    accepted: bool


def bounded(value):
    nodes=0
    def walk(v,depth):
        nonlocal nodes
        nodes+=1
        if nodes>512 or depth>8:raise ValueError('Payload structure limit')
        if type(v) is dict:
            if len(v)>64:raise ValueError('Object width limit')
            for k,x in v.items():
                if type(k) is not str or len(k)>128:raise ValueError('Invalid payload key')
                walk(x,depth+1)
        elif type(v) in (list,tuple):
            if len(v)>128:raise ValueError('Array width limit')
            for x in v:walk(x,depth+1)
        elif type(v) is str:
            if len(v)>4096:raise ValueError('String limit')
        elif type(v) is int:
            if not -(2**63)<=v<2**63:raise ValueError('Integer limit')
        elif type(v) not in (bool,type(None)):raise ValueError('Unsupported payload type')
    walk(value,0)
    raw=json.dumps(value,sort_keys=True,separators=(',', ':'),allow_nan=False).encode()
    if len(raw)>65536:raise ValueError('Frame limit')
    return raw


class AuthenticatedChannel:
    def __init__(self,policy,verifier,authorizer,exchange,clock):
        if type(policy) is not ChannelPolicy or policy.purpose not in SCOPES:raise ValueError('Invalid channel policy')
        if any(not hex_digest(getattr(policy,k)) for k in ('peer_key','endpoint_digest','session_id','invocation_token','plan_digest')):raise ValueError('Missing pinned identity')
        self.policy=policy;self.policy_digest=digest(asdict(policy))
        self.verifier=verifier;self.authorizer=authorizer;self.exchange=exchange;self.clock=clock
        self.sequence=0;self.failed=False;self.busy=False;self.last_time=None;self.receipts=[]

    def now(self):
        t=self.clock()
        if type(t) not in (int,float) or not math.isfinite(t) or t<0 or (self.last_time is not None and t<self.last_time):raise ValueError('Invalid transport clock')
        self.last_time=t;return t

    def call(self,operation,payload):
        if self.failed or self.busy:raise RuntimeError('Channel unavailable; no retry')
        self.busy=True;record={'sequence':self.sequence+1,'policy_digest':self.policy_digest,'operation':operation if type(operation) is str and len(operation)<64 else 'INVALID','outcome':'FAILED','request_sha256':None,'reply_sha256':None}
        try:
            if self.sequence>=128:raise ValueError('Session request limit')
            if type(operation) is not str or operation not in SCOPES[self.policy.purpose]:raise ValueError('Operation outside channel purpose')
            if type(payload) is not dict:raise ValueError('Object payload required')
            start=self.now();deadline=start+1.
            # Session validation precedes ANY exchange with the destination.
            session=self.verifier.establish(self.policy)
            if type(session) is not PeerSession or session.policy_digest!=self.policy_digest or not hex_digest(session.assessment_id):raise ValueError('Unauthenticated/mismatched peer session')
            request={'version':1,'policy_digest':self.policy_digest,'sequence':self.sequence+1,'operation':operation,'payload':payload}
            raw=bounded(request);request_hash=hashlib.sha256(raw).hexdigest();record['request_sha256']=request_hash
            grant=self.authorizer.authorize(self.policy,request_hash)
            if type(grant) is not RequestGrant or grant.policy_digest!=self.policy_digest or grant.request_sha256!=request_hash or grant.allowed is not True or not hex_digest(grant.assessment_id):raise ValueError('Request authorization not established')
            if self.now()>=deadline:raise RuntimeError('Deadline before transport')
            self.sequence+=1 # Consume before exchange; uncertain send cannot replay.
            reply=self.exchange.exchange(session,raw,deadline)
            if self.now()>=deadline:raise RuntimeError('Transport deadline exceeded')
            if type(reply) is not bytes or len(reply)>65536:raise ValueError('Invalid response frame')
            reply_hash=hashlib.sha256(reply).hexdigest();record['reply_sha256']=reply_hash
            attestation=self.verifier.verify_response(session,request_hash,reply)
            if (type(attestation) is not VerifiedReply or attestation.policy_digest!=self.policy_digest or
                attestation.request_sha256!=request_hash or attestation.reply_sha256!=reply_hash or
                attestation.accepted is not True or not hex_digest(attestation.assessment_id)):raise ValueError('Response authentication/binding failed')
            if self.now()>=deadline:raise RuntimeError('Verification deadline exceeded')
            def pairs(items):
                d={}
                for k,v in items:
                    if k in d:raise ValueError('Duplicate response key')
                    d[k]=v
                return d
            result=json.loads(reply,object_pairs_hook=pairs)
            if bounded(result)!=reply or type(result) is not dict or result.keys()!={'version','policy_digest','sequence','request_sha256','operation','outcome','payload'}:raise ValueError('Noncanonical response schema')
            if type(result['version']) is not int or result['version']!=1 or type(result['sequence']) is not int or result['sequence']!=self.sequence or result['policy_digest']!=self.policy_digest or result['request_sha256']!=request_hash or result['operation']!=operation:raise ValueError('Replayed/foreign response')
            if result['outcome']!='OK' or type(result['payload']) is not dict:raise ValueError('Remote rejection or uncertain outcome')
            if self.now()>=deadline:raise RuntimeError('Response validation deadline exceeded')
            record['outcome']='VERIFIED_BY_INJECTED_AUTHORITIES'
            return result['payload']
        except Exception as exc:
            self.failed=True;record['error']=type(exc).__name__+': '+str(exc)[:256];raise
        finally:
            self.busy=False
            if len(self.receipts)<129:self.receipts.append(record)
