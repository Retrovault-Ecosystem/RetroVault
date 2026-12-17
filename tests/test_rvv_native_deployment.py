from services import file_guard as guard
from pathlib import Path

import pytest

from services.presentation.native_deployment import (
    NativeVisualDeploymentService,
)
from services.presentation.visual_catalog import (
    VisualAsset,
    VisualAssetSource,
    VisualAssetType,
)
from services.presentation.visual_manifest import (
    VisualAssetCatalogManifest,
)


def make_package(
    root,
):
    package = (
        root
        / "retrovault"
        / "nes"
        / "classic"
    )

    package.mkdir(
        parents=True
    )

    descriptor = (
        package
        / "RetroVault_NES_Classic.cfg"
    )

    image = (
        package
        / "RetroVault_NES_Classic_1080p.png"
    )

    descriptor.write_text(
        'overlays = "1"\n'
        'overlay0_overlay = '
        '"RetroVault_NES_Classic_1080p.png"\n'
        'overlay0_full_screen = true\n'
        'overlay0_descs = 0\n',
        encoding="utf-8",
    )

    image.write_bytes(
        b"native-rvv-image"
    )

    return descriptor, image


def make_asset(
    *,
    source=VisualAssetSource.RVV_NATIVE,
    asset_type=VisualAssetType.OVERLAY,
    reference=(
        "retro-vault://overlays/"
        "retrovault/nes/classic/"
        "RetroVault_NES_Classic.cfg"
    ),
):
    return VisualAsset(
        id="rvv.overlay.nes.classic",
        display_name=(
            "Nintendo NES — RetroVault Classic"
        ),
        asset_type=asset_type,
        source=source,
        reference=reference,
        author="RetroVault",
    )


def make_service(
    tmp_path,
):
    repository = tmp_path / "repository"
    overlay_root = tmp_path / "overlays"

    descriptor, image = make_package(
        repository
    )

    service = NativeVisualDeploymentService(
        repository_root=repository,
        overlay_root=overlay_root,
    )

    return (
        service,
        repository,
        overlay_root,
        descriptor,
        image,
    )


def test_plan_maps_catalog_path_without_mutation(
    tmp_path,
):
    (
        service,
        _repository,
        overlay_root,
        descriptor,
        image,
    ) = make_service(
        tmp_path
    )

    plan = service.plan(
        make_asset()
    )

    assert plan.asset_id == (
        "rvv.overlay.nes.classic"
    )

    assert plan.relative_descriptor == Path(
        "retrovault/nes/classic/"
        "RetroVault_NES_Classic.cfg"
    )

    assert plan.source_descriptor == (
        descriptor.resolve()
    )

    assert plan.source_files == (
        descriptor.resolve(),
        image.resolve(),
    )

    assert plan.overlay_root == (
        overlay_root.resolve()
    )

    assert plan.destination_directory == (
        overlay_root.resolve()
        / "retrovault"
        / "nes"
        / "classic"
    )

    assert plan.destination_descriptor == (
        overlay_root.resolve()
        / "retrovault"
        / "nes"
        / "classic"
        / "RetroVault_NES_Classic.cfg"
    )

    assert plan.portable_reference == (
        "retro-vault://overlays/"
        "retrovault/nes/classic/"
        "RetroVault_NES_Classic.cfg"
    )

    assert not overlay_root.exists()


def test_deploy_copies_complete_native_package(
    tmp_path,
):
    (
        service,
        _repository,
        _overlay_root,
        descriptor,
        image,
    ) = make_service(
        tmp_path
    )

    plan = service.deploy(
        make_asset()
    )

    deployed_descriptor = (
        plan.destination_directory
        / descriptor.name
    )

    deployed_image = (
        plan.destination_directory
        / image.name
    )

    assert deployed_descriptor.read_bytes() == (
        descriptor.read_bytes()
    )

    assert deployed_image.read_bytes() == (
        image.read_bytes()
    )

    assert sorted(
        path.name
        for path in (
            plan.destination_directory
        ).iterdir()
    ) == sorted(
        (
            descriptor.name,
            image.name,
        )
    )


