"""D1 broker/transport integration. No broker implementation or production wiring.

All broker calls require an authenticated, bounded, independent external service.
The service reserves an immutable invocation before creation; create/release are
at-most-once here. Ambiguous replies never cause a retry. Kill is a separate
run-bound channel, including before creation finishes. No PID-based fallback.
"""
from dataclasses import dataclass, asdict
from .launch_boundary import BoundaryObservation, digest, hex_digest
from .os_transport import PipeTransport


@dataclass(frozen=True)
class ProcessIdentity:
    run_id: str
    plan_sha256: str
    broker_instance: str
    invocation: str

    def validate(self, plan):
        if self.run_id != plan.request.run_id or self.plan_sha256 != plan.sha256:
            raise ValueError('Foreign run/plan')
        for value in (self.broker_instance, self.invocation):
            if type(value) is not str or not 1 <= len(value) <= 128 or not value.isascii() or not all(c.isalnum() or c in '-_' for c in value):
                raise ValueError('Invalid broker invocation identity')

    @property
    def token(self):
        return digest({'domain':'d1-broker-owned-process-v1', **asdict(self)})


@dataclass(frozen=True)
class ProcessStatus:
    identity: ProcessIdentity
    exit_code: object
    reaped: bool


class BrokerAuthority:
    def __init__(self, broker, transport):
        # Transport construction/descriptor transfer is external and must bind to
        # the same reservation. Passing Python objects authenticates nothing.
        if type(transport) is not PipeTransport:
            raise ValueError('Exact bounded transport required')
        self.broker = broker
        self.transport = transport
        self.identity = None
        self.attempted = False
        self.released = False
        self.release_attempted = False
        self.observation_id = None
        self.last_exit = None
        self.last_reaped = False
        self.killed = False
        self.creation_failure = None
        self.cleanup_failures = []

    def owned(self, token):
        if self.identity is None or type(token) is not str or token != self.identity.token:
            raise ValueError('Unowned process token')
        return self.identity

    def create_gated(self, plan):
        if self.attempted:
            raise RuntimeError('Single-use authority')
        self.attempted = True
        plan.validate()
        # Serialized ownership claim: a transport cannot create two invocations.
        if getattr(self.transport, 'creation_claimed', False):
            raise RuntimeError('Transport creation already claimed')
        self.transport.creation_claimed = True
        self.transport.creation_owner = self
        try:
            transferred = any(hasattr(self.transport, name) for name in
                              ('reservation_identity','reservation_token','transfer_commitment'))
            if self.transport.closed:
                raise ValueError('Transport already closed')
            if transferred:
                identity = getattr(self.transport, 'reservation_identity', None)
                if (type(identity) is not ProcessIdentity or
                    getattr(self.transport, 'reservation_token', None) != identity.token or
                    not hex_digest(getattr(self.transport, 'transfer_commitment', None))):
                    raise ValueError('Incomplete immutable reservation handoff')
            else:
                # Legacy synthetic pre-transfer path only; not operational admission.
                identity = self.broker.reserve(plan.sha256, plan.request.run_id)
            if type(identity) is not ProcessIdentity:
                raise ValueError('Invalid reservation')
            identity.validate(plan)
            self.identity = identity
            # Broker must verify actual transferred pipe identities, not FD numbers
            # from another process. Transport binding is a broker obligation.
            binding = getattr(self.transport, 'reservation_token', None)
            if binding is not None and binding != identity.token:
                raise ValueError('Transport belongs to another reservation')
            acknowledgment = self.broker.create_gated(identity, plan, self.transport)
            if acknowledgment != identity:
                raise ValueError('Creation identity mismatch')
        except Exception as exc:
            self.creation_failure = type(exc).__name__ + ": " + str(exc)[:256]
            try:
                if self.identity is not None:
                    self.kill(self.identity.token)
            except Exception as cleanup:
                self.cleanup_failures.append("termination: " + type(cleanup).__name__)
            self.cleanup_failures.extend(self.transport.close())
            raise
        return identity.token

    def observe(self, token, plan):
        identity = self.owned(token)
        identity.validate(plan)
        observation = self.broker.observe(identity, plan)
        if type(observation) is not BoundaryObservation or observation.process_token != token:
            raise ValueError('Foreign observation')
        # Supervisor checks all effective properties and freshness before release.
        self.observation_id = observation.observation_id
        return observation

    def release(self, token, plan_digest, observation_id):
        identity = self.owned(token)
        if self.killed or self.release_attempted or not hex_digest(plan_digest) or plan_digest != identity.plan_sha256 or not self.observation_id or observation_id != self.observation_id:
            raise ValueError('Invalid release binding/state')
        self.release_attempted = True
        acknowledgment = self.broker.release(identity, observation_id)
        if acknowledgment != identity:
            raise ValueError('Ambiguous release')
        self.released = True

    def send(self, token, raw):
        self.owned(token)
        if not self.released or self.killed:
            raise RuntimeError('Workload not released')
        self.transport.enqueue(raw)

    def kill(self, token):
        identity = self.owned(token)
        self.killed = True
        # Pending CONFIGURE/START must never flush after termination intent.
        self.transport.pending = b''
        self.broker.terminate(identity)

    def status(self, token):
        identity = self.owned(token)
        status = self.broker.status(identity)
        if type(status) is not ProcessStatus or status.identity != identity or type(status.reaped) is not bool:
            raise ValueError('Foreign/malformed process status')
        code = status.exit_code
        if code is not None and (type(code) is not int or not -255 <= code <= 255):
            raise ValueError('Invalid exit code')
        if status.reaped and code is None:
            raise ValueError('Reaped without exit')
        if self.last_exit is not None and code != self.last_exit or self.last_reaped and not status.reaped:
            raise ValueError('Process status regression')
        self.last_exit, self.last_reaped = code, status.reaped
        return status

    def poll_exit(self, token):
        return self.status(token).exit_code

    def reaped(self, token):
        return self.status(token).reaped

    def finalize_transport(self, plan, token):
        """Local cleanup observations, not proof of broker termination/durability.

        Valid even when reserve/create failed before the supervisor obtained a
        token. Close remains exactly-once in PipeTransport; no ambiguous retry.
        """
        plan.validate()
        if getattr(self.transport, 'creation_owner', self) is not self:
            raise ValueError('Transport cleanup belongs to another authority')
        if self.identity is not None:
            self.identity.validate(plan)
        if token is not None:
            self.owned(token)
        discarded = len(self.transport.pending)
        self.transport.pending = b''
        close_errors = self.transport.close()
        errors = [str(x)[:512] for x in self.cleanup_failures]
        errors.extend(str(x)[:512] for x in close_errors if x not in self.cleanup_failures)
        return {
            'run_id': plan.request.run_id, 'plan_sha256': plan.sha256,
            'supervisor_token': token,
            'broker_token': self.identity.token if self.identity else None,
            'creation_failure': self.creation_failure,
            'transfer_commitment': getattr(self.transport, 'transfer_commitment', None),
            'cleanup_errors': errors[:8],
            'transport_closed': self.transport.closed,
            'discarded_control_bytes': discarded,
            'process_reaped_observed': self.last_reaped,
            'operational_qualification': False,
        }

    def pump(self, supervisor):
        """One serialized cycle; caller retains normal supervisor poll scheduling."""
        if supervisor.authority is not self or supervisor.token != (self.identity.token if self.identity else None) or self.identity is None:
            raise ValueError('Foreign supervisor')
        if supervisor.done:
            return
        # Expired startup/grace budgets must cancel queued commands before I/O.
        supervisor.poll()
        if supervisor.done:
            return
        error = None
        try:
            events = self.transport.pump()
        except RuntimeError as exc:
            events = getattr(exc, 'events', ())
            error = exc
        for stream, data in events:
            if stream == 'stdout':
                supervisor.receive(data) if data else supervisor.output_eof()
            else:
                supervisor.stderr(data) if data else supervisor.stderr_eof()
        if error is not None:
            supervisor.fail('broker transport: ' + str(error))
        supervisor.poll()
