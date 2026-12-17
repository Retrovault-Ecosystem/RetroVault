"""Journal admission client. External atomic authority is NOT implemented here.

claim_once must atomically insert the exact intent only when BOTH intent/result
slots are absent, retain the binding, and acknowledge freshness only to that
invocation. Existing identical records MUST NOT return a fresh acknowledgment.
finish_once must bind completion to the same claim. Authentication, durability,
serialization and restart-safe freshness require independent qualification.
"""
from .operation_journal import Operation, wire
from .launch_boundary import hex_digest


class JournalAdmission:
    def __init__(self, plan, create, release, authority):
        if (type(create) is not Operation or type(release) is not Operation or
            create.kind != 'CREATE' or release.kind != 'RELEASE' or
            create.reservation != release.reservation):
            raise ValueError('Exact paired operations required')
        create.intent(plan); release.intent(plan)
        self.plan=plan; self.operations={'CREATE':create,'RELEASE':release}
        self.authority=authority; self.attempted=set(); self.claims={}; self.completed=set()

    def admit(self, kind, identity, binding):
        if kind not in self.operations or kind in self.attempted:
            raise RuntimeError('Admission unavailable')
        op=self.operations[kind]
        if identity != op.reservation.identity:
            raise ValueError('Foreign operation identity')
        if type(binding) is not str or not binding or len(binding)>128:
            raise ValueError('Invalid operation binding')
        if kind=='CREATE' and not hex_digest(binding):raise ValueError('Transfer digest required')
        if kind=='RELEASE' and 'CREATE' not in self.completed:
            raise RuntimeError('Acknowledged create completion required')
        self.attempted.add(kind) # lost acknowledgment consumes this attempt
        raw=op.intent(self.plan)
        expected=wire({'version':1,'domain':'d1-fresh-journal-admission',
                       'intent':raw.hex(),'binding':binding,'fresh':True})
        ack=self.authority.claim_once(op.key,raw,expected,
                                     self.claims.get('CREATE') if kind=='RELEASE' else None)
        if type(ack) is not bytes or ack!=expected:
            raise RuntimeError('Fresh journal admission not established')
        self.claims[kind]=expected

    def complete(self,kind):
        if kind not in self.claims or kind in self.completed:
            raise RuntimeError('No pending claim')
        op=self.operations[kind]
        from .operation_journal import OperationJournal
        raw=OperationJournal(None).result_bytes(self.plan,op,'COMPLETED')
        ack=self.authority.finish_once(op.key,self.claims[kind],raw)
        if type(ack) is not bytes or ack!=raw:
            raise RuntimeError('Completion publication uncertain')
        self.completed.add(kind)
