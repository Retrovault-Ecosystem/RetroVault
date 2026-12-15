"""One-shot manager entry under the pinned, noninteractive guest SSH channel."""
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
STAGE = Path('/var/lib/retrovault-d1-stage/d1-managed-fceumm-32')
EVIDENCE = Path('/var/lib/retrovault-d1-evidence/d1-managed-fceumm-32')
sys.path[0:0] = [str(HERE), str(HERE.parents[2])]
import deploy
from library_proof import CONTROL, installed, require
from services.libretro_runtime.launch_boundary import digest
from services.libretro_runtime.library_admission import canonical, live_binding
from services.libretro_runtime.library_stream import LibraryStream
from services.libretro_runtime.worker_persistence import SavePayload, SaveBinding, SaveResult


def read(path):
    return deploy.read_file(path, protected=True)


def seal(name, value):
    raw = canonical(value)
    path = EVIDENCE / name
    deploy.create_file(path, raw)
    require(read(path) == raw, 'Evidence readback differs')
    return sha256(raw).hexdigest()


def retained(name):
    return json.loads(read(EVIDENCE / name), object_pairs_hook=deploy.unique_object)


def terminal(ticket, template, cleanup_pin):
    run, capture = retained('run.json'), retained('run-exit.json')
    worker = run['worker']
    bound = live_binding(worker['binding'])
    held = sha256(read(EVIDENCE / 'native-held-admission.json')).hexdigest()
    plan = ticket.verify_binding(template, bound, held)
    require(run['execution_disposition'] == 'OBSERVED' and run['primary'] is None and not run['cleanup']
            and not run['delivery'] and not run['recorder_stderr_observed'] and run['gate_exit_observed'] is True
            and run['watchdog_completion_observed'] is True and run['controller_exit'] == 0
            and run['pulse_relay']['terminal']['status'] == 'CLOSED'
            and capture['exit_status'] == 0 and capture['capture_complete'] is True
            and not any(capture[k] for k in ('timeout', 'primary', 'cleanup', 'delivery',
                                             'output_overflow', 'kill_requested'))
            and not read(EVIDENCE / 'run-stderr.bin')
            and worker == retained('native-exchange.json') and worker['saves']['wire'] == [6, 6]
            and run['gameplay_input']['result'] == 'PASS'
            and run['manager']['gate_pid'] == bound['worker_pid']
            and run['freeze']['observer_pid'] == bound['observer_pid']
            and run['manager']['workload'] == bound['invocation'], 'Managed session did not complete')
    for key, role in (('manager_terminal', 'workload'), ('watchdog_terminal', 'watchdog')):
        record = run[key]
        require(record['EXIT_CODE'] == 'exited' and record['EXIT_STATUS'] == '0'
                and record['INVOCATION_ID'] == run['manager'][role], 'Missing authenticated terminal record')
    last = run['observations'][-1]
    require(last['empty'] and last['tasks'] == 0 and last['populated'] is False and last['processes'] == []
            and last == retained('run.terminal.json')['sample']
            and retained('slice-stop.json') == {'activation': retained('slice-identity.json'),
                                               'owned_slice_removed': True}, 'Slice teardown differs')
    data = SavePayload.from_bytes(read(EVIDENCE / 'library-sram.bin'))
    metadata = worker['saves']['final'].copy()
    entry = metadata.pop('data')
    pin = metadata.pop('receipt_sha256')
    sram = SaveResult(SaveBinding(ticket.run_id, plan.sha256), payload=data, **metadata)
    require(sram.operation == 'FINAL_SRAM' and sram.status == 'OK' and sram.sequence == 2
            and pin == sram.sha256 and entry == {'path': 'library-sram.bin', 'bytes': data.size,
                                                'sha256': data.sha256}, 'Final save identity differs')
    terminal_digest = seal('library-terminal.json', {
        'binding': bound, 'ticket': ticket.sha256, 'cleanup': cleanup_pin, 'sram': pin,
        'files': {name: sha256(read(EVIDENCE / name)).hexdigest() for name in (
            'run.json', 'run-exit.json', 'run.terminal.json', 'native-exchange.json', 'slice-stop.json')},
    })
    return data, {'binding': bound, 'frames': worker['terminal']['frames'], 'status': 'STOPPED_CLEAN',
                  'evidence_sha256': terminal_digest, 'sram': {**metadata, 'receipt_sha256': pin}}


