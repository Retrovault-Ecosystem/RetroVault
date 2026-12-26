from unittest.mock import Mock

from PyQt6.QtWidgets import QApplication, QInputDialog

from services.library.models import Game
from ui.library.details.game_details import GameDetails


_APP = QApplication.instance()

if _APP is None:
    _APP = QApplication([])



import pytest


@pytest.fixture(autouse=True)
def _continue_without_cheats(
    monkeypatch,
    retroarch_profile,
):
    """
    Archive-launch tests validate archive selection and
    LaunchProfile propagation, not interactive Cheat Studio UX.

    The production launch path must retain CheatStudio.choose().
    These headless tests deterministically choose the supported
    Continue Without Cheats path so no modal dialog can block.
    """

    monkeypatch.setattr(
        GameDetails,
        "_select_cheats",
        lambda self, launch_game, archive_member="": [],
    )

# RETROVAULT_ARCHIVE_MODAL_TEST_GUARD
# Production archive warnings remain modal. Automated tests intercept
# QMessageBox.warning so development regressions cannot block headless
# pytest execution with a real popup.
@pytest.fixture(autouse=True)
def _suppress_archive_warning_popups(monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args, **kwargs: QMessageBox.StandardButton.Ok,
    )


def _game(rom):
    return Game(
        name="Variant Game",
        platform="Nintendo Entertainment System",
        year=1987,
        genre="Platform",
        core="fceumm_libretro.so",
        rom=rom,
        rvdb_platform_id="platform.nintendo.nes",
    )


def test_single_archive_member_launches_without_dialog(
    tmp_path,
    monkeypatch,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    archive_runtime = Mock()
    archive_runtime.playable_members.return_value = [
        "Variant Game (U) [!].nes",
    ]

    details = GameDetails(
        archive_runtime=archive_runtime,
    )
    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        Mock(
            side_effect=AssertionError(
                "single-member archive must not show selector"
            )
        ),
    )

    selected = details._select_archive_member(
        str(archive)
    )

    assert selected == "Variant Game (U) [!].nes"
    archive_runtime.preferred_member.assert_not_called()


