"""Method-specific JSON metadata only; no FD adoption or operational wiring.
Uses AuthenticatedChannel with externally trusted verifier/authorizer/transport.
A server acknowledgment is not proof of containment, termination or durability.
"""
from dataclasses import dataclass,asdict
from .authenticated_channel import AuthenticatedChannel
from .broker_authority import ProcessIdentity,ProcessStatus
from .launch_boundary import BoundaryObservation,hex_digest

@dataclass(frozen=True)
class TransferMetadata:
    identity: ProcessIdentity
    transfer_id: str
    proof_digest: str
    roles: tuple

@dataclass(frozen=True)
class TerminationAcknowledgment:
    identity: ProcessIdentity
    requested: bool


def exact(value,fields):
    if type(value) is not dict or value.keys()!=set(fields):raise ValueError('Unexpected method fields')


def label(value):
    if type(value) is not str or not 1<=len(value)<=128 or not value.isascii() or any(ord(c)<33 or ord(c)>126 for c in value):raise ValueError('Invalid observation label')
    return value

class MetadataCodec:
    def __init__(self,channel,plan,identity):
        if type(channel) is not AuthenticatedChannel or type(identity) is not ProcessIdentity:raise ValueError('Exact channel/identity required')
        identity.validate(plan)
        if channel.policy.invocation_token!=identity.token or channel.policy.plan_digest!=plan.sha256:raise ValueError('Foreign channel policy')
        self.channel=channel;self.plan=plan;self.identity=identity

    def request(self,operation,payload,decode):
        try:
            answer=self.channel.call(operation,{'identity':asdict(self.identity),**payload})
            return decode(answer)
        except Exception:
            self.channel.failed=True
            raise

    def bound(self,answer,fields):
        exact(answer,('identity',)+tuple(fields));expected=asdict(self.identity)
        exact(answer['identity'],expected)
        if any(type(answer['identity'][k]) is not str or answer['identity'][k]!=v for k,v in expected.items()):raise ValueError('Foreign reply invocation')

    def create(self,transfer_commitment):
        if not hex_digest(transfer_commitment):raise ValueError('Transfer commitment required')
        def decode(a):
            self.bound(a,('transfer_commitment','gate_closed'))
            if a['transfer_commitment']!=transfer_commitment or a['gate_closed'] is not True:raise ValueError('Invalid gated creation acknowledgment')
            return self.identity
        return self.request('CREATE',{'plan_digest':self.plan.sha256,'transfer_commitment':transfer_commitment},decode)

    def status(self):
        def decode(a):
            self.bound(a,('exit_code','reaped'));code=a['exit_code']
            if type(a['reaped']) is not bool or (code is not None and (type(code) is not int or not -255<=code<=255)) or (a['reaped'] and code is None):raise ValueError('Invalid process status')
            return ProcessStatus(self.identity,code,a['reaped'])
        return self.request('STATUS',{},decode)

    def observe(self):
        def decode(a):
            self.bound(a,('observation_id','observed_at_ns','properties','gate_closed'))
            label(a['observation_id'])
            if type(a['observed_at_ns']) is not int or not 0<=a['observed_at_ns']<2**63 or a['gate_closed'] is not True:raise ValueError('Invalid observation time/gate')
            expected=self.plan.requirements();exact(a['properties'],expected)
            if any(type(a['properties'][k]) is not type(v) or a['properties'][k]!=v for k,v in expected.items()):raise ValueError('Effective property mismatch')
            return BoundaryObservation(self.identity.token,a['observation_id'],a['observed_at_ns']/1_000_000_000,tuple(a['properties'].items()),True)
        return self.request('OBSERVE',{'plan_digest':self.plan.sha256},decode)

    def release(self,observation_id):
        label(observation_id)
        def decode(a):
            self.bound(a,('observation_id','released'))
            if a['observation_id']!=observation_id or a['released'] is not True:raise ValueError('Invalid release acknowledgment')
            return self.identity
        return self.request('RELEASE',{'observation_id':observation_id},decode)

    def terminate(self):
        def decode(a):
            self.bound(a,('requested',))
            if a['requested'] is not True:raise ValueError('Termination not acknowledged')
            return TerminationAcknowledgment(self.identity,True)
        return self.request('TERMINATE',{},decode)

    def receive_metadata(self):
        def decode(a):
            self.bound(a,('transfer_id','proof_digest','roles'))
            if not hex_digest(a['transfer_id']) or not hex_digest(a['proof_digest']) or type(a['roles']) is not list or a['roles']!=['stdin','stdout','stderr']:raise ValueError('Invalid descriptor metadata')
            return TransferMetadata(self.identity,a['transfer_id'],a['proof_digest'],tuple(a['roles']))
        return self.request('RECEIVE_METADATA',{},decode)

    def transfer_ack(self,transfer_id,commitment,*,reject=False):
        if not hex_digest(transfer_id) or not hex_digest(commitment) or type(reject) is not bool:raise ValueError('Exact transfer binding required')
        def decode(a):
            self.bound(a,('transfer_id','commitment','recorded'))
            if a['transfer_id']!=transfer_id or a['commitment']!=commitment or a['recorded'] is not True:raise ValueError('Transfer receipt mismatch')
            return commitment
        return self.request('REJECT_TRANSFER' if reject else 'ACK_TRANSFER',{'transfer_id':transfer_id,'commitment':commitment},decode)
