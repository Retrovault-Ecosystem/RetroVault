import pytest

from services.assets import (
    AssetOrganizer,
)
from services.assets import (
    organizer as organizer_module,
)


def make_roots(
    tmp_path,
):
    source = tmp_path / "import"
    overlays = tmp_path / "overlays"
    shaders = tmp_path / "shaders"

    source.mkdir()
    overlays.mkdir()
    shaders.mkdir()

    return source, overlays, shaders


def make_assets(
    source,
):
    overlay_package = (
        source / "bezels" / "nes"
    )
    overlay_package.mkdir(
        parents=True
    )

    image = (
        overlay_package / "frame.png"
    )
    image.write_bytes(
        b"overlay-image"
    )

    config = (
        overlay_package / "duck.cfg"
    )
    config.write_text(
        (
            'overlays = "1"\n'
            'overlay0_overlay = "frame.png"\n'
        ),
        encoding="utf-8",
    )

    shader_package = (
        source / "crt"
    )
    shader_package.mkdir()

    shader = (
        shader_package / "display.slang"
    )
    shader.write_text(
        "shader-content",
        encoding="utf-8",
    )

    return config, image, shader


def test_execute_moves_planned_assets(
    tmp_path,
):
    source, overlays, shaders = (
        make_roots(tmp_path)
    )
    config, image, shader = make_assets(
        source
    )

    organizer = AssetOrganizer()
    plan = organizer.plan(
        source,
        overlays,
        shaders,
    )

    result = organizer.execute(
        plan
    )

    assert result.moved_count == 3
    assert result.overlay_count == 2
    assert result.shader_count == 1

    assert not config.exists()
    assert not image.exists()
    assert not shader.exists()

    assert (
        overlays
        / "bezels"
        / "nes"
        / "duck.cfg"
    ).is_file()

    assert (
        overlays
        / "bezels"
        / "nes"
        / "frame.png"
    ).is_file()

    assert (
        shaders
        / "crt"
        / "display.slang"
    ).is_file()


def test_execute_preserves_file_contents(
    tmp_path,
):
    source, overlays, shaders = (
        make_roots(tmp_path)
    )
    _config, _image, _shader = (
        make_assets(source)
    )

    organizer = AssetOrganizer()
    result = organizer.execute(
        organizer.plan(
            source,
            overlays,
            shaders,
        )
    )

    assert result.moved_count == 3
    assert (
        overlays
        / "bezels"
        / "nes"
        / "frame.png"
    ).read_bytes() == b"overlay-image"

    assert (
        shaders
        / "crt"
        / "display.slang"
    ).read_text(
        encoding="utf-8"
    ) == "shader-content"


def test_execute_rejects_unready_plan(
    tmp_path,
):
    source, overlays, shaders = (
        make_roots(tmp_path)
    )

    organizer = AssetOrganizer()
    plan = organizer.plan(
        source,
        overlays,
        shaders,
    )

    assert not plan.ready

    with pytest.raises(
        ValueError,
        match="Asset plan is not ready",
    ):
        organizer.execute(plan)


def test_missing_source_blocks_all_moves(
    tmp_path,
):
    source, overlays, shaders = (
        make_roots(tmp_path)
    )
    config, image, shader = make_assets(
        source
    )

    organizer = AssetOrganizer()
    plan = organizer.plan(
        source,
        overlays,
        shaders,
    )

    config.unlink()

    with pytest.raises(
        ValueError,
        match=(
            "Planned source no longer exists"
        ),
    ):
        organizer.execute(plan)

    assert image.is_file()
    assert shader.is_file()
    assert not any(
        overlays.rglob("*")
    )
    assert not any(
        shaders.rglob("*")
    )


def test_late_destination_collision_blocks_all_moves(
    tmp_path,
):
    source, overlays, shaders = (
        make_roots(tmp_path)
    )
    config, image, shader = make_assets(
        source
    )

    organizer = AssetOrganizer()
    plan = organizer.plan(
        source,
        overlays,
        shaders,
    )

    collision = (
        overlays
        / "bezels"
        / "nes"
        / "duck.cfg"
    )
    collision.parent.mkdir(
        parents=True
    )
    collision.write_text(
        "existing",
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match=(
            "Planned destination now exists"
        ),
    ):
        organizer.execute(plan)

    assert config.is_file()
    assert image.is_file()
    assert shader.is_file()
    assert collision.read_text(
        encoding="utf-8"
    ) == "existing"


def test_failure_rolls_back_completed_moves(
    tmp_path,
    monkeypatch,
):
    source, overlays, shaders = (
        make_roots(tmp_path)
    )
    config, image, shader = make_assets(
        source
    )

    organizer = AssetOrganizer()
    plan = organizer.plan(
        source,
        overlays,
        shaders,
    )

    real_move = organizer_module.guard.rename
    calls = 0

    def failing_move(
        src_fd, source_name, dst_fd, destination_name, flags,
    ):
        nonlocal calls
        if src_fd != dst_fd:
            calls += 1

        if src_fd != dst_fd and calls == 2:
            raise OSError(
                "simulated move failure"
            )

        return real_move(src_fd, source_name, dst_fd, destination_name, flags)

    monkeypatch.setattr(
        organizer_module.guard,
        "rename",
        failing_move,
    )

    with pytest.raises(
        RuntimeError,
        match=(
            "completed moves were rolled back"
        ),
    ):
        organizer.execute(plan)

    assert config.is_file()
    assert image.is_file()
    assert shader.is_file()

    assert not any(
        path.is_file()
        for path in overlays.rglob("*")
    )
    assert not any(
        path.is_file()
        for path in shaders.rglob("*")
    )