def test_multi_member_archive_preselects_preferred_variant(
    tmp_path,
    monkeypatch,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    members = [
        "Variant Game (J).nes",
        "Variant Game (U) [!].nes",
        "Variant Game (U) [b1].nes",
    ]

    archive_runtime = Mock()
    archive_runtime.playable_members.return_value = members
    archive_runtime.preferred_from_members.return_value = (
        "Variant Game (U) [!].nes"
    )

    details = GameDetails(
        archive_runtime=archive_runtime,
    )
    dialog = Mock(
        return_value=(
            "Variant Game (J) — Japan",
            True,
        )
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        dialog,
    )

    selected = details._select_archive_member(
        str(archive)
    )

    assert selected == "Variant Game (J).nes"

    args = dialog.call_args.args

    assert args[1] == "Select Game Version"
    assert args[2] == "Choose the version to launch:"
    assert args[3] == [
        "Variant Game (J) — Japan",
        (
            "Variant Game (U) [!] — "
            "Recommended • USA • Verified"
        ),
        (
            "Variant Game (U) [b1] — "
            "USA • Bad Dump"
        ),
    ]
    assert args[4] == 1
    assert args[5] is False


def test_multi_member_archive_cancel_aborts_selection(
    tmp_path,
    monkeypatch,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    archive_runtime = Mock()
    archive_runtime.playable_members.return_value = [
        "Variant Game (U) [!].nes",
        "Variant Game (J).nes",
    ]
    archive_runtime.preferred_from_members.return_value = (
        "Variant Game (U) [!].nes"
    )

    details = GameDetails(
        archive_runtime=archive_runtime,
    )
    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        Mock(
            return_value=(
                "Variant Game (U) [!].nes",
                False,
            )
        ),
    )

    assert (
        details._select_archive_member(
            str(archive)
        )
        is None
    )


def test_cancelled_archive_selector_does_not_start_lifecycle(
    tmp_path,
    monkeypatch,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    archive_runtime = Mock()
    archive_runtime.playable_members.return_value = [
        "Variant Game (U) [!].nes",
        "Variant Game (J).nes",
    ]
    archive_runtime.preferred_from_members.return_value = (
        "Variant Game (U) [!].nes"
    )

    lifecycle = Mock()
    launcher = Mock()

    details = GameDetails(
        archive_runtime=archive_runtime,
        process_lifecycle=lifecycle,
        launcher=launcher,
    )
    details.current_game = _game(
        str(archive)
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        Mock(
            return_value=(
                "Variant Game (U) [!].nes",
                False,
            )
        ),
    )

    details.launch_game()

    lifecycle.launch_requested.assert_not_called()
    lifecycle.launch_failed.assert_not_called()
    lifecycle.launch_result.assert_not_called()
    launcher.launch.assert_not_called()


def test_selected_archive_variant_reaches_launch_profile(
    tmp_path,
    monkeypatch,
):
    archive = tmp_path / "Variant Game.7z"
    archive.write_bytes(b"archive")

    archive_runtime = Mock()
    archive_runtime.playable_members.return_value = [
        "Variant Game (U) [!].nes",
        "Variant Game (J).nes",
    ]
    archive_runtime.preferred_from_members.return_value = (
        "Variant Game (U) [!].nes"
    )

    runtime_rom = (
        tmp_path
        / "runtime"
        / "Variant Game (J).nes"
    )
    runtime_rom.parent.mkdir()
    runtime_rom.write_bytes(
        b"RETROVAULT-JAPAN-VARIANT"
    )

    archive_runtime.resolve.return_value = str(
        runtime_rom
    )

    launcher = Mock()
    launcher.launch.return_value = {
        "success": True,
        "command": [],
    }

    played = Mock()
    details = GameDetails(
        played_handler=played,
        archive_runtime=archive_runtime,
        launcher=launcher,
    )
    details.current_game = _game(
        str(archive)
    )

    details.current_game.local_file_id = "local-file:container"

    monkeypatch.setattr(
        details.core_resolver,
        "resolve",
        _core_resolution_mock(lambda _core: "/cores/fceumm_libretro.so"),
    )

    class ReadyValidator:
        def __init__(self, *_args, **_kwargs):
            pass

        def validate(self, _rom):
            return {
                "retroarch": True,
                "core": True,
                "rom": True,
                "ready": True,
            }

    monkeypatch.setattr(
        "controllers.game_launch_controller.LaunchValidator",
        ReadyValidator,
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        Mock(
            return_value=(
                "Variant Game (J) — Japan",
                True,
            )
        ),
    )

    details.launch_game()

    launcher.launch.assert_called_once()

    profile = launcher.launch.call_args.args[0]

    assert profile.rom == str(
        runtime_rom
    )

    archive_runtime.resolve.assert_called_once_with(
        str(archive),
        member="Variant Game (J).nes",
    )
    assert profile.archive_member == ""
    assert profile.core == "/cores/fceumm_libretro.so"

    played.assert_called_once()
    recorded = played.call_args.args[0]
    assert recorded.rom == str(archive)
    assert recorded.local_file_id == "local-file:container"
    assert recorded.rom != str(runtime_rom)


def test_non_archive_launch_profile_has_no_archive_member(
    tmp_path,
    monkeypatch,
):
    rom = tmp_path / "Normal Game.nes"
    rom.write_bytes(b"rom")

    archive_runtime = Mock()
    launcher = Mock()
    launcher.launch.return_value = {
        "success": True,
        "command": [],
    }

    details = GameDetails(
        archive_runtime=archive_runtime,
        launcher=launcher,
    )
    details.current_game = _game(
        str(rom)
    )

    monkeypatch.setattr(
        details.core_resolver,
        "resolve",
        _core_resolution_mock(lambda _core: "/cores/fceumm_libretro.so"),
    )

    class ReadyValidator:
        def __init__(self, *_args, **_kwargs):
            pass

        def validate(self, _rom):
            return {
                "retroarch": True,
                "core": True,
                "rom": True,
                "ready": True,
            }

    monkeypatch.setattr(
        "controllers.game_launch_controller.LaunchValidator",
        ReadyValidator,
    )

    details.launch_game()

    archive_runtime.playable_members.assert_not_called()

    profile = launcher.launch.call_args.args[0]

    assert profile.archive_member == ""


def test_multi_member_selector_does_not_reinspect_archive(
    monkeypatch,
):
    members = [
        "Variant Game (J).nes",
        "Variant Game (U) [!].nes",
        "Variant Game (U) [b1].nes",
    ]

    runtime = Mock()
    runtime.playable_members.return_value = members
    runtime.preferred_from_members.return_value = (
        "Variant Game (U) [!].nes"
    )

    details = GameDetails(
        archive_runtime=runtime,
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        Mock(
            return_value=(
                "Variant Game (J) — Japan",
                True,
            )
        ),
    )

    selected = details._select_archive_member(
        "/library/Variant Game.7z"
    )

    assert selected == "Variant Game (J).nes"

    runtime.playable_members.assert_called_once_with(
        "/library/Variant Game.7z"
    )

    runtime.preferred_from_members.assert_called_once_with(
        "/library/Variant Game.7z",
        members,
    )

    runtime.preferred_member.assert_not_called()


def test_archive_inspection_failure_does_not_start_launch(
    monkeypatch,
):
    runtime = Mock()
    runtime.playable_members.side_effect = OSError(
        "archive inspection failed"
    )

    lifecycle = Mock()
    launcher = Mock()

    details = GameDetails(
        archive_runtime=runtime,
        process_lifecycle=lifecycle,
        launcher=launcher,
    )

    details.current_game = Mock(
        rom="/library/Broken Archive.7z",
        rvdb_platform_id="platform.nintendo.nes",
        variants=[],
    )

    details.launch_game()

    lifecycle.launch_requested.assert_not_called()
    launcher.launch.assert_not_called()


def test_archive_selector_value_error_does_not_start_launch(
    monkeypatch,
):
    runtime = Mock()
    runtime.playable_members.side_effect = ValueError(
        "invalid archive member"
    )

    lifecycle = Mock()
    launcher = Mock()

    details = GameDetails(
        archive_runtime=runtime,
        process_lifecycle=lifecycle,
        launcher=launcher,
    )

    details.current_game = Mock(
        rom="/library/Unsafe Archive.7z",
        rvdb_platform_id="platform.nintendo.nes",
        variants=[],
    )

    details.launch_game()

    lifecycle.launch_requested.assert_not_called()
    launcher.launch.assert_not_called()


def test_cancelled_variant_selector_does_not_start_launch(
    monkeypatch,
):
    members = [
        "Variant Game (J).nes",
        "Variant Game (U) [!].nes",
    ]

    runtime = Mock()
    runtime.playable_members.return_value = members
    runtime.preferred_from_members.return_value = (
        "Variant Game (U) [!].nes"
    )

    lifecycle = Mock()
    launcher = Mock()

    details = GameDetails(
        archive_runtime=runtime,
        process_lifecycle=lifecycle,
        launcher=launcher,
    )

    details.current_game = Mock(
        rom="/library/Variant Game.7z",
        rvdb_platform_id="platform.nintendo.nes",
        variants=[],
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        Mock(
            return_value=(
                "",
                False,
            )
        ),
    )

    details.launch_game()

    lifecycle.launch_requested.assert_not_called()
    launcher.launch.assert_not_called()


def test_zero_playable_members_preserves_runtime_launch_path(
    monkeypatch,
):
    runtime = Mock()
    runtime.playable_members.return_value = []

    lifecycle = Mock()
    launcher = Mock()
    launcher.launch.return_value = {
        "success": False,
        "command": [],
    }

    details = GameDetails(
        archive_runtime=runtime,
        process_lifecycle=lifecycle,
        launcher=launcher,
    )

    details.current_game = Mock(
        name="Empty Archive",
        rom="/library/Empty Archive.7z",
        core="fceumm",
        rvdb_platform_id="platform.nintendo.nes",
        variants=[],
    )

    monkeypatch.setattr(
        details.core_resolver,
        "resolve",
        _core_resolution_mock(Mock(
            return_value="/cores/fceumm_libretro.so"
        )),
    )

    class ReadyValidator:
        def __init__(self, *_args, **_kwargs):
            pass

        def validate(self, _rom):
            return {
                "retroarch": True,
                "core": True,
                "rom": True,
                "ready": True,
            }

    monkeypatch.setattr(
        "controllers.game_launch_controller.LaunchValidator",
        ReadyValidator,
    )

    details.launch_game()

    runtime.playable_members.assert_called_once_with(
        "/library/Empty Archive.7z"
    )

    lifecycle.launch_requested.assert_called_once_with(
        "platform.nintendo.nes"
    )

    launcher.launch.assert_called_once()

    profile = launcher.launch.call_args.args[0]

    assert profile.archive_member == ""
    assert profile.rom == "/library/Empty Archive.7z"


def test_duplicate_display_labels_remain_individually_selectable(
    monkeypatch,
):
    members = [
        "set-a/Variant Game (U) [!].nes",
        "set-b/Variant Game (U) [!].nes",
    ]

    runtime = Mock()
    runtime.playable_members.return_value = members
    runtime.preferred_from_members.return_value = ""

    details = GameDetails(
        archive_runtime=runtime,
    )

    dialog = Mock(
        return_value=(
            (
                "Variant Game (U) [!] — "
                "USA • Verified [Variant 2]"
            ),
            True,
        )
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        dialog,
    )

    selected = details._select_archive_member(
        "/library/Variant Game.7z"
    )

    assert selected == members[1]

    args = dialog.call_args.args

    assert args[3] == [
        (
            "Variant Game (U) [!] — "
            "USA • Verified"
        ),
        (
            "Variant Game (U) [!] — "
            "USA • Verified [Variant 2]"
        ),
    ]

    assert len(args[3]) == len(
        set(args[3])
    )


def test_identical_nonpreferred_labels_receive_unique_suffix(
    monkeypatch,
):
    members = [
        "preferred/Variant Game (J) [!].nes",
        "set-a/Variant Game (U) [b1].nes",
        "set-b/Variant Game (U) [b1].nes",
    ]

    runtime = Mock()
    runtime.playable_members.return_value = members
    runtime.preferred_from_members.return_value = members[0]

    details = GameDetails(
        archive_runtime=runtime,
    )

    dialog = Mock(
        return_value=(
            (
                "Variant Game (U) [b1] — "
                "USA • Bad Dump [Variant 2]"
            ),
            True,
        )
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        dialog,
    )

    selected = details._select_archive_member(
        "/library/Variant Game.7z"
    )

    assert selected == members[2]

    labels = dialog.call_args.args[3]

    assert labels == [
        (
            "Variant Game (J) [!] — "
            "Recommended • Japan • Verified"
        ),
        (
            "Variant Game (U) [b1] — "
            "USA • Bad Dump"
        ),
        (
            "Variant Game (U) [b1] — "
            "USA • Bad Dump [Variant 2]"
        ),
    ]

    assert len(labels) == len(set(labels))


def test_unknown_selector_display_value_is_rejected(
    monkeypatch,
):
    members = [
        "Variant Game (J).nes",
        "Variant Game (U) [!].nes",
    ]

    runtime = Mock()
    runtime.playable_members.return_value = members
    runtime.preferred_from_members.return_value = members[1]

    details = GameDetails(
        archive_runtime=runtime,
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        Mock(
            return_value=(
                "Forged Variant Label",
                True,
            )
        ),
    )

    try:
        details._select_archive_member(
            "/library/Variant Game.7z"
        )
    except ValueError as exc:
        assert (
            "unknown display value"
            in str(exc)
        )
    else:
        raise AssertionError(
            "Unknown selector value was accepted."
        )


def test_unknown_selector_value_aborts_launch_before_lifecycle(
    monkeypatch,
):
    members = [
        "Variant Game (J).nes",
        "Variant Game (U) [!].nes",
    ]

    runtime = Mock()
    runtime.playable_members.return_value = members
    runtime.preferred_from_members.return_value = members[1]

    lifecycle = Mock()
    launcher = Mock()

    details = GameDetails(
        archive_runtime=runtime,
        process_lifecycle=lifecycle,
        launcher=launcher,
    )

    details.current_game = Mock(
        rom="/library/Variant Game.7z",
        rvdb_platform_id="platform.nintendo.nes",
        variants=[],
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        Mock(
            return_value=(
                "Forged Variant Label",
                True,
            )
        ),
    )

    details.launch_game()

    lifecycle.launch_requested.assert_not_called()
    launcher.launch.assert_not_called()


def test_duplicate_label_suffix_maps_to_exact_raw_member(
    monkeypatch,
):
    members = [
        "first/Variant Game (U) [b1].nes",
        "second/Variant Game (U) [b1].nes",
        "third/Variant Game (U) [b1].nes",
    ]

    runtime = Mock()
    runtime.playable_members.return_value = members
    runtime.preferred_from_members.return_value = ""

    details = GameDetails(
        archive_runtime=runtime,
    )

    dialog = Mock(
        return_value=(
            (
                "Variant Game (U) [b1] — "
                "USA • Bad Dump [Variant 3]"
            ),
            True,
        )
    )

    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        dialog,
    )

    selected = details._select_archive_member(
        "/library/Variant Game.7z"
    )

    assert selected == members[2]

    labels = dialog.call_args.args[3]

    assert labels == [
        (
            "Variant Game (U) [b1] — "
            "USA • Bad Dump"
        ),
        (
            "Variant Game (U) [b1] — "
            "USA • Bad Dump [Variant 2]"
        ),
        (
            "Variant Game (U) [b1] — "
            "USA • Bad Dump [Variant 3]"
        ),
    ]

    assert len(labels) == len(set(labels))


def test_archive_inspection_failure_is_reported_to_user(
    monkeypatch,
):
    from unittest.mock import Mock

    from PyQt6.QtWidgets import QMessageBox

    from services.library.models import Game
    from ui.library.details.game_details import (
        GameDetails,
    )

    runtime = Mock()
    runtime.playable_members.side_effect = OSError(
        "archive inspection failed"
    )

    lifecycle = Mock()
    launcher = Mock()

    warnings = []

    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda parent, title, message: (
            warnings.append(
                (
                    parent,
                    title,
                    message,
                )
            )
        ),
    )

    details = GameDetails(
        archive_runtime=runtime,
        process_lifecycle=lifecycle,
        launcher=launcher,
    )

    details.current_game = Game(
        name="Archive Failure",
        platform="NES",
        year="",
        genre="",
        core="fceumm",
        rom="/library/Archive Failure.7z",
        source="",
        artwork="",
    )

    details.launch_game()

    assert len(warnings) == 1

    parent, title, message = warnings[0]

    assert parent is details
    assert title == "Archive Inspection Failed"

    assert (
        "RetroVault could not inspect "
        "the archive variants."
        in message
    )

    assert (
        "archive inspection failed"
        in message
    )

    assert details.launch_status.text() == (
        "Unable to inspect archive variants: "
        "archive inspection failed"
    )

    lifecycle.launch_requested.assert_not_called()
    lifecycle.launch_failed.assert_not_called()
    lifecycle.launch_result.assert_not_called()
    launcher.launch.assert_not_called()


