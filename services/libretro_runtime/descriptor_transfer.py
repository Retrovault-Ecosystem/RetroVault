"""Local ownership transaction for broker-transferred descriptors; no receiver.

Only a future authenticated receiver may supply fresh exclusively owned local
FDs. Numeric checks cannot establish ownership or transfer authenticity. Malformed
FD tuples are NOT acquired: the receiver retains cleanup responsibility. No OS
transfer, credential checks or broker provisioning is implemented here.
"""
from dataclasses import asdict
from .broker_authority import ProcessIdentity
from .launch_boundary import digest, hex_digest
from .os_transport import PipeTransport


class DescriptorTransfer:
    def __init__(self, fds, *, io):
        if type(fds) is not tuple or len(fds) != 3 or any(type(x) is not int or x < 3 for x in fds) or len(set(fds)) != 3:
            raise ValueError('Receiver retains malformed descriptor bundle')
        self.fds = fds
        self.io = io
        self.state = 'RECEIVED'
        self.transport = None
        self.primary = None
        self.cleanup = []
        self.commitment = None

    def adopt(self, identity, plan, transfer_id, acknowledge):
        """Exactly one attempt. No command may be sent before matching ack.

        A lost ack is terminal uncertainty: close local descriptors, do not retry
        or recreate a transfer ID. Broker must expire/revoke its own reservation.
        The callback receives a digest, not raw descriptors or mutable objects.
        """
        if self.state != 'RECEIVED':
            raise RuntimeError('Transfer is single-use')
        self.state = 'ADOPTING'
        try:
            if type(identity) is not ProcessIdentity:
                raise ValueError('Exact process identity required')
            identity.validate(plan)
            if not hex_digest(transfer_id):
                raise ValueError('Invalid transfer identity')
            self.commitment = digest({'domain':'d1-local-transfer-v1','identity':asdict(identity),
                                      'transfer_id':transfer_id,'roles':{'stdin':self.fds[0],
                                      'stdout':self.fds[1],'stderr':self.fds[2]}})
            self.transport = PipeTransport(*self.fds, io=self.io)
            ack = acknowledge(self.commitment)
            if type(ack) is not str or ack != self.commitment:
                raise ValueError('Transfer acknowledgment mismatch')
            if self.state != 'ADOPTING' or self.transport.closed:
                raise RuntimeError('Transfer cancelled during acknowledgment')
            self.transport.reservation_identity = identity
            self.transport.reservation_token = identity.token
            self.transport.transfer_commitment = self.commitment
            self.state = 'HANDED_OFF'
            return self.transport
        except Exception as exc:
            self.primary = type(exc).__name__ + ': ' + str(exc)[:256]
            self._close()
            raise

    def _close(self):
        if self.state in ('CLOSED','HANDED_OFF'):
            return
        self.state = 'CLOSED'  # Mark before close; never retry ambiguous close.
        if self.transport is not None:
            self.cleanup.extend(self.transport.close())
        else:
            for fd in self.fds:
                try:self.io.close(fd)
                except OSError as exc:self.cleanup.append((fd,type(exc).__name__))

    def abort(self):
        """Close pre-handoff ownership only; after handoff caller owns cleanup."""
        self._close()

    def receipt(self):
        return {'state':self.state,'commitment':self.commitment,'primary':self.primary,
                'cleanup':[list(x) for x in self.cleanup],
                'local_cleanup_owner':'caller' if self.state=='HANDED_OFF' else 'transfer',
                'authentication_verified':False,'operational_qualification':False}
