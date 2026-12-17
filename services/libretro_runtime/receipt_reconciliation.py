"""Bounded static receipt consistency, not authentication or release authority.

Caller supplies a complete serialized observation snapshot and externally
verified delivery digests. This function cannot prove either assertion. A late
record requires a new assessment; earlier records/results remain unchanged.
"""
import json
import hashlib
from dataclasses import asdict
from .launch_boundary import digest, hex_digest


def reconcile(plan, bundle, receiver_bytes, supervisor_bytes, delivered):
    evidence_hashes=[]
    def result(status, reason):
        return {'status':status,'reason':reason,'evidence_digests':evidence_hashes,
                'operational_qualification':False,'release_authorized':False}
    def parse(raw):
        if type(raw) is not bytes or len(raw)>262144:raise ValueError('Invalid record size')
        def pairs(items):
            d={}
            for k,v in items:
                if k in d:raise ValueError('Duplicate JSON key')
                d[k]=v
            return d
        record=json.loads(raw,object_pairs_hook=pairs)
        if type(record) is not dict:raise ValueError('Record must be object')
        if type(record.get('version')) is not int or record['version'] != 1:
            raise ValueError('Unsupported record version')
        h=hashlib.sha256(raw).hexdigest();evidence_hashes.append(h)
        if h not in delivered:raise ValueError('Unconfirmed publication')
        if record.get('run_id')!=plan.request.run_id or record.get('plan_sha256')!=plan.sha256:
            raise ValueError('Foreign run or plan')
        return record
    try:
        plan.validate();bundle.identity.validate(plan)
        if type(receiver_bytes) is not tuple or type(supervisor_bytes) is not tuple or type(delivered) is not frozenset:
            raise ValueError('Frozen evidence inputs required')
        if len(receiver_bytes)>8 or len(supervisor_bytes)>4096 or sum(len(x) for x in receiver_bytes+supervisor_bytes)>16777216:
            raise ValueError('Evidence limit')
        rr=[parse(x) for x in receiver_bytes];sr=[parse(x) for x in supervisor_bytes]
        if any(x.get('kind')=='adoption_failed' for x in rr):return result('WITHHELD','Receiver failure observed')
        if any(type(x.get('sequence')) is not int for x in rr):
            raise ValueError('Invalid receiver sequence type')
        if len(rr)!=2 or [x.get('sequence') for x in rr]!=[1,2] or [x.get('kind') for x in rr]!=['admission','transfer_adopted']:
            raise ValueError('Incomplete/contradictory receiver history')
        binding=digest({'domain':'d1-receiver-admission-v1',**asdict(bundle)})
        commitment=digest({'domain':'d1-local-transfer-v1','identity':asdict(bundle.identity),'transfer_id':bundle.transfer_id,
                           'roles':dict(zip(('stdin','stdout','stderr'),bundle.descriptors))})
        for x in rr:
            if x.get('expected_identity')!=asdict(bundle.identity) or x.get('binding')!=binding:
                raise ValueError('Receiver identity/binding mismatch')
        assessment=rr[0]['assessment'];transfer=rr[1]['transfer']
        if any(x.get('operational_qualification') is not False for x in rr):
            raise ValueError('Receiver qualification claim outside scope')
        if (transfer.get('primary') is not None or type(transfer.get('cleanup')) is not list or
            transfer.get('authentication_verified') is not False or transfer.get('operational_qualification') is not False or
            transfer.get('local_cleanup_owner')!='caller'):
            raise ValueError('Invalid transfer diagnostic types/claims')
        if assessment['binding']!=binding or assessment['accepted'] is not True or not hex_digest(assessment['assessment_id']):raise ValueError('Admission mismatch')
        if transfer['commitment']!=commitment or transfer['state']!='HANDED_OFF' or transfer['primary'] or transfer['cleanup']:
            raise ValueError('Transfer not cleanly adopted')
        if not sr or any(type(x.get('record')) is not int or x['record']!=i+1 for i,x in enumerate(sr)):
            raise ValueError('Incomplete supervisor sequence')
        if sr[0].get('kind')!='begin' or sr[0].get('payload',{}).get('requirements')!=plan.requirements():
            raise ValueError('Missing or mismatched begin record')
        finals=[x for x in sr if x.get('kind')=='final'];clean=[x for x in sr if x.get('kind')=='transport_finalization']
        if len(finals)!=1 or len(clean)!=1 or sr[-1] is not finals[0] or clean[0]['record']!=finals[0]['record']-1:
            raise ValueError('Missing/contradictory finalization')
        c=clean[0]['payload'];f=finals[0]['payload']
        if (c.get('creation_failure') is not None or type(c.get('cleanup_errors')) is not list or
            c.get('operational_qualification') is not False or f.get('operational_qualification') is not False or
            any(type(f.get(k)) is not list for k in ('primary','cleanup','evidence_errors')) or
            type(f.get('terminal')) is not dict or type(f['terminal'].get('cleanup')) is not list):
            raise ValueError('Invalid finalization diagnostic types/claims')
        if c['broker_token']!=bundle.identity.token or c['supervisor_token']!=bundle.identity.token or c['transfer_commitment']!=commitment:
            raise ValueError('Cleanup belongs to another transfer')
        if c['run_id']!=plan.request.run_id or c['plan_sha256']!=plan.sha256:raise ValueError('Cleanup identity mismatch')
        if c['transport_closed'] is not True or c['process_reaped_observed'] is not True or type(c['discarded_control_bytes']) is not int or c['creation_failure'] or c['cleanup_errors'] or c['discarded_control_bytes']!=0:
            return result('WITHHELD','Transport cleanup not clean')
        if (f['disposition']!='COMPLETE' or f['primary'] or f['cleanup'] or f['evidence_errors'] or
            type(f['exit']) is not int or f['exit']!=0 or f['eof'] is not True or f['stderr_eof'] is not True or
            f['terminal']['primary'] not in ('COMPLETED','STOPPED') or f['terminal']['cleanup']):
            return result('WITHHELD','Supervisor result not complete')
        return result('CONSISTENT','Supplied receipt snapshot reconciled; authenticity/completeness external')
    except (ValueError,TypeError,KeyError,AttributeError,RecursionError) as exc:
        return result('WITHHELD',str(exc)[:256])
