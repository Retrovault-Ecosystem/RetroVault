"""Mockable receiver admission; no socket receiver or authenticating service.

receive() transfers exclusive local FD ownership only for a valid ReceivedBundle.
For malformed bundles receiver.reject() owns cleanup. If receive raises, receiver
retains all ambiguous allocations. All ports must be independently trusted,
serialized and bounded; hashes establish consistency, not authenticity.
"""
from dataclasses import dataclass, asdict
from .broker_authority import ProcessIdentity
from .descriptor_transfer import DescriptorTransfer
from .launch_boundary import digest, hex_digest
from .cleanup_diagnostics import read_cleanup


@dataclass(frozen=True)
class ReceivedBundle:
    identity: ProcessIdentity
    transfer_id: str
    descriptors: tuple
    proof_digest: str


@dataclass(frozen=True)
class Admission:
    binding: str
    accepted: bool
    assessment_id: str


class ReceiverAdoption:
    def __init__(self, receiver, authority, publisher, io):
        self.receiver=receiver;self.authority=authority;self.publisher=publisher;self.io=io
        self.used=False;self.records=[];self.publication_errors=[];self.cleanup=[]
        self.transfer=None;self.transport=None

    def publish(self, record):
        # Retain exact bytes before delivery; never regenerate or retry identity.
        import json
        raw=json.dumps(record,sort_keys=True,separators=(',', ':'),allow_nan=False).encode()
        self.records.append(raw)
        import hashlib
        expected=hashlib.sha256(raw).hexdigest()
        try:
            ack=self.publisher.append_bytes(raw)
            if type(ack) is not str or ack != expected:
                raise ValueError('Publication acknowledgment mismatch')
        except Exception as exc:
            self.publication_errors.append(type(exc).__name__)
            raise

    def acquire(self, plan, identity):
        if self.used:raise RuntimeError('Single-use receiver admission')
        self.used=True
        plan.validate()
        if type(identity) is not ProcessIdentity:raise ValueError('Exact identity required')
        identity.validate(plan)
        base={'version':1,'run_id':plan.request.run_id,'plan_sha256':plan.sha256,
              'expected_identity':asdict(identity),'operational_qualification':False}
        binding=None;assessment=None
        try:
            bundle=self.receiver.receive(identity)
            try:
                if type(bundle) is not ReceivedBundle:raise ValueError('Malformed received bundle')
                self.transfer=DescriptorTransfer(bundle.descriptors,io=self.io)
            except Exception:
                # No numeric guesses or arbitrary closes for malformed bundles.
                try:self.receiver.reject(bundle)
                except Exception as exc:self.cleanup.append('receiver rejection: '+type(exc).__name__)
                raise
            if type(bundle.identity) is not ProcessIdentity or bundle.identity != identity:
                raise ValueError('Foreign received identity')
            if not hex_digest(bundle.transfer_id) or not hex_digest(bundle.proof_digest):
                raise ValueError('Invalid transfer/proof identity')
            binding=digest({'domain':'d1-receiver-admission-v1',**asdict(bundle)})
            assessment=self.authority.assess(binding)
            if (type(assessment) is not Admission or assessment.binding != binding or
                assessment.accepted is not True or not hex_digest(assessment.assessment_id)):
                raise ValueError('Missing or mismatched authority admission')
            self.publish({**base,'sequence':1,'kind':'admission','binding':binding,
                          'assessment':asdict(assessment)})
            self.transport=self.transfer.adopt(identity,plan,bundle.transfer_id,self.receiver.acknowledge)
            self.publish({**base,'sequence':2,'kind':'transfer_adopted','binding':binding,
                          'transfer':self.transfer.receipt()})
            if self.transport.closed:
                raise RuntimeError('Transport closed during publication')
            return self.transport
        except Exception as exc:
            if self.transport is not None:
                self.cleanup.extend(str(x) for x in self.transport.close())
            elif self.transfer is not None:
                self.transfer.abort()
                self.cleanup.extend(str(x) for x in self.transfer.cleanup)
            receiver_cleanup=read_cleanup(self.receiver)
            incident={**base,'sequence':len(self.records)+1,'kind':'adoption_failed',
                      'binding':binding,'primary':type(exc).__name__+': '+str(exc)[:256],
                      'cleanup':self.cleanup[:8], 'publication_errors':self.publication_errors[:8],
                      'receiver_cleanup':list(receiver_cleanup),
                      'transfer':self.transfer.receipt() if self.transfer else None}
            try:self.publish(incident)
            except Exception:pass # Exact undelivered bytes remain in records.
            raise