def test_redeploy_replaces_stale_package(
    tmp_path,
):
    (
        service,
        _repository,
        overlay_root,
        descriptor,
        image,
    ) = make_service(
        tmp_path
    )

    destination = (
        overlay_root
        / "retrovault"
        / "nes"
        / "classic"
    )

    destination.mkdir(
        parents=True
    )

    (
        destination
        / descriptor.name
    ).write_bytes(
        b"stale-descriptor"
    )

    (
        destination
        / image.name
    ).write_bytes(
        b"stale-image"
    )

    (
        destination
        / "obsolete-file.txt"
    ).write_text(
        "obsolete",
        encoding="utf-8",
    )

    service.deploy(
        make_asset()
    )

    assert (
        destination
        / descriptor.name
    ).read_bytes() == descriptor.read_bytes()

    assert (
        destination
        / image.name
    ).read_bytes() == image.read_bytes()

    assert not (destination / "obsolete-file.txt").exists()
    preserved, = destination.parent.glob(".classic.retrovault-preserved-*")
    assert (preserved / "obsolete-file.txt").read_text() == "obsolete"


def test_failed_final_replace_restores_previous_package(
    tmp_path,
    monkeypatch,
):
    (
        service,
        _repository,
        overlay_root,
        descriptor,
        image,
    ) = make_service(
        tmp_path
    )

    destination = (
        overlay_root
        / "retrovault"
        / "nes"
        / "classic"
    )

    destination.mkdir(
        parents=True
    )

    old_descriptor = (
        destination
        / descriptor.name
    )

    old_image = (
        destination
        / image.name
    )

    old_descriptor.write_bytes(
        b"previous-descriptor"
    )

    old_image.write_bytes(
        b"previous-image"
    )

    real_rename = guard.rename

    def controlled_replace(src_fd, source, dst_fd, target, flags):
        if source == ".classic.retrovault-staging" and target == "classic":
            raise OSError("simulated final package replace failure")
        return real_rename(src_fd, source, dst_fd, target, flags)

    monkeypatch.setattr(guard, "rename", controlled_replace)

    with pytest.raises(
        OSError,
        match="simulated final package",
    ):
        service.deploy(
            make_asset()
        )

    assert old_descriptor.read_bytes() == (
        b"previous-descriptor"
    )

    assert old_image.read_bytes() == (
        b"previous-image"
    )

    assert not (
        destination.parent
        / ".classic.retrovault-staging"
    ).exists()

    assert not (
        destination.parent
        / ".classic.retrovault-backup"
    ).exists()


def test_existing_staging_directory_blocks_deployment(
    tmp_path,
):
    (
        service,
        _repository,
        overlay_root,
        _descriptor,
        _image,
    ) = make_service(
        tmp_path
    )

    parent = (
        overlay_root
        / "retrovault"
        / "nes"
    )

    parent.mkdir(
        parents=True
    )

    staging = (
        parent
        / ".classic.retrovault-staging"
    )

    staging.mkdir()

    with pytest.raises(
        ValueError,
        match="staging directory",
    ):
        service.deploy(
            make_asset()
        )

    assert staging.is_dir()


def test_existing_backup_directory_blocks_deployment(
    tmp_path,
):
    (
        service,
        _repository,
        overlay_root,
        _descriptor,
        _image,
    ) = make_service(
        tmp_path
    )

    parent = (
        overlay_root
        / "retrovault"
        / "nes"
    )

    parent.mkdir(
        parents=True
    )

    backup = (
        parent
        / ".classic.retrovault-backup"
    )

    backup.mkdir()

    with pytest.raises(
        ValueError,
        match="backup directory",
    ):
        service.deploy(
            make_asset()
        )

    assert backup.is_dir()


def test_deploy_rejects_third_party_asset(
    tmp_path,
):
    service = NativeVisualDeploymentService(
        repository_root=tmp_path,
        overlay_root=tmp_path / "overlays",
    )

    with pytest.raises(
        ValueError,
        match="Only RVV-native",
    ):
        service.plan(
            make_asset(
                source=(
                    VisualAssetSource.THIRD_PARTY
                )
            )
        )


def test_deploy_rejects_non_overlay_asset(
    tmp_path,
):
    service = NativeVisualDeploymentService(
        repository_root=tmp_path,
        overlay_root=tmp_path / "overlays",
    )

    with pytest.raises(
        ValueError,
        match="overlay assets only",
    ):
        service.plan(
            make_asset(
                asset_type=(
                    VisualAssetType.SHADER
                )
            )
        )


