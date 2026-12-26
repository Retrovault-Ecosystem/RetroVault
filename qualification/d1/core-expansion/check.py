"""Check the offline direct-play ledger against the exact regular app source.

No loading of cores, game files or user preferences. This checks retained
receipt references and coverage. It cannot authenticate the local build host
or reconstruct live observations from their hashes.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))

from services.emulators import core_manager
from services.emulators.models import DIRECT_PLATFORMS, NES, SNES
from services.libretro_runtime import desktop_catalog as catalog
from services.libretro_runtime.save_limits import MAX_STATE_BYTES
from services.libretro_runtime.core_profiles import profile_for_route, route_key
from services.libretro_runtime.desktop_sandbox import _runtime
from services.libretro_runtime.save_storage import _DESKTOP_SAVE_PREDECESSORS

LEDGER = '3659a72058579118b45fb6ea4703ef3abc53174512c4b1e514f5fb6d8303927e'
PRIOR = {
    NES: '3efb6c6c70f977fa062e36d6cf6303552cb1257bff866878d060fda493282751',
    SNES: '9e305c09a18e9af578fdc601492b97f6013b398e0447fcca3c68aa66862082b9',
}
PRIOR_SCOPE = '08757895356674f1b0b504bf91ac6b00c72a589f452d45e3c4586c3d9e888477'


def require(ok, what):
    if not ok:
        raise ValueError(what)


def _unique(fields):
    result = dict(fields)
    require(len(fields) == len(result), 'Duplicate field')
    return result


def _digest(value):
    require(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value), 'Expected SHA-256')


def _positive(value):
    return type(value) is int and value > 0


def _pair(value):
    return isinstance(value, list) and len(value) == 2 and all(map(_positive, value))


def _runtime_lineage():
    worker = ROOT / 'services/libretro_runtime/desktop_worker.py'
    pair = sha256(_runtime()).hexdigest(), sha256(worker.read_bytes()).hexdigest()
    seen = set()
    while pair is not None:
        require(pair not in seen, 'Duplicate worker generation')
        seen.add(pair)
        pair = _DESKTOP_SAVE_PREDECESSORS.get(pair)
    return seen


def _proofs(route, row, receipts, lineage, totals):
    if route in PRIOR:
        accepted = row['accepted']
        require('proofs' not in row and accepted['receipt'] == PRIOR[route]
                and _positive(accepted['save_bytes']) and _positive(accepted['state_bytes']),
                f'{route} lost its original acceptance')
        totals['retained original pairings'] += 1
        return True
    require('accepted' not in row, f'{route} cannot borrow a previous acceptance')
    matched = {'loose': {}, '7z': {}}
    save = set()
    steady = False
    for sample in row['proofs']:
        kind, ext = sample['form'], sample['extension']
        require(kind in matched and ext in row['formats'], f'{route} unknown input')
        _digest(sample['receipt'])
        _digest(sample['cartridge'])
        require(sample['receipt'] not in receipts, f'{route} repeated proof')
        receipts.add(sample['receipt'])
        require(ext not in matched[kind], f'{route} duplicate {ext} {kind} sample')
        matched[kind][ext] = sample['cartridge']
        require(tuple(sample['runtime']) in lineage, f'{route} missing save compatibility')
        hz = sample['tones_hz']
        require(_pair(sample['frames']) and min(sample['frames']) > 40 and _pair(sample['edges'])
                and min(sample['edges']) >= 2 and len(hz) == 2 and all(map(_pair, hz))
                and _positive(sample['state_bytes']) and sample['state_bytes'] <= MAX_STATE_BYTES,
                f'{route} incomplete pair of gameplay observations')
        require(type(sample['save_before_restore']) is bool and type(sample['steady_sample']) is bool,
                f'{route} ambiguous save or audio result')
        # The current SG-1000 diagnostic carries no battery marker. One
        # core exports a blank bank anyway. Do not infer game persistence.
        if route.partition('@')[0] == 'platform.sega.sg1000':
            require(not sample['save_before_restore'], f'{route} cannot count an empty bank as a save')
        save.add(sample['save_before_restore'])
        steady |= sample['steady_sample']
        totals[kind + ' two-session checks'] += 1
        totals['new sessions'] += 2
    require(steady and matched['loose'] == matched['7z'] and
            set(matched['loose']) == set(row['formats']),
            f'{route} needs a matching cartridge in both forms for every format')
    require(len(save) == 1, f'{route} inconsistent save checks')
    return save.pop()


def verify(doc, sources):
    require(doc['schema'] == 1 and doc['accepted_scope'] == PRIOR_SCOPE, 'Unexpected evidence scope')
    ledger, builds = doc['routes'], doc['builds']
    systems = set(dict(DIRECT_PLATFORMS))
    visible = {route_key(key, c.identifier) for c in core_manager.catalog() for key in c.direct}
    require(set(ledger) == visible == set(catalog.ROUTES) == set(core_manager.VERIFIED_TEMPLATES),
            'Core Manager, registered templates and proof ledger disagree')
    require({k.partition('@')[0] for k in ledger} == systems, 'System list differs')
    require({v['core'] for v in ledger.values()} == set(builds), 'Unreferenced or missing build')
    require(len({v['sha256'] for v in builds.values()}) == len(builds), 'Build aliases counted twice')
    totals = Counter(systems=len(systems), builds=len(builds), pairings=len(ledger))
    lineage = _runtime_lineage()
    receipts, saves = set(), set()
    for route, row in ledger.items():
        pin = catalog.entry(route)
        profile = profile_for_route(route)
        require(row['template'] == catalog.template_digest(route) and core_manager.verified_for_direct_play(route),
                f'{route} build has changed')
        require(row['core'] == profile.core_id and row['formats'] == sorted(profile.content_suffixes),
                f'{route} compatibility has changed')
        core = builds[profile.core_id]
        require((core['sha256'], core['file'], core['bytes'], core['inputs'], core['commit']) ==
                (pin.artifact.sha256, pin.artifact.filename, pin.artifact.size,
                 pin.manifest_sha256, pin.source_commit), f'{route} artifact has changed')
        if core['kind'] == 'previously_accepted':
            require(route in PRIOR, f'{route} missing build receipt')
        else:
            _digest(core['output_receipt'])
            if profile.core_id == 'genesis_plus_gx':
                require(core['kind'] == 'reused_matching_genesis_builds', 'Genesis history changed')
            else:
                repo, commit, digest = sources[profile.core_id]
                repo = repo.partition('@')[0].replace('--', '/') if '--' in repo else 'libretro/' + repo
                require(core['kind'] == 'two_offline_builds' and
                        (repo, commit, digest) == (core['repo'], core['commit'], core['source_sha256']),
                        f'{route} source recipe differs')
        if _proofs(route, row, receipts, lineage, totals):
            saves.add(route)
    require(saves == core_manager.VERIFIED_PERSISTENCE, 'Save coverage differs from the displayed checks')
    require(totals['loose two-session checks'] == totals['7z two-session checks'],
            'Input form counts differ')
    totals['save and state pairings'] = len(saves)
    totals['state-only pairings'] = len(ledger) - len(saves)
    return dict(totals)


def review():
    import runpy
    raw = (HERE / 'VERIFIED.json').read_bytes()
    require(sha256(raw).hexdigest() == LEDGER, 'Changed ledger')
    sources = runpy.run_path(str(HERE / 'build.py'))['SOURCES']
    return verify(json.loads(raw, object_pairs_hook=_unique), sources)


if __name__ == '__main__':
    print(json.dumps(review(), indent=2, sort_keys=True))

