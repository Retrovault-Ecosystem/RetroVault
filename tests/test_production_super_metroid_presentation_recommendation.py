from services.presentation import (
    PresentationAssetReferenceResolver,
    PresentationRecommendationManifest,
    PresentationRecommendationResolver,
)


SNES = "platform.nintendo.snes"
SUPER_METROID = "game.super_metroid"

SNES_REFERENCE = (
    "retro-vault://shaders/"
    "retrovault/snes/classic/"
    "RetroVault_SNES_Classic_CRT.slangp"
)

SNES_OVERLAY_REFERENCE = (
    "retro-vault://overlays/"
    "retrovault/snes/classic/"
    "RetroVault_SNES_Classic.cfg"
)


def production_resolver(tmp_path):
    # These tests qualify reference selection, not external asset deployment.
    shader_root = tmp_path / "shaders"
    overlay_root = tmp_path / "overlays"
    for root, relative in ((shader_root, SNES_REFERENCE.split("://shaders/")[1]),
                           (overlay_root, SNES_OVERLAY_REFERENCE.split("://overlays/")[1])):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("synthetic reference-resolution fixture")
    return PresentationRecommendationResolver(
        catalog=PresentationRecommendationManifest().load(),
        asset_resolver=PresentationAssetReferenceResolver(
            shader_root=shader_root, overlay_root=overlay_root,
            artwork_root=tmp_path / "artwork"),
    )


def test_production_manifest_contains_snes_system_recommendation():
    catalog = (
        PresentationRecommendationManifest()
        .load()
    )

    profile = catalog.recommend(
        SNES
    )

    assert profile.shader == SNES_REFERENCE
    assert profile.overlay == SNES_OVERLAY_REFERENCE
    assert profile.artwork == ""


def test_super_metroid_has_no_independent_presentation_authority():
    catalog = (
        PresentationRecommendationManifest()
        .load()
    )

    profile = catalog.recommend_game(
        SUPER_METROID
    )

    assert profile.shader == ""
    assert profile.overlay == ""
    assert profile.artwork == ""


def test_snes_system_recommendation_resolves_to_native_crt(tmp_path):
    profile = production_resolver(tmp_path).resolve(
        SNES
    )

    assert profile.shader.endswith(
        "/retrovault/snes/classic/"
        "RetroVault_SNES_Classic_CRT.slangp"
    )

    assert profile.overlay.endswith(
        "/retrovault/snes/classic/"
        "RetroVault_SNES_Classic.cfg"
    )

    assert profile.artwork == ""


def test_super_metroid_inherits_snes_system_presentation(tmp_path):
    profile = production_resolver(tmp_path).resolve(
        SNES,
        SUPER_METROID,
    )

    assert profile.shader.endswith(
        "/retrovault/snes/classic/"
        "RetroVault_SNES_Classic_CRT.slangp"
    )

    assert profile.overlay.endswith(
        "/retrovault/snes/classic/"
        "RetroVault_SNES_Classic.cfg"
    )

    assert profile.artwork == ""


def test_unknown_snes_game_preserves_system_recommendation(tmp_path):
    profile = production_resolver(tmp_path).resolve(
        SNES,
        "game.unknown",
    )

    assert profile.shader.endswith(
        "/retrovault/snes/classic/"
        "RetroVault_SNES_Classic_CRT.slangp"
    )

    assert profile.overlay.endswith(
        "/retrovault/snes/classic/"
        "RetroVault_SNES_Classic.cfg"
    )

    assert profile.artwork == ""
