"""Source composition ports; exercised with mocked channels/local FD provider only.
No operational entrypoint, service activation or artifact-admission bypass.
"""
from dataclasses import asdict
from .metadata_codec import MetadataCodec
from .receiver_adoption import ReceivedBundle
from .broker_authority import ProcessIdentity
from .launch_boundary import digest,hex_digest
from .os_transport import PipeTransport
from .journal_admission import JournalAdmission
from .cleanup_diagnostics import CleanupDiagnostic,read_cleanup


def codec_scope(codec,purpose):
    if type(codec) is not MetadataCodec or codec.channel.policy.purpose!=purpose:
        raise ValueError('Exact purpose-bound codec required')

class CodecBroker:
    def __init__(self,control,termination,admission=None):
        codec_scope(control,'CONTROL');codec_scope(termination,'TERMINATION')
        if control.identity!=termination.identity or control.plan.sha256!=termination.plan.sha256 or control.channel.policy.session_id==termination.channel.policy.session_id:
            raise ValueError('Independent termination session for same invocation required')
        self.control=control;self.termination=termination;self.identity=control.identity
        self.state='NEW';self.observation_id=None;self.termination_attempted=False
        self.admission=admission

    def admit(self,kind,binding):
        if (type(self.admission) is not JournalAdmission or
            self.admission.plan != self.control.plan):
            raise RuntimeError('Journal admission required')
        self.admission.admit(kind,self.identity,binding)

    def bound(self,identity,plan=None):
        if type(identity) is not ProcessIdentity or identity!=self.identity:raise ValueError('Foreign invocation')
        if plan is not None and plan.sha256!=self.control.plan.sha256:raise ValueError('Foreign plan')

    def reserve(self,*args):raise RuntimeError('Allocation forbidden; transferred reservation required')

    def create_gated(self,identity,plan,transport):
        self.bound(identity,plan)
        if self.state!='NEW' or self.termination_attempted:raise RuntimeError('Creation unavailable')
        if (type(transport) is not PipeTransport or transport.closed or
            getattr(transport,'reservation_identity',None)!=identity or
            getattr(transport,'reservation_token',None)!=identity.token or
            not hex_digest(getattr(transport,'transfer_commitment',None))):
            raise ValueError('Transferred transport binding required')
        self.state='CREATE_UNCERTAIN'
        self.admit('CREATE',transport.transfer_commitment)
        result=self.control.create(transport.transfer_commitment)
        self.admission.complete('CREATE')
        self.state='GATED';return result

    def observe(self,identity,plan):
        self.bound(identity,plan)
        if self.state!='GATED' or self.termination_attempted:raise RuntimeError('Observation outside gated state')
        result=self.control.observe();self.observation_id=result.observation_id;return result

    def release(self,identity,observation_id):
        self.bound(identity)
        if self.state!='GATED' or self.termination_attempted or self.observation_id is None or observation_id!=self.observation_id:raise RuntimeError('Release lacks matching gated observation')
        self.state='RELEASE_UNCERTAIN'
        self.admit('RELEASE',observation_id)
        result=self.control.release(observation_id)
        self.admission.complete('RELEASE')
        self.state='RELEASED';return result

    def terminate(self,identity):
        self.bound(identity)
        if self.termination_attempted:raise RuntimeError('Termination attempt already consumed')
        self.termination_attempted=True
        return self.termination.terminate() # Request acknowledgment, not reaping.

    def status(self,identity):
        self.bound(identity)
        if self.state=='NEW':raise RuntimeError('No creation attempt')
        return self.control.status()

class CodecReceiver:
    """FD provider owns allocations until receive returns a valid local bundle.
    On any pre-delivery mismatch discard() retains exclusive cleanup authority.
    It must never interpret wire metadata as already owned local FD numbers.
    """
    def __init__(self,codec,fd_provider):
        codec_scope(codec,'RECEIVER');self.codec=codec;self.fd_provider=fd_provider
        self.state='NEW';self.bundle=None;self.commitment=None;self.cleanup=[]

    def receive(self,identity):
        if type(identity) is not ProcessIdentity or identity!=self.codec.identity:raise ValueError('Foreign receiver invocation')
        if self.state!='NEW':raise RuntimeError('Receiver single-use')
        self.state='RECEIVING';local=None
        try:
            metadata=self.codec.receive_metadata()
            local=self.fd_provider.receive(metadata)
            if (type(local) is not ReceivedBundle or local.identity!=identity or
                local.transfer_id!=metadata.transfer_id or local.proof_digest!=metadata.proof_digest or
                type(local.descriptors) is not tuple or len(local.descriptors)!=3 or
                any(type(fd) is not int or fd<3 for fd in local.descriptors) or len(set(local.descriptors))!=3):
                raise ValueError('Local descriptor transfer differs from verified metadata')
            self.bundle=local
            self.commitment=digest({'domain':'d1-local-transfer-v1','identity':asdict(identity),
                                    'transfer_id':metadata.transfer_id,
                                    'roles':dict(zip(metadata.roles,local.descriptors))})
            self.state='DELIVERED';return local
        except Exception:
            self.state='FAILED'
            if local is not None:
                try:self.fd_provider.discard(local)
                except Exception as exc:self.cleanup.append(type(exc).__name__)
            raise

    def acknowledge(self,commitment):
        if self.state!='DELIVERED' or commitment!=self.commitment:raise RuntimeError('Transfer acknowledgment binding/state mismatch')
        self.state='ACK_UNCERTAIN'
        result=self.codec.transfer_ack(self.bundle.transfer_id,commitment)
        self.state='ACKNOWLEDGED';return result

    def cleanup_diagnostic(self):
        errors=tuple(self.cleanup)+tuple('provider: '+x for x in read_cleanup(self.fd_provider))
        bounded=tuple(x[:256] for x in errors[:7])
        if len(errors)>7:bounded+=('Additional cleanup diagnostics omitted',)
        return CleanupDiagnostic(bounded)

    def reject(self,bundle):
        if self.state!='DELIVERED' or bundle is not self.bundle:raise RuntimeError('No owned delivered bundle to reject')
        self.state='REJECTED'
        # ReceiverAdoption invokes reject only before taking descriptor ownership.
        primary=None
        try:self.fd_provider.discard(bundle)
        except Exception as exc:
            self.cleanup.append('discard: '+type(exc).__name__);primary=exc
        try:self.codec.transfer_ack(bundle.transfer_id,self.commitment,reject=True)
        except Exception as exc:
            self.cleanup.append('rejection publication: '+type(exc).__name__)
            if primary is None:primary=exc
        if primary is not None:raise primary
