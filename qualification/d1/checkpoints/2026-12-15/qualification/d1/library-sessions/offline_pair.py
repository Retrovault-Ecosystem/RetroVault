"""Exercise the Library client and the packaged bridge without a core or guest.

This synthetic peer is never packaged. It uses the caller's own credentials
on an isolated socket pair and records its separate, simulated display results.
"""
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4

HERE = Path(__file__).resolve().parent


def check(cond):
    if not cond:
        raise AssertionError('Offline peer contract failed')


def peer(assembly, directory):
    root = assembly/'check'
    sys.path[:0] = [str(root/'snapshot/qualification/d1/managed-deployment'), str(root/'snapshot')]
    import library_server
    from library_proof import Proof
    from native_authorization import LaunchBinding
    from services.libretro_runtime.library_admission import canonical, document, LibraryTicket
    from services.libretro_runtime.library_stream import LibraryStream
    from services.libretro_runtime.profiled_plan_context import read_template
    from services.libretro_runtime import library_supervisor as supervisor
    from services.libretro_runtime.worker_persistence import WorkerSaveSession
    from services.libretro_runtime.worker_save_transport import SaveSocketTransport, WorkerSocketSavePort

    require_local = (os.getpid(), os.getuid(), os.getgid())
    check(os.getuid() not in (0, 60321) and not (root/'runtime/sdk/services/libretro_runtime/core.py').exists()
          if assembly.name == 'relay' else os.getuid() not in (0, 60321))
    fixture = read_template((assembly/'TEMPLATE.json').read_bytes())
    policy = document((directory/'library.json').read_bytes())
    ticket = LibraryTicket(**policy['ticket'])
    server = LibraryStream(0, 1, ticket.sha256, manager=True)
    deadline = time.monotonic() + 12
    _, request, _ = server.receive({'RESERVE'}, int(deadline*1e9))
    check(request == {'candidate_sha256': ticket.candidate_sha256})
    plan = fixture.bind(run_id=ticket.run_id, runtime_tree_sha256=ticket.runtime_sha256,
                        worker_source_sha256=ticket.worker_source_sha256, admission_receipt_sha256='3'*64)
    observed = LaunchBinding(ticket.vm_uuid, str(uuid4()), ticket.boot_id, ticket.manifest_sha256,
                             ticket.runtime_sha256, ticket.archive_sha256, plan.request.core_sha256,
                             plan.request.content_sha256, plan.sha256, ticket.run_id, uuid4().hex,
                             os.getppid(), os.getpid())
    def local(sock, binding, expected, *, role):
        check(role=='supervisor' and expected==(os.getpid(),60321,60321))
        return SaveSocketTransport(sock,binding,require_local)
    supervisor.SaveSocketTransport = local
    def retain(name, raw):
        with (directory/name).open('xb') as f:
            f.write(raw)
        return {'path':name, 'bytes':len(raw),'sha256':sha256(raw).hexdigest()}
    library_server.seal = lambda name, value: retain(name,canonical(value))['sha256']
    p, c = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_NONBLOCK)
    with p,c:
        bridge = supervisor.LibrarySupervisor(server, ticket, fixture, observed, plan, p,
                    verify_peer=lambda:check(c.fileno()>=0),guards=())
        worker = WorkerSaveSession(bridge.binding, WorkerSocketSavePort(
            SaveSocketTransport(c,bridge.binding,require_local)))
        proof = Proof(bridge, policy['previous'])
        proof.reserve(deadline)
        class SyntheticCartridge:
            phase, frames, restored, loaded = 'prepared', 0, None, None
            def restore_sram(self,data):
                check(not self.frames and data == self.snapshot_sram())
                self.restored = data
            def serialize_state(self):
                return bytes((2,1)) + bytes(524286)
            def unserialize_state(self,data):
                check(self.restored and data==self.serialize_state())
                self.loaded = data
            def snapshot_sram(self):
                if fixture.request.platform_id=='platform.sega.genesis':
                    return bytes.fromhex('5256000100fe')
                return bytes.fromhex('525601fe') + bytes(8188)
        if assembly.name == 'relay':
            import services.libretro_runtime as sdk
            sdk.__path__.append(str(root/'runtime/sdk/services/libretro_runtime'))
            from services.libretro_runtime.library_worker import InertSession
            from services.libretro_runtime.profiled_protocol import ProfiledTranscript
            from library_profile import validate_ready
            core = InertSession(plan.request)
            av = core.prepare()
            proto = ProfiledTranscript(plan, plan.sha256)
            validate_ready(fixture.request.platform_id, proto.ready_payload(
                options=core.effective_options(), source_rate=av.timing.sample_rate, fps=av.timing.fps,
                width=av.geometry.base_width,height=av.geometry.base_height))
        else:
            core = SyntheticCartridge()
        worker.start(core)
        def save(name,value):
            return retain(name,canonical(value))
        proof.startup(deadline,save)
        proof.playing(deadline)
        if assembly.name=='relay':
            for bit in (0,8,0):
                core.input.set_button(bit,True)
                core.run_frame()
                core.input.set_button(bit,False)
                core.run_frame()
            check((core.count, core.stored)==(2,1))
        else:
            check(bool(core.restored) == proof.second)
            core.frames = 80
        proof._checkpoint('before', deadline)
        proof._acknowledge('before', deadline, save)
        command = bridge.receive_command(int(deadline*1e9))
        check(command.slot==3 and command.operation==('LOAD_STATE' if proof.second else 'SAVE_STATE'))
        bridge.worker.send_state(command)
        check(worker.service(core))
        record = bridge.worker.receive_result()
        check(not worker.service(core) and record.status=='OK')
        if proof.second:
            check(core.loaded == command.payload.data)
        bridge._sequence = command.sequence
        bridge.publish(record, int(deadline*1e9))
        proof._checkpoint('after',deadline)
        proof._acknowledge('after', deadline, save)
        bridge.request_stop(int(deadline*1e9))
        proof.first_stop = time.monotonic()
        worker.finish(core)
        c.close()
        proof.final(retain)
        if assembly.name=='relay':
            check(core.close()==())
        final = proof.saves['final'].copy()
        final.pop('data')
        from services.libretro_runtime.worker_persistence import SavePayload
        payload = SavePayload.from_bytes((directory/'library-sram.bin').read_bytes())
        packet = dict(binding=bridge.bound, frames=core.frames,status='STOPPED_CLEAN',
                      evidence_sha256=save('offline-terminal.json',proof.saves)['sha256'],sram=final)
        library_server.release(server, packet,payload)
        check((server.received,server.sent)==(7,8))