def test_deploy_rejects_nonportable_reference(
    tmp_path,
):
    service = NativeVisualDeploymentService(
        repository_root=tmp_path,
        overlay_root=tmp_path / "overlays",
    )

    with pytest.raises(
        ValueError,
        match="portable overlay reference",
    ):
        service.plan(
            make_asset(
                reference="/tmp/example.cfg"
            )
        )


def test_deploy_rejects_parent_traversal(
    tmp_path,
):
    service = NativeVisualDeploymentService(
        repository_root=tmp_path,
        overlay_root=tmp_path / "overlays",
    )

    with pytest.raises(
        ValueError,
        match="unsafe components",
    ):
        service.plan(
            make_asset(
                reference=(
                    "retro-vault://overlays/"
                    "../outside.cfg"
                )
            )
        )


def test_source_must_remain_under_native_package_root(
    tmp_path,
):
    repository = tmp_path / "repository"
    overlay_root = tmp_path / "overlays"

    repository.mkdir()

    outside = repository / "outside.cfg"

    outside.write_text(
        'overlay0_overlay = "outside.png"\n',
        encoding="utf-8",
    )

    (repository / "outside.png").write_bytes(
        b"outside"
    )

    service = NativeVisualDeploymentService(
        repository_root=repository,
        overlay_root=overlay_root,
    )

    with pytest.raises(
        ValueError,
        match="repository package root",
    ):
        service.plan(
            make_asset(
                reference=(
                    "retro-vault://overlays/"
                    "outside.cfg"
                )
            )
        )


def test_overlay_image_must_remain_inside_package(
    tmp_path,
):
    repository = tmp_path / "repository"
    overlay_root = tmp_path / "overlays"

    package = (
        repository
        / "retrovault"
        / "nes"
        / "classic"
    )

    package.mkdir(
        parents=True
    )

    descriptor = package / "bad.cfg"

    descriptor.write_text(
        'overlay0_overlay = "../outside.png"\n',
        encoding="utf-8",
    )

    service = NativeVisualDeploymentService(
        repository_root=repository,
        overlay_root=overlay_root,
    )

    with pytest.raises(
        ValueError,
        match="unsafe components",
    ):
        service.plan(
            make_asset(
                reference=(
                    "retro-vault://overlays/"
                    "retrovault/nes/classic/bad.cfg"
                )
            )
        )


def test_production_catalog_asset_has_deployable_plan():
    root = Path(__file__).resolve().parents[1]

    asset = (
        VisualAssetCatalogManifest()
        .load()
        .require(
            "rvv.overlay.nes.classic"
        )
    )

    service = NativeVisualDeploymentService(
        repository_root=root,
        overlay_root=(
            root
            / ".test-runtime-overlays"
        ),
    )

    plan = service.plan(
        asset
    )

    assert plan.source_descriptor == (
        root
        / "retrovault"
        / "nes"
        / "classic"
        / "RetroVault_NES_Classic.cfg"
    )

    assert plan.relative_descriptor == Path(
        "retrovault/nes/classic/"
        "RetroVault_NES_Classic.cfg"
    )

    assert len(
        plan.source_files
    ) == 5

    assert (
        root
        / "retrovault"
        / "nes"
        / "classic"
        / "RetroVault_NES_Classic.production.json"
    ) in plan.source_files

    assert {
        source.name
        for source in plan.source_files
    } == {
        "RetroVault_NES_Classic.cfg",
        "RetroVault_NES_Classic_1080p.png",
        "RetroVault_NES_Classic.runtime.cfg",
        "RetroVault_NES_Classic.shader.cfg",
        "RetroVault_NES_Classic.production.json",
    }

    assert all(
        path.is_file()
        for path in plan.source_files
    )

    assert plan.destination_descriptor == (
        root
        / ".test-runtime-overlays"
        / "retrovault"
        / "nes"
        / "classic"
        / "RetroVault_NES_Classic.cfg"
    )

    assert plan.portable_reference == (
        "retro-vault://overlays/"
        "retrovault/nes/classic/"
        "RetroVault_NES_Classic.cfg"
    )

    assert not (
        root
        / ".test-runtime-overlays"
    ).exists()


def test_deployment_has_no_assignment_methods():
    assert not hasattr(
        NativeVisualDeploymentService,
        "assign_system_overlay",
    )

    assert not hasattr(
        NativeVisualDeploymentService,
        "assign_game_overlay",
    )

    assert not hasattr(
        NativeVisualDeploymentService,
        "assign_default_overlay",
    )


