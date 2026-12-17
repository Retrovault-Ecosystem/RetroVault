"""Mockable immutable snapshot head and read-only uncertainty recovery.
The external registry must provide authenticated linearizable CAS, append-only
history, tombstones and uniqueness of snapshot IDs. No store is implemented here.
"""
import json,math,hashlib
from dataclasses import asdict,dataclass
from .launch_boundary import digest,hex_digest
from .operation_journal import wire
from .current_eligibility import assess_current,chain_digest


def sha(raw):return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class RejectionReceipt:
    record_bytes: bytes
    acknowledgment_sha256: str


def verify_rejection(receipt,key,expected,proposal,reason):
    if type(receipt) is not RejectionReceipt or type(receipt.record_bytes) is not bytes or len(receipt.record_bytes)>4096:
        raise ValueError('Bound rejection receipt required')
    raw=receipt.record_bytes
    if not hex_digest(receipt.acknowledgment_sha256) or receipt.acknowledgment_sha256!=sha(raw):
        raise ValueError('Rejection acknowledgment mismatch')
    record=json.loads(raw)
    if type(record) is not dict or wire(record)!=raw:raise ValueError('Noncanonical rejection')
    if type(record.get('sequence')) is not int or record['sequence']<1:raise ValueError('Invalid rejection sequence')
    expected_record={'version':1,'kind':'registry_rejection','sequence':record['sequence'],
                     'run_key':key,'expected_head':expected if hex_digest(expected) else None,
                     'proposal_sha256':proposal if hex_digest(proposal) else None,
                     'reason':str(reason)[:256],'current_eligibility':'WITHHELD'}
    if type(record.get('version')) is not int or record!=expected_record:raise ValueError('Foreign rejection receipt')
    return sha(raw)


def validate_record(raw):
    if type(raw) is not bytes or len(raw)>65536:raise ValueError('Invalid registry bytes')
    record=json.loads(raw)
    fields={'version','run_key','invocation','plan','chain','clock','snapshot','cutoff','events','inventory','assessment','previous'}
    if type(record) is not dict or record.keys()!=fields or wire(record)!=raw:raise ValueError('Noncanonical registry record')
    if type(record['version']) is not int or record['version']!=1:raise ValueError('Invalid registry version')
    for key in ('run_key','invocation','plan','chain','clock','snapshot','inventory'):
        if not hex_digest(record[key]):raise ValueError('Missing registry binding')
    if record['previous'] is not None and not hex_digest(record['previous']):raise ValueError('Invalid predecessor')
    if type(record['cutoff']) not in (int,float) or not math.isfinite(record['cutoff']) or record['cutoff']<0:raise ValueError('Invalid registry cutoff')
    if type(record['events']) is not list or len(record['events'])>128 or any(not hex_digest(x) for x in record['events']):raise ValueError('Invalid event prefix')
    if record['assessment'] not in ('ELIGIBLE_WITHIN_SNAPSHOT','WITHHELD') or type(record['assessment']) is not str:raise ValueError('Invalid recorded assessment')
    return record


class SnapshotRegistry:
    def __init__(self,registry):
        self.registry=registry;self.used=False;self.proposed=None;self.receipts=[]

    def result(self,status,reason):
        value={'status':status,'reason':reason,'current_eligibility':'WITHHELD',
               'execution_authorized':False,'replay_authorized':False,'release_authorized':False,
               'durability_verified':False,'proposal_sha256':sha(self.proposed) if self.proposed else None}
        self.receipts.append(value);return dict(value)

    def advance(self,plan,chain,events,snapshot,publisher,destination,clock,now,expected_head,*,initialize=False):
        if self.used:raise RuntimeError('Single attempt; recover uncertainty without retry')
        self.used=True
        key=None
        try:
            key=digest({'domain':'d1-snapshot-run-key-v1','run_id':plan.request.run_id})
            assessment=assess_current(plan,chain,events,snapshot,publisher,destination,clock,now)
            # Only commit an inventory-bound assessment. Invalid evidence cannot
            # advance a head; callers must retain/publish the rejection separately.
            if assessment.get('inventory_sha256')!=snapshot.inventory_sha256:raise ValueError('Snapshot validation incomplete')
            key=digest({'domain':'d1-snapshot-run-key-v1','run_id':plan.request.run_id})
            observed=self.registry.read(key)
            if expected_head is None:
                if initialize is not True or observed is not None:raise ValueError('Explicit new-run initialization required')
            elif not hex_digest(expected_head) or type(observed) is not bytes or sha(observed)!=expected_head:
                raise ValueError('Missing, stale or foreign registry head')
            if type(initialize) is not bool:raise ValueError('Invalid initialization flag')
            prior=validate_record(observed) if observed is not None else None
            record={'version':1,'run_key':key,'invocation':chain.release.operation.reservation.identity.token,
                    'plan':plan.sha256,'chain':chain_digest(chain),'clock':clock,'snapshot':snapshot.snapshot_id,
                    'cutoff':snapshot.cutoff,'events':[digest(asdict(x)) for x in events],
                    'inventory':snapshot.inventory_sha256,'assessment':assessment['status'],'previous':expected_head}
            if prior:
                if any(prior[k]!=record[k] for k in ('run_key','invocation','plan','chain','clock')):raise ValueError('Registry lineage mismatch')
                if record['cutoff']<prior['cutoff'] or record['events'][:len(prior['events'])]!=prior['events']:raise ValueError('Snapshot rollback or event history rewrite')
                if record['snapshot']==prior['snapshot']:raise ValueError('Snapshot identity reuse')
            self.proposed=wire(record);validate_record(self.proposed)
            ack=self.registry.compare_append(key,expected_head,self.proposed)
            if type(ack) is not str or ack!=sha(self.proposed):
                raise RuntimeError('CAS acknowledgment uncertain or conflicting')
            return self.result('RECORDED','Snapshot head acknowledged; no current-use authority')
        except Exception as exc:
            reason='Advance unavailable: '+str(exc)[:256]
            publication='UNAVAILABLE'
            receipt_digest=None
            port=getattr(self.registry,'report_rejection',None)
            if port is not None and hex_digest(key):
                try:
                    acknowledgment=port(key,expected_head,sha(self.proposed) if self.proposed else None,reason)
                    receipt_digest=verify_rejection(acknowledgment,key,expected_head,sha(self.proposed) if self.proposed else None,reason)
                    publication='REPORTED'
                except Exception:publication='UNCONFIRMED'
            result=self.result('UNKNOWN' if self.proposed is not None else 'WITHHELD',reason)
            result['rejection_publication']=publication
            result['rejection_receipt_sha256']=receipt_digest
            self.receipts[-1]=dict(result)
            return result

    def recover(self,key,original_bytes):
        if self.used:raise RuntimeError('Recovery requires a fresh read-only client')
        self.used=True
        try:
            original=validate_record(original_bytes)
            if original['run_key']!=key:raise ValueError('Foreign recovery key')
            self.proposed=original_bytes
            observed=self.registry.read(key)
            if type(observed) is not bytes or observed!=original_bytes:raise ValueError('Original proposal not current; absent, changed or superseded')
            return self.result('RECOVERED','Exact head recovered only; fresh eligibility assessment required')
        except Exception as exc:return self.result('WITHHELD','Recovery unavailable: '+str(exc)[:256])
