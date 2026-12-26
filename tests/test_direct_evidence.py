"""The regular app must never count a filename or a catalog row as a passing test."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from services.emulators.models import GENESIS, MASTER_SYSTEM, NES, SNES
from services.emulators import core_manager
from services.libretro_runtime import desktop_catalog

EVIDENCE = Path(__file__).resolve().parents[1] / 'qualification' / 'd1' / 'core-expansion'


@pytest.fixture(scope='module')
def audit():
    return runpy.run_path(str(EVIDENCE / 'check.py'))


@pytest.fixture(scope='module')
def ledger():
    return json.loads((EVIDENCE / 'VERIFIED.json').read_bytes())


def test_approved_playback_matches_the_entire_manager_inventory(audit):
    result = audit['review']()
    assert result['systems'] == len({key.partition('@')[0] for key in desktop_catalog.ROUTES})
    assert result['pairings'] == len(core_manager.VERIFIED_TEMPLATES)
    assert result['builds'] == len({desktop_catalog.entry(k).artifact.sha256 for k in desktop_catalog.ROUTES})
    assert result['retained original pairings'] == 2
    assert result['new sessions'] == 4 * result['loose two-session checks']
    assert result['save and state pairings'] == len(core_manager.VERIFIED_PERSISTENCE)


def test_sega_shares_a_build_but_never_a_direct_play_receipt(ledger):
    games = ledger['routes']
    assert games[GENESIS]['core'] == games[MASTER_SYSTEM]['core'] == 'genesis_plus_gx'
    assert games[GENESIS]['template'] != games[MASTER_SYSTEM]['template']
    assert games[NES]['core'] == 'fceumm' and games[SNES]['core'] == 'snes9x'
    seen = set()
    for key, row in games.items():
        if key.partition('@')[0] not in (GENESIS, MASTER_SYSTEM):
            continue
        for proof in row['proofs']:
            assert proof['save_before_restore'] is True
            assert proof['receipt'] not in seen
            seen.add(proof['receipt'])


@pytest.mark.parametrize('field,bad', [
    ('state_bytes', 0), ('state_bytes', 2**32), ('state_bytes', True),
    ('edges', [1, 7]), ('frames', [200, 0]), ('tones_hz', [[440, 440], [440, 0]]),
    ('cartridge', '0' * 64), ('runtime', ['0' * 64, '1' * 64]), ('save_before_restore', 'yes'),
])
def test_an_incomplete_or_mismatched_pair_is_rejected(audit, ledger, field, bad):
    route = deepcopy(ledger['routes'][GENESIS])
    route['proofs'][0][field] = bad
    with pytest.raises(ValueError):
        audit['_proofs'](GENESIS, route, set(), audit['_runtime_lineage'](), Counter())


@pytest.mark.parametrize('change', ('same_receipt', 'same_sample', 'no_matching_pair',
                                    'unobserved_extension', 'borrow_earlier_verdict', 'no_steady_sample'))
def test_cannot_claim_coverage_for_untested_inputs(audit, ledger, change):
    route = deepcopy(ledger['routes'][GENESIS])
    proofs = route['proofs']
    if change == 'same_receipt':
        proofs[-1]['receipt'] = proofs[0]['receipt']
    elif change == 'same_sample':
        proofs.append(dict(proofs[0], receipt='1' * 64))
    elif change == 'no_matching_pair':
        proofs.pop()
    elif change == 'unobserved_extension':
        route['formats'].append('.sms')
    elif change == 'borrow_earlier_verdict':
        route['accepted'] = ledger['routes'][NES]['accepted']
    else:
        for proof in proofs:
            proof['steady_sample'] = False
    with pytest.raises(ValueError):
        audit['_proofs'](GENESIS, route, set(), audit['_runtime_lineage'](), Counter())