def release(stream, packet, payload):
    deadline = time.monotonic_ns() + 12_000_000_000
    stream.received, stream.sent = 6, 6
    stream.send('TERMINAL', packet, deadline, payload)
    _, verdict, _ = stream.receive({'FINALIZE'}, deadline)
    bound = packet['binding']
    identity = {'run_id': bound['run_id'], 'plan_sha256': bound['plan_sha256']}
    publication = verdict.get('publication')
    receipt = packet['sram']['receipt_sha256']
    if publication == 'WITHHELD' and verdict.get('save_receipt_sha256') is None:
        receipt = None
    expected = {'binding': identity, 'worker_pid': bound['worker_pid'],
                'terminal_sha256': packet['evidence_sha256'], 'save_receipt_sha256': receipt,
                'publication': publication}
    require(canonical(verdict) == canonical(expected)
            and publication in ('PUBLISHED', 'WITHHELD', 'UNCERTAIN'), 'Unexpected host save verdict')
    pin = digest({'domain': 'retrovault-managed-save-finalization-v1', **identity,
                  **{k: v for k, v in verdict.items() if k != 'binding'}})
    entry = seal('library-finalization.json', {'verdict': verdict, 'finalization_sha256': pin,
                                              'ticket': stream.ticket})
    stream.send('RELEASED', {'worker_pid': bound['worker_pid'], 'plan_sha256': identity['plan_sha256'],
                'finalization_sha256': pin, 'release_evidence_sha256': entry}, deadline)
    require(publication == 'PUBLISHED', 'Host save publication unresolved')


def end_endpoints(controls):
    endpoint = STAGE / 'endpoint'
    for name, pin in (('endpoint-readiness.py', '544db6022b9cec36941ffcbd1a507987687c23eaad1f7af12ef9fbb2fb369fdf'),
                      ('endpoint-down.sh', '55fe0469d3a708d118ac03be6c9fd9c756ec32f8809e82cbf763dc51abe04838')):
        require(sha256(read(endpoint / name)).hexdigest() == pin, 'Endpoint teardown input changed')
    result = subprocess.run(['/usr/bin/bash', str(endpoint / 'endpoint-down.sh'),
                             controls['dmi'], controls['mac'], controls['boot_id']],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=45, env=deploy.ENV)
    deploy.create_file(EVIDENCE / 'library-endpoint-down.stdout', result.stdout)
    deploy.create_file(EVIDENCE / 'library-endpoint-down.stderr', result.stderr)
    require(result.returncode == 0 and not result.stderr, 'Endpoint shutdown failed')
    receipt = json.loads(result.stdout)
    require(receipt['boot_id'] == controls['boot_id'] and all(receipt[k] is True for k in (
        'endpoint_root_absent', 'pulse_backend_directory_absent', 'roles_released')), 'Endpoint resources remain')
    return receipt


def serve(pin):
    require(os.getresuid() == os.getresgid() == (0, 0, 0) and HERE == STAGE / 'snapshot' / deploy.PACKAGE
            and not os.isatty(0) and not os.isatty(1), 'Use the isolated noninteractive guest authority')
    os.umask(0o077)
    ticket, template, _ = installed(pin)
    path = CONTROL / 'launch-controls.json'
    fields = json.loads(read(path))
    require(deploy.BOOT_ID.read_text().strip() == fields['boot_id'] == ticket.boot_id,
            'Unexpected boot at Library admission')
    stream = LibraryStream(0, 1, ticket.sha256, manager=True)
    with deploy.deployment_lock():
        owner = json.loads(read(deploy.OWNER), object_pairs_hook=deploy.unique_object)
        hashes, _ = deploy.load_payload(STAGE/'snapshot', HERE/'PAYLOAD-SHA256.json', ticket.manifest_sha256)
        require(owner == {'evidence': str(EVIDENCE), 'payload_sha256': ticket.manifest_sha256, 'hashes': hashes},
                'Installed worker does not own this session')
        seal('library-attempt.json', {'policy': pin, 'ticket': ticket.sha256, 'pid': os.getpid()})
        errors = []
        try:
            _, selected, _ = stream.receive({'RESERVE'}, time.monotonic_ns()+8_000_000_000)
            require(selected == {'candidate_sha256': ticket.candidate_sha256}, 'Different Library selection')
            reader, writer = os.dup(0), os.dup(1)
            try:
                status = deploy.run(owner, 'worker', path, ticket.controls_sha256, library=(reader, writer, pin))
                require(status == 0, 'Managed observer did not exit cleanly')
            finally:
                os.close(reader)
                os.close(writer)
        except BaseException as failure:
            errors.append(('worker', repr(failure)[:1024]))
        try:
            deploy.teardown(owner)
            require(not any(os.path.lexists(p) for p in (deploy.BASE, deploy.ROOT))
                    and all(deploy.unit_absent(unit) for unit in deploy.UNITS), 'Managed resources remain')
        except BaseException as failure:
            errors.append(('teardown', repr(failure)[:1024]))
        endpoint = None
        try:
            endpoint = end_endpoints(fields)
        except BaseException as failure:
            errors.append(('endpoints', repr(failure)[:1024]))
        cleanup = seal('library-teardown.json', {'ticket': ticket.sha256, 'errors': errors, 'endpoints': endpoint})
        require(not errors, str(errors))
    payload, packet = terminal(ticket, template, cleanup)
    release(stream, packet, payload)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Use a single independently pinned Library policy')
    serve(sys.argv[1])
