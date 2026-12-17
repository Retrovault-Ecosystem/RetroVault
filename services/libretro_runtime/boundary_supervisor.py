"""Parent-side D1 supervisor logic, executable with mocked authority/ports only.

No OS launcher, namespace creation, credential setup or real-core entry is
implemented here. A future trusted launcher must create a still-gated process and
own its independent lifetime. The production adapter has no path to this module.
"""
from dataclasses import asdict
import hashlib
import math
import json
from .models import OVERRIDES
from .launch_boundary import LaunchPlan, BoundaryObservation, digest
from .protocol import Transcript, Decoder, encode

class BoundarySupervisor:
    """Ports (all bounded; external authority must authenticate their results):
      authority.create_gated(plan) -> opaque token, no untrusted execution yet
      authority.observe(token, plan) -> BoundaryObservation
      authority.release(token, plan_digest, observation_id) -> None
      authority.send(token, exact_bytes) -> None (bounded atomic frame enqueue)
      authority.kill(token), authority.reaped(token) -> bool
      authority.poll_exit(token) -> None or int (owned process only)
      evidence.append(record) -> exact-record SHA256 acknowledgment

    Evidence timestamps originate from the injected parent monotonic clock. A
    failed append is latched, not retried with another identity. External storage
    durability and independent manager/watchdog enforcement remain unimplemented.
    This base class serves synthetic lifecycle fixtures. A composed startup
    with private artifacts uses WorkerPathSupervisor for the additional gate.
    """
    def __init__(self, plan, authority, evidence, clock):
        if type(plan) is not LaunchPlan:raise ValueError('Exact plan required')
        plan.validate()
        self.plan=plan;self.authority=authority;self.evidence=evidence;self.clock=clock
        self.token=None;self.state='NEW';self.transcript=Transcript(plan.request.run_id)
        self.decoder=Decoder();self.tx=0;self.records=0;self.evidence_bytes=0;self.last_time=None
        self.primary=[];self.cleanup=[];self.evidence_errors=[]
        self.started_at=None;self.play_started=None;self.stop_at=None;self.kill_at=None
        self.terminal=None;self.exit_code=None;self.eof=False;self.stderr_closed=False;self.stderr_bytes=0
        self.stream_bytes=0;self.done=False;self.final_record=None

    def now(self):
        value=self.clock()
        if type(value) not in (int,float) or not math.isfinite(value) or value<0 or (self.last_time is not None and value<self.last_time):
            raise ValueError('Invalid or reversed parent monotonic clock')
        self.last_time=value
        return value

    def record(self,kind,payload):
        self.records+=1
        entry={'version':1,'run_id':self.plan.request.run_id,'plan_sha256':self.plan.sha256,
               'record':self.records,'time':self.now(),'kind':kind,'payload':payload}
        expected=digest(entry)
        try:
            size=len(json.dumps(entry,sort_keys=True,separators=(',', ':'),allow_nan=False).encode())
            if self.records>4096 or size>262144 or self.evidence_bytes+size>16777216:
                raise ValueError('Evidence record/byte budget exceeded')
            self.evidence_bytes+=size
            receipt=self.evidence.append(entry)
            if type(receipt) is not str or receipt!=expected:raise ValueError('Evidence acknowledgment mismatch')
        except Exception as exc:
            self.evidence_errors.append(str(exc)[:512])
            raise RuntimeError('Authoritative evidence append failed') from exc
        return entry

    def _send(self,kind,payload):
        message={'version':1,'run_id':self.plan.request.run_id,'sequence':self.tx+1,'type':kind,'payload':payload}
        raw=encode(message)
        if kind in ('CONFIGURE','START') and self.now()-self.started_at>=15:
            raise RuntimeError('Startup deadline before outbound transition')
        self.transcript.observe('parent',message)
        self.record('parent_message',{'message':message,'wire_sha256':hashlib.sha256(raw).hexdigest()})
        # Publication/transport can consume budget. Never send a stale release
        # command merely because the earlier readiness check passed.
        if kind in ('CONFIGURE','START') and self.now()-self.started_at>=15:
            raise RuntimeError('Startup deadline before outbound send')
        if kind=='STOP' and self.now()-self.stop_at>=3:
            raise RuntimeError('Grace deadline before outbound STOP')
        self.authority.send(self.token,raw)
        if kind in ('CONFIGURE','START') and self.now()-self.started_at>=15:
            raise RuntimeError('Startup deadline crossed during outbound send')
        self.tx+=1

    def begin(self):
        if self.state!='NEW':raise RuntimeError('Supervisor is single-use')
        self.started_at=self.now();self.state='ADMITTING'
        try:
            self.record('begin',{'requirements':self.plan.requirements()})
            self.token=self.authority.create_gated(self.plan)
            if type(self.token) is not str or not 1<=len(self.token)<=128:raise ValueError('Invalid owned process token')
            observation=self.authority.observe(self.token,self.plan)
            if type(observation) is not BoundaryObservation:raise ValueError('Invalid observation record')
            observation.compare(self.plan,self.token,self.now())
            if self.now()-self.started_at>=15:raise RuntimeError('Admission/startup deadline')
            self.record('boundary_verified',{'observation_id':observation.observation_id,'properties':dict(observation.properties)})
            self._verify_before_release(observation)
            self.authority.release(self.token,self.plan.sha256,observation.observation_id)
            if self.now()-self.started_at>=15:raise RuntimeError('Startup deadline before CONFIGURE')
            req=asdict(self.plan.request);req['absent_options']=list(req['absent_options'])
            self._send('CONFIGURE',{'request':req});self.state='STARTING'
        except Exception as exc:
            self.fail('startup: '+str(exc))

    def _verify_before_release(self, observation):
        self._check_admission_deadline(self.now())

    def _check_admission_deadline(self, now):
        if now-self.started_at>=15:raise RuntimeError('Admission/startup deadline')

    def fail(self,reason):
        if self.done:return
        if len(self.primary)<8:self.primary.append(str(reason)[:512])
        if self.token is not None:self.force_kill()
        else:self._finalize()

    def force_kill(self):
        if self.kill_at is not None:return
        self.state='KILLING'
        clock_failed=False
        try:self.kill_at=self.now()
        except Exception as exc:
            # An unusable deadline clock must never prevent the kill request.
            self.kill_at=self.last_time if self.last_time is not None else 0
            self.cleanup.append('Clock unavailable; reaping not established')
            self.evidence_errors.append('clock: '+str(exc)[:480]);clock_failed=True
        try:self.authority.kill(self.token)
        except Exception as exc:self.cleanup.append('kill: '+str(exc)[:480])
        if clock_failed:self._finalize()

    def receive(self,chunk):
        if self.done:return
        try:
            if self.eof:raise ValueError('Output after EOF')
            if self.state not in ('STARTING','RUNNING','STOPPING','KILLING'):raise ValueError('Output before admission')
            self.stream_bytes+=len(chunk)
            if self.stream_bytes>4194304:raise ValueError('Combined output cap')
            if type(chunk) is not bytes or len(chunk)>4096:raise ValueError('Invalid stdout chunk')
            self.record('stdout',{'bytes_hex':chunk.hex()})
            for message in self.decoder.feed(chunk):
                self.transcript.observe('worker',message)
                self.record('worker_message',{'message':message})
                kind=message['type']
                if kind=='FAILURE':
                    self.fail('worker: '+message['payload']['error'])
                elif kind=='READY' and self.state=='STARTING':
                    options=message['payload']['options']
                    if any(options.get(key)!=value for key,value in OVERRIDES):raise ValueError('READY frozen-option mismatch')
                    if self.now()-self.started_at>=15:raise RuntimeError('Startup deadline before START')
                    self._send('START',{});self.play_started=self.now()
                elif kind=='STARTED' and self.state=='STARTING':
                    if self.now()-self.started_at>=15:raise RuntimeError('Startup deadline before STARTED')
                    self.state='RUNNING'
                elif kind=='TERMINAL':
                    if self.terminal is not None:raise ValueError('Duplicate terminal')
                    self.terminal=message['payload']
                    if self.terminal['primary'] in ('FAILED','INCOMPLETE'):
                        self.fail('worker terminal: '+self.terminal['primary'])
                    if self.terminal['cleanup']:
                        self.cleanup.extend(self.terminal['cleanup']);self.force_kill()
        except Exception as exc:self.fail('output: '+str(exc))

    def stderr(self,chunk):
        if self.done:return
        try:
            if self.stderr_closed:raise ValueError('Stderr after EOF')
            if type(chunk) is not bytes or len(chunk)>4096:raise ValueError('Invalid stderr chunk')
            self.stream_bytes+=len(chunk);self.stderr_bytes+=len(chunk)
            if self.stream_bytes>4194304:raise ValueError('Combined output cap')
            self.record('stderr',{'bytes_hex':chunk.hex()})
        except Exception as exc:self.fail('stderr: '+str(exc))

    def output_eof(self):
        if self.done:return
        try:
            self.decoder.eof();self.eof=True
        except Exception as exc:self.fail('eof: '+str(exc))

    def stderr_eof(self):
        if not self.done:self.stderr_closed=True

    def stop(self):
        if self.done or self.state in ('STOPPING','KILLING'):return
        if self.state not in ('STARTING','RUNNING'):
            self.fail('stop before configured workload');return
        try:
            self.stop_at=self.now();self._send('STOP',{});self.state='STOPPING'
        except Exception as exc:self.fail('stop: '+str(exc))

    def poll(self):
        if self.done:return
        try:
            now=self.now()
            code=self.authority.poll_exit(self.token) if self.token is not None else None
            if code is not None:
                if type(code) is not int:raise ValueError('Invalid exit observation')
                self.exit_code=code
                if self.authority.reaped(self.token) is not True:
                    if self.kill_at is None:self.force_kill()
                    elif now-self.kill_at>=2:
                        self.cleanup.append('Owned workload not fully reaped');self._finalize()
                    return
                # Give collector a bounded window to deliver EOF/last pipe bytes.
                if self.stop_at is None:self.stop_at=now
                if (self.eof and self.stderr_closed) or now-self.stop_at>=3:self._finalize()
                return
            if self.started_at is not None and now-self.started_at>=90:self.fail('Whole-run deadline')
            elif self.state=='STARTING' and now-self.started_at>=15:self.fail('Startup deadline')
            elif self.state=='RUNNING' and self.play_started is not None and now-self.play_started>=60:self.stop()
            elif self.state=='STOPPING' and now-self.stop_at>=3:self.force_kill()
            if self.state=='KILLING' and now-self.kill_at>=2:
                self.cleanup.append('Kill/reap deadline exceeded');self._finalize()
        except Exception as exc:
            self.fail('supervision: '+str(exc))
            if not self.done and self.kill_at is not None:
                try:expired=self.now()-self.kill_at>=2
                except Exception:expired=True
                if expired:
                    self.cleanup.append('Unable to establish reaping within deadline')
                    self._finalize()

    def _finalize(self):
        if self.done:return
        self.done=True
        # Cleanup precedes the immutable final receipt, including failed startup.
        hook = getattr(self.authority, 'finalize_transport', None)
        if hook is not None:
            try:
                diagnostic = hook(self.plan, self.token)
                expected = {'run_id','plan_sha256','supervisor_token','broker_token',
                            'creation_failure','cleanup_errors','transport_closed','transfer_commitment',
                            'discarded_control_bytes','process_reaped_observed',
                            'operational_qualification'}
                if type(diagnostic) is not dict or diagnostic.keys() != expected:
                    raise ValueError('Malformed transport diagnostic')
                if (diagnostic['run_id'] != self.plan.request.run_id or
                    diagnostic['plan_sha256'] != self.plan.sha256 or
                    diagnostic['supervisor_token'] != self.token or
                    diagnostic['operational_qualification'] is not False or
                    type(diagnostic['process_reaped_observed']) is not bool or
                    type(diagnostic['transport_closed']) is not bool):
                    raise ValueError('Transport diagnostic binding/type mismatch')
                errors = diagnostic['cleanup_errors']
                if (type(errors) is not list or len(errors)>8 or
                    any(type(x) is not str or len(x)>512 for x in errors) or
                    type(diagnostic['discarded_control_bytes']) is not int or
                    not 0 <= diagnostic['discarded_control_bytes'] <= 65540 or
                    (diagnostic['creation_failure'] is not None and
                     (type(diagnostic['creation_failure']) is not str or len(diagnostic['creation_failure'])>512))):
                    raise ValueError('Unbounded transport diagnostic')
                commitment = diagnostic['transfer_commitment']
                if commitment is not None and (type(commitment) is not str or len(commitment)!=64 or any(c not in '0123456789abcdef' for c in commitment)):
                    raise ValueError('Invalid transfer commitment')
                broker_token = diagnostic['broker_token']
                if broker_token is not None and (type(broker_token) is not str or len(broker_token)!=64 or any(c not in '0123456789abcdef' for c in broker_token)):
                    raise ValueError('Invalid diagnostic broker token')
                if self.token is not None and broker_token != self.token:
                    raise ValueError('Foreign diagnostic broker identity')
                self.cleanup.extend(errors)
                if diagnostic['discarded_control_bytes']:
                    self.cleanup.append('Undelivered control bytes discarded during cleanup')
                if not diagnostic['transport_closed']:
                    self.cleanup.append('Transport closure not established')
                if diagnostic['creation_failure'] and not self.primary:
                    self.primary.append('Broker creation failure: '+diagnostic['creation_failure'])
                self.record('transport_finalization', diagnostic)
            except Exception as exc:
                self.cleanup.append('transport finalization: '+str(exc)[:480])
                self.evidence_errors.append('Transport cleanup receipt unavailable')
        terminal_ok=self.terminal is not None and self.terminal['primary'] in ('COMPLETED','STOPPED') and not self.terminal['cleanup']
        if self.exit_code not in (None,0):self.primary.append('Nonzero worker exit: '+str(self.exit_code))
        complete=self.eof and self.stderr_closed and self.exit_code is not None and self.terminal is not None
        disposition='FAILED' if self.primary or self.cleanup else ('COMPLETE' if complete and terminal_ok else 'INCOMPLETE')
        if self.evidence_errors:disposition='INCOMPLETE'
        payload={'disposition':disposition,'primary':self.primary[:8],'cleanup':self.cleanup[:8],
                 'evidence_errors':self.evidence_errors[:8],'exit':self.exit_code,'eof':self.eof,'stderr_eof':self.stderr_closed,
                 'terminal':self.terminal,'operational_qualification':False}
        try:self.final_record=self.record('final',payload)
        except Exception:
            # A failed publication cannot be converted into a successful receipt.
            self.final_record={'kind':'unpublished_final','payload':dict(payload,disposition='INCOMPLETE',evidence_errors=self.evidence_errors[:8])}
        self.state='DONE'
