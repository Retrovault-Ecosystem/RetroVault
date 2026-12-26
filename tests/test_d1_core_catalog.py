from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from unittest.mock import Mock

import pytest

from services.libretro_runtime.core_acquisition import PinnedCoreArtifact
from services.libretro_runtime.core_catalog import CoreOffer, OptionalCoreCatalog
from services.libretro_runtime.core_profiles import CoreBuildPin, core_profile_for


NES = 'platform.nintendo.nes'
SNES = 'platform.nintendo.snes'
GENESIS = 'platform.sega.genesis'
MASTER_SYSTEM = 'platform.sega.master.system'
CONTENT = b'synthetic core transfer bytes'


def build_for(platform, data=CONTENT):
    profile = core_profile_for(platform)
    artifact = PinnedCoreArtifact(profile.filename, len(data), sha256(data).hexdigest())
    return CoreBuildPin(artifact, profile.source_commit, '1' * 64)


def test_construction_listing_and_inspection_are_local_and_leave_storage_unchanged(tmp_path):
    pins = {SNES: build_for(SNES), NES: build_for(NES)}
    catalog = OptionalCoreCatalog(pins)
    pins.clear()
    offers = catalog.offers()
    assert tuple(offer.platform_id for offer in offers) == (NES, SNES)
    assert all(not catalog.is_installed(tmp_path, offer) for offer in offers)
    assert list(tmp_path.iterdir()) == []
    assert OptionalCoreCatalog({}).offers() == ()


def test_explicit_request_transfers_only_the_selected_pin_and_never_replaces_it(tmp_path):
    catalog = OptionalCoreCatalog({NES: build_for(NES), SNES: build_for(SNES)})
    selected, other = catalog.offers()
    transfer = Mock(side_effect=lambda pin: BytesIO(CONTENT))
    assert not catalog.is_installed(tmp_path, selected)
    transfer.assert_not_called()

    catalog.request_install(tmp_path, selected, open_transfer=transfer)
    transfer.assert_called_once_with(selected.build.artifact)
    assert transfer.call_args.args[0] is selected.build.artifact
    assert (tmp_path / selected.build.artifact.filename).read_bytes() == CONTENT
    assert catalog.is_installed(tmp_path, selected)
    assert not catalog.is_installed(tmp_path, other)

    with pytest.raises(FileExistsError):
        catalog.request_install(tmp_path, selected, open_transfer=transfer)
    transfer.assert_called_once()
    assert (tmp_path / selected.build.artifact.filename).read_bytes() == CONTENT


@pytest.mark.parametrize('offer', [
    'fceumm',
    CoreOffer(SNES, build_for(SNES)),
    CoreOffer(NES, build_for(NES, b'wrong binary')),
    CoreOffer(NES, replace(build_for(NES), manifest_sha256='2' * 64)),
])
def test_unavailable_or_stale_offer_does_not_open_transfer(tmp_path, offer):
    catalog = OptionalCoreCatalog({NES: build_for(NES)})
    transfer = Mock()
    with pytest.raises((TypeError, ValueError)):
        catalog.request_install(tmp_path, offer, open_transfer=transfer)
    transfer.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_catalog_rejects_unreviewed_platform_and_unapproved_source_commit():
    approved = build_for(NES)
    with pytest.raises(ValueError, match='No direct candidate policy'):
        OptionalCoreCatalog({'platform.nintendo.unsupported': approved})
    with pytest.raises(ValueError, match='artifact or build identity'):
        OptionalCoreCatalog({'platform.nintendo.n64': approved})
    with pytest.raises(ValueError, match='artifact or build identity'):
        OptionalCoreCatalog({NES: replace(approved, source_commit='0' * 40)})


def test_two_eligible_platforms_may_share_one_identical_core(tmp_path):
    build = build_for(GENESIS)
    catalog = OptionalCoreCatalog({GENESIS: build, MASTER_SYSTEM: build})
    genesis, master = catalog.offers()
    transfer = Mock(return_value=BytesIO(CONTENT))
    catalog.request_install(tmp_path, genesis, open_transfer=transfer)
    assert catalog.is_installed(tmp_path, master)
    transfer.assert_called_once_with(build.artifact)

    conflicting = build_for(MASTER_SYSTEM, b'different Genesis Plus GX binary')
    with pytest.raises(ValueError, match='share one installation filename'):
        OptionalCoreCatalog({GENESIS: build, MASTER_SYSTEM: conflicting})


def test_wrong_transfer_bytes_do_not_publish_an_installation(tmp_path):
    catalog = OptionalCoreCatalog({NES: build_for(NES)})
    selected, = catalog.offers()
    transfer = Mock(return_value=BytesIO(b'!' * len(CONTENT)))
    with pytest.raises(ValueError, match='pinned SHA-256'):
        catalog.request_install(tmp_path, selected, open_transfer=transfer)
    transfer.assert_called_once_with(selected.build.artifact)
    assert not catalog.is_installed(tmp_path, selected)
    assert list(tmp_path.iterdir()) == []