@pytest.mark.parametrize("success", [True, False])
def test_selected_physical_edition_is_recorded_only_after_success(tmp_path, monkeypatch, success):
    from services.library.canonicalization import LibraryCanonicalizer
    usa, japan = tmp_path / "Example (USA).nes", tmp_path / "Example (Japan).nes"
    usa.write_bytes(b"USA")
    japan.write_bytes(b"Japan")
    games = [_game(str(usa)), _game(str(japan))]
    games[0].local_file_id = "local-file:usa"
    games[1].local_file_id = "local-file:japan"
    family = LibraryCanonicalizer().canonicalize(games)[0]
    selected = next(v for v in family.variants if v["rom"] == str(japan))
    played, launcher = Mock(), Mock()
    launcher.launch.return_value = {"success": success, "command": [], "error": "failed"}
    details = GameDetails(launcher=launcher, played_handler=played)
    details.current_game = family
    monkeypatch.setattr(details, "_select_game_edition", lambda: selected)
    monkeypatch.setattr(details.core_resolver, "resolve", _core_resolution_mock(lambda core: "/cores/fceumm.so"))
    validator = Mock()
    validator.return_value.validate.return_value = {"retroarch": True, "core": True, "rom": True, "ready": True}
    monkeypatch.setattr("controllers.game_launch_controller.LaunchValidator", validator)
    details.launch_game()
    assert launcher.launch.call_args.args[0].rom == str(japan)
    if success:
        played.assert_called_once()
        recorded = played.call_args.args[0]
        assert recorded.local_file_id == "local-file:japan"
        assert recorded.rom == str(japan)
    else:
        played.assert_not_called()
    assert family.local_file_id == "local-file:usa"
    assert family.rom == str(usa)


def _core_resolution_mock(callback):
    """Keep UI sequencing tests independent of installed host binaries."""
    from unittest.mock import Mock
    from services.retroarch.core_resolver import CoreResolution
    def resolve(name, **kwargs):
        path = callback(name)
        return CoreResolution("resolved" if path else "missing", path=path,
                              message="Required core is missing: " + str(name))
    return Mock(side_effect=resolve)