def test_executor_requires_asset_plan():
    with pytest.raises(
        TypeError,
        match="Expected an AssetPlan",
    ):
        AssetOrganizer().execute(
            object()
        )


@pytest.mark.parametrize("replace", ["source", "parent", "redirect"])
def test_asset_preview_rejects_substitution(tmp_path, replace):
    source, overlays, shaders = make_roots(tmp_path)
    config, image, shader = make_assets(source)
    manager = AssetOrganizer()
    plan = manager.plan(source, overlays, shaders)
    if replace == "source":
        image.write_bytes(b"x" * image.stat().st_size)
    else:
        original = overlays.with_name("previous")
        overlays.rename(original)
        if replace == "redirect":
            overlays.symlink_to(original, target_is_directory=True)
        else:
            overlays.mkdir()
    with pytest.raises(ValueError, match="changed after planning"):
        manager.execute(plan)
    assert all(p.exists() for p in (config, image, shader))
    assert not any(shaders.iterdir())


def test_swap_at_detach_keeps_replacement_at_source(tmp_path, monkeypatch):
    source, overlays, shaders = make_roots(tmp_path)
    config, image, shader = make_assets(source)
    manager = AssetOrganizer()
    plan = manager.plan(source, overlays, shaders)
    real = organizer_module.guard.rename

    def swap(fd, name, out, target, flags):
        if name == config.name and target.startswith(".retiring-"):
            config.rename(config.with_suffix(".old"))
            config.write_bytes(b"concurrent")
        return real(fd, name, out, target, flags)

    monkeypatch.setattr(organizer_module.guard, "rename", swap)
    with pytest.raises(RuntimeError):
        manager.execute(plan)
    assert config.read_bytes() == b"concurrent"
    assert config.with_suffix(".old").is_file()
    assert all(p.is_file() for p in (image, shader))
    assert not plan.moves[0].destination.exists()


@pytest.mark.parametrize("compete", ["destination", "rollback", "recreated_source"])
def test_move_and_rollback_never_clobber_another_writer(tmp_path, monkeypatch, compete):
    source, overlays, shaders = make_roots(tmp_path)
    make_assets(source)
    manager = AssetOrganizer()
    plan = manager.plan(source, overlays, shaders)
    first, second, untouched = plan.moves
    before = first.source.read_bytes()
    real = organizer_module.guard.rename

    def collide(fd, name, out, target, flags):
        if target == second.destination.name and fd != out:
            second.destination.write_bytes(b"theirs")
            if compete == "rollback":
                first.destination.write_bytes(b"newer")
            elif compete == "recreated_source":
                first.source.write_bytes(b"recreated")
        return real(fd, name, out, target, flags)

    monkeypatch.setattr(organizer_module.guard, "rename", collide)
    with pytest.raises(RuntimeError) as caught:
        manager.execute(plan)
    assert second.destination.read_bytes() == b"theirs"
    assert second.source.is_file() and untouched.source.is_file()
    if compete == "destination":
        assert first.source.read_bytes() == before and not first.destination.exists()
    else:
        assert "rollback failed" in str(caught.value)
        if compete == "rollback":
            assert first.destination.read_bytes() == b"newer"
        else:
            assert first.source.read_bytes() == b"recreated"
            assert first.destination.read_bytes() == before


def test_preview_rejects_config_changed_after_reference_read(tmp_path, monkeypatch):
    source, overlays, shaders = make_roots(tmp_path)
    config, _, _ = make_assets(source)
    manager = AssetOrganizer()
    original = manager._overlay_references

    def change(path):
        refs = original(path)
        config.write_bytes(b'redirected')
        return refs

    monkeypatch.setattr(manager, "_overlay_references", change)
    plan = manager.plan(source, overlays, shaders)
    assert not plan.ready and any("changed" in message for message in plan.errors)
    assert config.read_bytes() == b"redirected"


def test_rollback_refuses_last_moment_destination_swap(tmp_path, monkeypatch):
    source, overlays, shaders = make_roots(tmp_path)
    make_assets(source)
    manager = AssetOrganizer()
    plan = manager.plan(source, overlays, shaders)
    first, second, _ = plan.moves
    real = organizer_module.guard.rename
    failed = False

    def swap(fd, name, out, target, flags):
        nonlocal failed
        if fd != out and target == second.destination.name:
            failed = True
            raise OSError("interrupted")
        if failed and name == first.destination.name and target.startswith(".retiring-"):
            first.destination.rename(first.destination.with_suffix(".old"))
            first.destination.write_bytes(b"user")
        return real(fd, name, out, target, flags)

    monkeypatch.setattr(organizer_module.guard, "rename", swap)
    with pytest.raises(RuntimeError, match="rollback failed"):
        manager.execute(plan)
    assert first.destination.read_bytes() == b"user"
    assert first.destination.with_suffix(".old").exists()
    assert second.source.exists()
