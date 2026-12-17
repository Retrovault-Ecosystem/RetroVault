"""Generate disposable, independently inspectable legacy-preservation evidence.

No installation, package execution, SDK, application, or gameplay is invoked.
The only child processes are this project's controlled Python fault injectors.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

from scripts import legacy_release as legacy
from scripts import linux_release as release


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n')


def create_fixture(root, kind):
    with release.owned_root(root, create=True):
        version = root / 'releases/old'
        (version / '.venv/bin').mkdir(parents=True)
        (version / 'app.py').write_bytes(b'Synthetic app: never execute\n')
        (version / '.venv/bin/python').write_bytes(b'Synthetic interpreter: never execute\n')
        record = {'files': {'app.py': release.sha((version / 'app.py').read_bytes())}}
        if kind == 'valid':
            record['environment'] = release.environment_inventory(version)
        if kind in ('valid', 'legacy'):
            write_json(version / 'release.json', record)
        elif kind == 'malformed':
            (version / 'release.json').write_bytes(b'{malformed receipt')
        (version / 'unknown-note').write_bytes(b'Unknown data must survive unchanged\n')
        (version / 'unknown-empty-directory').mkdir()
        (root / 'outside-link').symlink_to(root.parent / 'outside-data')
        write_json(root / 'state.json', {'current': 'old', 'previous': None})
        (root / 'retrovault').write_bytes(b'Synthetic launcher: never execute\n')
    (root.parent / 'outside-data').write_bytes(b'Unrelated synthetic data\n')


CHILD = r'''
import os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts import legacy_release as legacy
root=Path(sys.argv[2]); action=sys.argv[3]; phase=sys.argv[4]
original=legacy._rename_noreplace
save=legacy._save_receipt
def die(): os.kill(os.getpid(), signal.SIGKILL)
def rename(source,destination, *context_args):
    directory_move=source.is_dir()
    if directory_move and phase=='before-move': die()
    original(source,destination, *context_args)
    if directory_move and phase=='after-move': die()
def update(path,record, *context_args):
    if phase=='before-receipt': die()
    save(path,record, *context_args)
    if phase=='after-receipt': die()
legacy._rename_noreplace=rename
legacy._save_receipt=update
if action=='preserve': legacy.preserve_remove(root)
else: legacy.recover_preserved(root,sys.argv[5])
'''


def check(value, message):
    if not value:
        raise RuntimeError(message)


def qualify(evidence):
    evidence = Path(evidence).absolute()
    evidence.mkdir(parents=True, exist_ok=False)
    plan = ['receipt-' + kind for kind in ('missing', 'legacy', 'malformed', 'valid')]
    plan += [action + '-' + phase for action in ('preserve', 'recover')
             for phase in ('before-move', 'after-move', 'before-receipt', 'after-receipt')]
    write_json(evidence / 'planned-cases.json', plan)
    results = {name: {'id': name, 'status': 'NOT TESTED'} for name in plan}
    repo = Path(__file__).resolve().parents[1]
    source_hashes = {name: hashlib.sha256((repo / name).read_bytes()).hexdigest()
                     for name in ('scripts/legacy_release.py', 'scripts/linux_release.py', 'services/file_guard.py',
                                  'scripts/qualify_legacy_release.py')}
    write_json(evidence / 'source-identity.json', source_hashes)
    failed = False
    for name in plan:
        if failed:
            break
        case = evidence / name
        case.mkdir()
        root = case / 'install'
        results[name]['expected'] = {'inventory_preserved': True, 'qualification': 'UNVERIFIED'}
        try:
            create_fixture(root, name[8:] if name.startswith('receipt-') else 'legacy')
            before = legacy.inventory(root)
            outside = (case / 'outside-data').read_bytes()
            write_json(case / 'before.json', before)
            if name.startswith('receipt-'):
                record = legacy.preserve_remove(root)
                write_json(case / 'preserved.json', legacy.inventory(Path(record['preserved'])))
                check(legacy.inventory(Path(record['preserved'])) == before, 'Preservation mismatch')
                record = legacy.recover_preserved(root, record['receipt'])
            else:
                action, phase = name.split('-', 1)
                receipt = ''
                if action == 'recover':
                    receipt = legacy.preserve_remove(root)['receipt']
                command = [sys.executable, '-I', '-B', '-c', CHILD, str(repo), str(root), action, phase, receipt]
                child = subprocess.run(command, capture_output=True, text=True, timeout=15)
                write_json(case / 'child.json', {'exit_code': child.returncode,
                           'expected_exit_code': -signal.SIGKILL,
                           'stdout': child.stdout, 'stderr': child.stderr})
                check(child.returncode == -signal.SIGKILL, 'Fault injection did not reach expected SIGKILL')
                receipts = list(case.glob('install.preservation-*.json'))
                check(len(receipts) == 1, 'Missing/ambiguous transaction receipt')
                receipt = receipts[0]
                raw_journal = receipt.read_bytes()
                (case / 'interrupted-journal.json').write_bytes(raw_journal)
                pending = json.loads(raw_journal)
                before_move = phase == 'before-move'
                expected_root = before_move if action == 'preserve' else not before_move
                expected_status = ('PRESERVED' if phase == 'after-receipt' else 'PREPARED') if action == 'preserve' else ('RECOVERED' if phase == 'after-receipt' else 'PRESERVED')
                expected_boundary = {'root_present': expected_root, 'preserved_present': not expected_root,
                                     'journal_status': expected_status}
                observed_boundary = {'root_present': os.path.lexists(root),
                                     'preserved_present': os.path.lexists(pending['preserved']),
                                     'journal_status': pending['status']}
                write_json(case / 'interrupted-boundary.json', {'expected': expected_boundary,
                           'observed': observed_boundary, 'journal_sha256': hashlib.sha256(raw_journal).hexdigest()})
                check(observed_boundary == expected_boundary, 'Unexpected interruption boundary')
                location = root if root.exists() else Path(pending['preserved'])
                interrupted = legacy.inventory(location)
                write_json(case / 'interrupted.json', interrupted)
                check(interrupted == before, 'Interrupted contents changed')
                if action == 'preserve':
                    legacy.preserve_remove(root, receipt)
                record = legacy.recover_preserved(root, receipt)
            after = legacy.inventory(root)
            write_json(case / 'after.json', after)
            check(after == before, 'Recovery inventory mismatch')
            check(record['qualification'] == 'UNVERIFIED', 'Receipt trust was incorrectly promoted')
            check((case / 'outside-data').read_bytes() == outside, 'External data changed')
            results[name].update(status='PASS', observed={'inventory_preserved': True,
                                'qualification': record['qualification'], 'final_status': record['status']})
        except Exception as exc:
            results[name].update(status='FAIL', error=type(exc).__name__ + ': ' + str(exc))
            failed = True
        finally:
            write_json(evidence / 'results.json', list(results.values()))
    # Reconcile against the frozen inventory; unstarted cases remain explicit.
    check(set(results) == set(plan), 'Report inventory mismatch')
    complete = all(result['status'] == 'PASS' for result in results.values())
    write_json(evidence / 'qualification.json', {'status': 'PASS' if complete else 'INCOMPLETE',
               'planned': len(plan), 'passed': sum(r['status'] == 'PASS' for r in results.values()),
               'scope': 'Synthetic preservation/recovery only; release authorization withheld'})
    return 0 if complete else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-dir', type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(qualify(args.evidence_dir))