def client(assembly, path, session):
    from play_library import exercise, pin, put, canonical, document, LibraryTicket, LibraryStream
    path.mkdir(exist_ok=True,mode=0o700)
    if session == 1:
        for name in ('leases','saves'):
            (path/name).mkdir(mode=0o700)
    root = path/str(session)
    root.mkdir(mode=0o700)
    meta = document((assembly/'FREEZE.json').read_bytes())
    ticket = LibraryTicket(uuid4().hex, str(uuid4()), str(uuid4()), meta['manifest_sha256'],
        meta['runtime_sha256'],meta['archive_sha256'],'c'*64,meta['worker_source_sha256'],
        meta['template_sha256'],meta['candidate_sha256'],'d'*64)
    previous = None
    if session == 2:
        raw = (path/'1/receipt.json').read_bytes()
        row = document(raw)
        previous = dict(verdict_sha256=pin(raw),sram_sha256=row['sram_sha256'],state_sha256=row['state_sha256'])
    policy = dict(ticket=asdict(ticket),previous=previous)
    put(root/'library.json',canonical(policy))
    processes=[]
    def connect(t,deadline):
        check(t==ticket and not processes)
        p = subprocess.Popen(['/usr/bin/python3.14','-I','-B','-S',str(Path(__file__).resolve()),'peer',
                              str(assembly),str(root)], stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0)
        processes.append(p)
        return LibraryStream(p.stdout.fileno(),p.stdin.fileno(),ticket.sha256)
    try:
        receipt = exercise(root, path, assembly,policy,connect)
    finally:
        for p in processes:
            p.stdin.close()
            code = p.wait(timeout=15)
            p.stdout.close()
    check(code==0 and len(processes)==1)
    check([r['kind'] for r in receipt['events']]==['play','playing','before','request','state','after','stop','published'])
    check(receipt['events'][-1]['sent']==7 and receipt['events'][-1]['received']==8)
    put(root/'receipt.json',canonical(receipt))
    print('OFFLINE', meta['console'],session,'PASS',receipt['sram_sha256'],receipt['state_sha256'])


if __name__ == '__main__':
    if sys.argv[1]=='peer':
        peer(*map(Path,sys.argv[2:]))
    else:
        sys.path.insert(0,str(HERE))
        client(Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3]))
