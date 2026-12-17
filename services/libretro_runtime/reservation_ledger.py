"""Reservation proposal and exact-byte recovery over an external ledger port.

No persistent store, broker service or workload is implemented. The ledger must
provide authenticated linearizable insert-once/read, tombstone retention and
exclusive run-key ownership. This source only verifies returned bytes/digests.
Recovery never allocates or invokes workload creation.
"""
from dataclasses import dataclass, asdict
import hashlib
import json
from .broker_authority import ProcessIdentity
from .launch_boundary import digest, hex_digest


@dataclass(frozen=True)
class ReservationProposal:
    identity: ProcessIdentity
    request_id: str

    def bytes(self, plan):
        if type(self.identity) is not ProcessIdentity or not hex_digest(self.request_id):
            raise ValueError('Invalid reservation proposal')
        self.identity.validate(plan)
        return json.dumps({'version':1,'domain':'d1-reservation-v1','state':'RESERVED',
                           'identity':asdict(self.identity),'request_id':self.request_id},
                          sort_keys=True,separators=(',', ':'),allow_nan=False).encode()

    @property
    def key(self):
        # One run slot across plan revisions and broker instances: conflict,
        # never a second allocation under a new request/plan/instance.
        return digest({'domain':'d1-reservation-run-key-v1','run_id':self.identity.run_id})


def propose(plan, broker_instance, request_id):
    if not hex_digest(request_id):raise ValueError('Stable external request ID required')
    invocation=digest({'domain':'d1-invocation-v1','run':plan.request.run_id,
                       'plan':plan.sha256,'broker':broker_instance,'request':request_id})
    proposal=ReservationProposal(ProcessIdentity(plan.request.run_id,plan.sha256,broker_instance,invocation),request_id)
    proposal.bytes(plan)
    return proposal


class ReservationAllocator:
    def __init__(self, ledger):
        self.ledger=ledger;self.attempted=False;self.receipts=[]

    def _receipt(self, proposal, raw, status, reason):
        record={'key':proposal.key,'proposal_sha256':hashlib.sha256(raw).hexdigest(),
                'status':status,'reason':reason,'process_creation_authorized':False,
                'durability_verified':False}
        self.receipts.append(record)
        return dict(record)

    def allocate(self, plan, proposal):
        if self.attempted:raise RuntimeError('Allocation attempt cannot be replayed')
        self.attempted=True
        if type(proposal) is not ReservationProposal:raise ValueError('Exact proposal required')
        raw=proposal.bytes(plan)
        try:
            # Port inserts only if empty; for an existing slot returns its exact
            # stored bytes' digest. Conflicting or revoked slots cannot overwrite.
            ack=self.ledger.insert_once(proposal.key,raw)
            if type(ack) is not str or ack!=hashlib.sha256(raw).hexdigest():
                return self._receipt(proposal,raw,'WITHHELD','Conflicting or unconfirmed ledger acknowledgment')
            return self._receipt(proposal,raw,'RESERVED','Exact proposal acknowledged')
        except Exception as exc:
            return self._receipt(proposal,raw,'WITHHELD','Allocation uncertain: '+type(exc).__name__)

    def recover(self, plan, proposal):
        """Read only, using the retained original proposal, even after restart."""
        self.attempted=True
        if type(proposal) is not ReservationProposal:raise ValueError('Exact proposal required')
        raw=proposal.bytes(plan)
        try:
            observed=self.ledger.read(proposal.key)
            if type(observed) is not bytes or len(observed)>4096 or observed!=raw:
                return self._receipt(proposal,raw,'WITHHELD','Original bytes absent, changed or revoked')
            return self._receipt(proposal,raw,'RESERVED','Original exact bytes recovered; creation state unknown')
        except Exception as exc:
            return self._receipt(proposal,raw,'WITHHELD','Recovery unavailable: '+type(exc).__name__)
