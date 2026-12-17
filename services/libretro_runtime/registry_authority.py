"""In-memory reference authority for mock verification ONLY.
No durable registry, authentication, concurrency or operational adapter. Callbacks
are trusted external ports; bound permits are assertions, not authentication.
"""
from dataclasses import dataclass
from .snapshot_registry import validate_record,sha,RejectionReceipt
from .operation_journal import wire
from .launch_boundary import hex_digest

@dataclass(frozen=True)
class RegistryPermit:
    run_key: str
    expected_head: object
    proposal_sha256: str
    mode: str
    assessment_id: str
    allowed: bool

class RegistryAuthorityModel:
    MAX_HISTORY=128
    MAX_REJECTIONS=256
    def __init__(self,authorizer,publisher):
        self.authorizer=authorizer;self.publisher=publisher
        self.heads={};self.history=[];self.snapshot_ids=set();self.initialized=set()
        self.blocked=set();self.rejections=[];self.publication_failures=[];self.exhausted=False
        self.busy=False

    def read(self,key):
        if self.exhausted or key in self.blocked:raise RuntimeError('Run unavailable pending rejection resolution')
        return self.heads.get(key)

    def report_rejection(self,key,expected,proposal_digest,reason):
        if not hex_digest(key):raise ValueError('Exact rejected run required')
        self.blocked.add(key) # Applies even when publication fails.
        if len(self.rejections)>=self.MAX_REJECTIONS:
            self.exhausted=True;raise RuntimeError('Rejection capacity exhausted')
        record={'version':1,'kind':'registry_rejection','sequence':len(self.rejections)+1,
                'run_key':key,'expected_head':expected if hex_digest(expected) else None,
                'proposal_sha256':proposal_digest if hex_digest(proposal_digest) else None,
                'reason':str(reason)[:256],'current_eligibility':'WITHHELD'}
        raw=wire(record);self.rejections.append(raw)
        try:
            ack=self.publisher.append_bytes(raw)
            if type(ack) is not str or ack!=sha(raw):raise ValueError('Rejection receipt mismatch')
            return RejectionReceipt(raw,sha(raw))
        except Exception as exc:
            self.publication_failures.append((record['sequence'],type(exc).__name__))
            raise

    def compare_append(self,key,expected,raw):
        if self.busy:raise RuntimeError('Serialized authority required')
        self.busy=True
        try:
            if not hex_digest(key) or (expected is not None and not hex_digest(expected)):raise ValueError('Invalid registry identity')
            record=validate_record(raw)
            if self.exhausted or key in self.blocked:raise ValueError('Run blocked')
            if len(self.history)>=self.MAX_HISTORY:raise ValueError('History capacity exhausted')
            if record['run_key']!=key or record['previous']!=expected:raise ValueError('Proposal predecessor mismatch')
            old=self.heads.get(key)
            if (sha(old) if old is not None else None)!=expected:raise ValueError('CAS predecessor mismatch')
            mode='INITIALIZE' if expected is None else 'ADVANCE'
            if mode=='INITIALIZE' and key in self.initialized:raise ValueError('Run cannot be reinitialized')
            if record['snapshot'] in self.snapshot_ids:raise ValueError('Historical snapshot ID reuse')
            if old is not None:
                prior=validate_record(old)
                if any(prior[k]!=record[k] for k in ('invocation','plan','chain','clock')) or record['cutoff']<prior['cutoff'] or record['events'][:len(prior['events'])]!=prior['events']:
                    raise ValueError('Lineage rollback')
            permit=self.authorizer.authorize(key,expected,sha(raw),mode)
            if (type(permit) is not RegistryPermit or permit.run_key!=key or
                permit.expected_head!=expected or permit.proposal_sha256!=sha(raw) or
                permit.mode!=mode or permit.allowed is not True or not hex_digest(permit.assessment_id)):
                raise ValueError('Missing/mismatched authority permit')
            # Trusted callbacks must not mutate model state. Check external-call
            # boundary before committing, including reentrant rejection latches.
            if key in self.blocked or self.exhausted:raise ValueError('Authority invalidated during authorization')
            self.history.append(raw);self.heads[key]=raw
            self.snapshot_ids.add(record['snapshot']);self.initialized.add(key)
            return sha(raw)
        except Exception as exc:
            if hex_digest(key):
                try:self.report_rejection(key,expected,sha(raw) if type(raw) is bytes else None,str(exc))
                except Exception:pass # Original rejection and publication failure retained.
            raise
        finally:self.busy=False