def test_native_deployment_includes_optional_runtime_descriptor(
    tmp_path,
):
    repository = tmp_path / "repository"
    overlay_root = tmp_path / "overlays"

    package = (
        repository
        / "retrovault"
        / "nes"
        / "classic"
    )
    package.mkdir(parents=True)

    descriptor = (
        package
        / "RetroVault_NES_Classic.cfg"
    )

    image = (
        package
        / "RetroVault_NES_Classic.png"
    )

    runtime_descriptor = (
        package
        / "RetroVault_NES_Classic.runtime.cfg"
    )

    descriptor.write_text(
        'overlay0_overlay = '
        '"RetroVault_NES_Classic.png"\n',
        encoding="utf-8",
    )

    image.write_bytes(b"png")

    runtime_descriptor.write_text(
        'custom_viewport_width = "1920"\n',
        encoding="utf-8",
    )

    asset = VisualAsset(
        id="rvv.overlay.nes.classic",
        display_name="NES",
        asset_type=VisualAssetType.OVERLAY,
        source=VisualAssetSource.RVV_NATIVE,
        reference=(
            "retro-vault://overlays/"
            "retrovault/nes/classic/"
            "RetroVault_NES_Classic.cfg"
        ),
    )

    service = NativeVisualDeploymentService(
        repository_root=repository,
        overlay_root=overlay_root,
    )

    plan = service.plan(asset)

    assert {
        source.name
        for source in plan.source_files
    } == {
        "RetroVault_NES_Classic.cfg",
        "RetroVault_NES_Classic.png",
        "RetroVault_NES_Classic.runtime.cfg",
    }

    service.deploy(asset)

    deployed = (
        overlay_root
        / "retrovault"
        / "nes"
        / "classic"
        / "RetroVault_NES_Classic.runtime.cfg"
    )

    assert (
        deployed.read_bytes()
        == runtime_descriptor.read_bytes()
    )


def test_overlay_detects_last_instant_package_replacement(tmp_path, monkeypatch):
    service, _, root, descriptor, _ = make_service(tmp_path)
    package = root / "retrovault/nes/classic"
    package.mkdir(parents=True)
    (package / descriptor.name).write_bytes(b"before")
    earlier = package.with_name("original")
    real_rename = guard.rename

    def swap(src_fd, name, dst_fd, target, flags):
        if name == ".classic.retrovault-staging":
            package.rename(earlier)
            package.mkdir()
            (package / "other.sav").write_bytes(b"latest")
        return real_rename(src_fd, name, dst_fd, target, flags)

    monkeypatch.setattr(guard, "rename", swap)
    with pytest.raises(guard.Changed):
        service.deploy(make_asset())
    assert (earlier / descriptor.name).read_bytes() == b"before"
    assert (package / "other.sav").read_bytes() == b"latest"
    assert not (package / descriptor.name).exists()


def test_overlay_wont_follow_redirect_into_another_package(tmp_path):
    service, _, root, _, _ = make_service(tmp_path)
    package = root / "retrovault/nes/classic"
    package.parent.mkdir(parents=True)
    unrelated = root / "other"
    unrelated.mkdir()
    (unrelated / "save").write_bytes(b"keep")
    package.symlink_to(unrelated, target_is_directory=True)
    with pytest.raises(ValueError):
        service.deploy(make_asset())
    assert list(unrelated.iterdir()) == [unrelated / "save"]


def test_overlay_unknown_staging_content_retained_on_failure(tmp_path, monkeypatch):
    service, _, root, _, _ = make_service(tmp_path)
    stage = root / "retrovault/nes/.classic.retrovault-staging"
    real_rename = guard.rename

    def inject(src_fd, name, dst_fd, target, flags):
        if name == stage.name:
            (stage / "other").write_text("keep")
            raise OSError("simulated publication failure")
        return real_rename(src_fd, name, dst_fd, target, flags)

    monkeypatch.setattr(guard, "rename", inject)
    with pytest.raises(OSError, match="simulated publication") as error:
        service.deploy(make_asset())
    assert "Cleanup failed" in error.value.__notes__[0]
    assert (stage / "other").read_text() == "keep"
    assert not (stage.parent / "classic").exists()
