from contextlib import ExitStack
import fcntl
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from services import file_guard as guard

from .visual_catalog import (
    VisualAsset,
    VisualAssetSource,
    VisualAssetType,
)


@dataclass(frozen=True)
class NativeVisualDeployment:
    """
    Deterministic deployment plan for one native RVV visual.

    The catalog-relative descriptor is authoritative for both
    repository source identity and configured runtime identity.
    """

    asset_id: str
    relative_descriptor: Path
    source_descriptor: Path
    source_files: tuple[Path, ...]
    overlay_root: Path
    destination_directory: Path
    destination_descriptor: Path

    @property
    def portable_reference(self):
        return (
            "retro-vault://overlays/"
            + self.relative_descriptor.as_posix()
        )


class NativeVisualDeploymentService:
    """
    Deploy explicitly cataloged RVV-native overlay packages.

    Deployment is independent from:

      - presentation assignment
      - recommendation precedence
      - generic overlay discovery
      - generic asset organization
      - RetroArch launch behavior

    Package replacement is transactional at the directory level.
    """

    PORTABLE_PREFIX = "retro-vault://overlays/"

    def __init__(
        self,
        *,
        repository_root,
        overlay_root,
    ):
        self.repository_root = Path(
            repository_root
        ).expanduser().resolve()

        self.overlay_root = Path(
            overlay_root
        ).expanduser().resolve()

    @staticmethod
    def _require_native_overlay(
        asset,
    ):
        if not isinstance(
            asset,
            VisualAsset,
        ):
            raise TypeError(
                "Native RVV deployment requires "
                "a VisualAsset."
            )

        if (
            asset.source
            is not VisualAssetSource.RVV_NATIVE
        ):
            raise ValueError(
                "Only RVV-native visual assets "
                "may use native deployment."
            )

        if (
            asset.asset_type
            is not VisualAssetType.OVERLAY
        ):
            raise ValueError(
                "Native RVV deployment currently "
                "supports overlay assets only."
            )

        if not asset.reference.startswith(
            NativeVisualDeploymentService.PORTABLE_PREFIX
        ):
            raise ValueError(
                "Native RVV overlay must use a "
                "portable overlay reference."
            )

    @staticmethod
    def _safe_relative_path(
        value,
    ):
        path = Path(value)

        if path.is_absolute():
            raise ValueError(
                "Native RVV deployment path "
                "must be relative."
            )

        if not path.parts:
            raise ValueError(
                "Native RVV deployment path "
                "must not be empty."
            )

        if any(
            part in ("", ".", "..")
            for part in path.parts
        ):
            raise ValueError(
                "Native RVV deployment path "
                "contains unsafe components."
            )

        return path

    @staticmethod
    def _assert_within(
        path,
        root,
        *,
        message,
    ):
        try:
            path.relative_to(
                root
            )
        except ValueError as exc:
            raise ValueError(
                message
            ) from exc

    def _destination_relative_descriptor(
        self,
        asset,
    ):
        relative = asset.reference[
            len(self.PORTABLE_PREFIX):
        ]

        return self._safe_relative_path(
            relative
        )

    def _source_descriptor(
        self,
        relative_descriptor,
    ):
        source = (
            self.repository_root
            / relative_descriptor
        ).resolve()

        package_root = (
            self.repository_root
            / "retrovault"
        ).resolve()

        self._assert_within(
            source,
            package_root,
            message=(
                "Native RVV source escaped "
                "the repository package root."
            ),
        )

        if not source.is_file():
            raise ValueError(
                "Native RVV source descriptor "
                f"does not exist: {source}"
            )

        return source

    @staticmethod
    def _overlay_image_reference(
        descriptor,
    ):
        image_reference = None

        for raw_line in guard.read(descriptor, single=False).decode("utf-8").splitlines():
            line = raw_line.strip()

            if not line.startswith(
                "overlay0_overlay"
            ):
                continue

            key, separator, value = (
                line.partition("=")
            )

            if (
                not separator
                or key.strip() != "overlay0_overlay"
            ):
                continue

            value = value.strip()

            if (
                len(value) >= 2
                and value[0] == '"'
                and value[-1] == '"'
            ):
                value = value[1:-1]

            image_reference = value
            break

        if not image_reference:
            raise ValueError(
                "Native RVV overlay descriptor "
                "does not define overlay0_overlay."
            )

        return (
            NativeVisualDeploymentService
            ._safe_relative_path(
                image_reference
            )
        )

    def plan(
        self,
        asset,
    ):
        self._require_native_overlay(
            asset
        )

        relative_descriptor = (
            self._destination_relative_descriptor(
                asset
            )
        )

        source_descriptor = (
            self._source_descriptor(
                relative_descriptor
            )
        )

        image_relative = (
            self._overlay_image_reference(
                source_descriptor
            )
        )

        source_package = (
            source_descriptor.parent.resolve()
        )

        source_image = (
            source_package
            / image_relative
        ).resolve()

        self._assert_within(
            source_image,
            source_package,
            message=(
                "Native RVV overlay image escaped "
                "its production package."
            ),
        )

        if not source_image.is_file():
            raise ValueError(
                "Native RVV production image "
                f"does not exist: {source_image}"
            )

        runtime_descriptor = (
            source_descriptor
            .with_suffix(".runtime.cfg")
        )

        shader_descriptor = (
            source_descriptor
            .with_suffix(".shader.cfg")
        )

        production_manifest = (
            source_descriptor
            .with_suffix(".production.json")
        )

        source_files = [
            source_descriptor,
            source_image,
        ]

        if runtime_descriptor.exists():
            if not runtime_descriptor.is_file():
                raise ValueError(
                    "Native RVV runtime descriptor "
                    "must be a regular file."
                )

            self._assert_within(
                runtime_descriptor.resolve(),
                source_package,
                message=(
                    "Native RVV runtime descriptor "
                    "escaped its production package."
                ),
            )

            source_files.append(
                runtime_descriptor
            )

        if shader_descriptor.exists():
            if not shader_descriptor.is_file():
                raise ValueError(
                    "Native RVV shader descriptor "
                    "must be a regular file."
                )

            self._assert_within(
                shader_descriptor.resolve(),
                source_package,
                message=(
                    "Native RVV shader descriptor "
                    "escaped its production package."
                ),
            )

            source_files.append(
                shader_descriptor
            )

        if production_manifest.exists():
            if not production_manifest.is_file():
                raise ValueError(
                    "Native RVV production manifest "
                    "must be a regular file."
                )

            self._assert_within(
                production_manifest.resolve(),
                source_package,
                message=(
                    "Native RVV production manifest "
                    "escaped its production package."
                ),
            )

            source_files.append(
                production_manifest
            )

        destination_descriptor = (
            self.overlay_root
            / relative_descriptor
        ).resolve()

        self._assert_within(
            destination_descriptor,
            self.overlay_root,
            message=(
                "Native RVV destination escaped "
                "the configured overlay root."
            ),
        )

        return NativeVisualDeployment(
            asset_id=asset.id,
            relative_descriptor=(
                relative_descriptor
            ),
            source_descriptor=(
                source_descriptor
            ),
            source_files=tuple(
                source_files
            ),
            overlay_root=(
                self.overlay_root
            ),
            destination_directory=(
                destination_descriptor.parent
            ),
            destination_descriptor=(
                destination_descriptor
            ),
        )

    def deploy(self, asset):
        plan = self.plan(asset)
        destination = plan.destination_directory
        relative = plan.relative_descriptor
        if (len(relative.parts) < 3 or relative.parts[0] != "retrovault"
                or destination == plan.source_descriptor.parent
                or plan.destination_descriptor != self.overlay_root / relative
                or plan.source_descriptor != self.repository_root / relative):
            raise ValueError("Expected a dedicated, unredirected RVV package")
        name = destination.name
        staging = f".{name}.retrovault-staging"
        backup = f".{name}.retrovault-backup"
        with guard.directory(destination.parent, create=True, lock=fcntl.LOCK_EX) as parent, ExitStack() as pins:
            if parent.info(staging) is not None:
                raise ValueError(f"Native RVV staging directory already exists: {staging}")
            if parent.info(backup) is not None:
                raise ValueError(f"Native RVV backup directory already exists: {backup}")

            expected = parent.info(name)
            if expected is not None:
                prior = pins.enter_context(parent.child(name))
                parent.verify(name, expected)
                previous = guard.scan(prior.fd)
            files = {source.name: guard.read(source, single=False) for source in plan.source_files}
            if len(files) != len(plan.source_files):
                raise ValueError("Conflicting overlay filenames")

            def sources():
                parent.check()
                parent.verify(backup, None)
                if self.plan(asset) != plan or any(
                        guard.read(source, single=False) != files[source.name] for source in plan.source_files):
                    raise guard.Changed("Overlay package changed during installation")

            stage = pins.enter_context(parent.child(staging, create=True, exclusive=True))
            # A partially populated or substituted directory needs inspection.
            written = guard.populate(stage, files)
            owned = True
            try:
                sources()
                if expected is not None:
                    guard.verify_tree(prior.fd, previous)
                guard.verify_tree(stage.fd, written)
                parent.verify(staging, written["."])
                parent.verify(name, expected)
                operation = guard.NOREPLACE if expected is None else guard.EXCHANGE
                guard.rename(parent.fd, staging, parent.fd, name, operation)
                owned = False

                def verify_visible():
                    parent.check()
                    guard.require(name, written["."], parent.info(name), moved=True)
                    guard.verify_tree(stage.fd, written, moved=True)

                displaced = parent.info(staging)
                try:
                    sources()
                    verify_visible()
                    guard.require(staging, expected, displaced, moved=True)
                    if expected is not None:
                        guard.verify_tree(prior.fd, previous, moved=True)
                    os.fsync(parent.fd)
                except BaseException as primary:
                    try:
                        # Only reverse our own exchange. Never overwrite a third writer.
                        verify_visible()
                        parent.verify(staging, displaced)
                        guard.rename(parent.fd, name, parent.fd, staging, operation)
                        guard.require(name, displaced, parent.info(name), moved=True)
                        guard.verify_tree(stage.fd, written, moved=True)
                        written["."] = os.fstat(stage.fd)
                        owned = True
                        os.fsync(parent.fd)
                    except (OSError, ValueError) as rollback:
                        raise guard.PublicationUncertain(
                            f"Check {destination} and {staging}. Rollback failed: {rollback}"
                        ) from primary
                    raise
            except BaseException as primary:
                if owned:
                    try:
                        guard.remove_tree(parent, staging, written)
                    except (OSError, ValueError) as cleanup:
                        primary.add_note(f"Inspect {staging}. Cleanup failed: {cleanup}")
                raise

            if expected is not None:
                previous["."] = displaced
                try:
                    verify_visible()
                    if previous.keys() - files.keys() - {"."}:
                        # Retire stale extras from the active package without erasing user files.
                        retired = f".{name}.retrovault-preserved-{secrets.token_hex(12)}"
                        parent.verify(staging, displaced)
                        guard.rename(parent.fd, staging, parent.fd, retired, guard.NOREPLACE)
                        guard.require(retired, displaced, parent.info(retired), moved=True)
                        os.fsync(parent.fd)
                    else:
                        guard.remove_tree(parent, staging, previous, check=verify_visible)
                    verify_visible()
                except (OSError, ValueError) as cleanup:
                    raise guard.PublicationUncertain(
                        f"Overlay installed. Check the previous package in {parent.path}: {cleanup}"
                    ) from cleanup
        return plan
