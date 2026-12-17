from contextlib import ExitStack
import fcntl
import os
import re
from dataclasses import dataclass
from pathlib import Path

from services import file_guard as guard

from .visual_catalog import (
    VisualAsset,
    VisualAssetSource,
    VisualAssetType,
)


_PRESET_EXTENSIONS = {
    ".cgp",
    ".glslp",
    ".slangp",
}

_SHADER_EXTENSIONS = {
    ".cg",
    ".glsl",
    ".slang",
}

_DEPENDENCY_EXTENSIONS = (
    _PRESET_EXTENSIONS
    | _SHADER_EXTENSIONS
)

_SHADER_ASSIGNMENT_REFERENCE = re.compile(
    r"""^\s*shader\d+\s*=\s*["']([^"']+)["']\s*$""",
    flags=(
        re.MULTILINE
        | re.IGNORECASE
    ),
)

_REFERENCE_DIRECTIVE = re.compile(
    r"""^\s*#reference\s+(?:"([^"]+)"|'([^']+)'|(\S+))\s*$""",
    flags=(
        re.MULTILINE
        | re.IGNORECASE
    ),
)


@dataclass(frozen=True)
class NativeShaderDeployment:
    """
    Deterministic deployment plan for one RVV-native shader preset.

    relative_preset is rooted beneath RetroVault's portable shader
    namespace. source_files and relative_files preserve dependency
    topology exactly when copied into the configured RetroArch shader
    root.
    """

    asset_id: str
    relative_preset: Path
    source_preset: Path
    source_files: tuple[Path, ...]
    relative_files: tuple[Path, ...]
    shader_root: Path
    destination_preset: Path

    @property
    def assignment_reference(self):
        """Installed reference; portable_reference remains the package-source locator."""
        return "retro-vault://shaders/retrovault/" + self.relative_preset.as_posix()

    @property
    def portable_reference(self):
        return (
            "retro-vault://shaders/"
            + self.relative_preset.as_posix()
        )


class NativeShaderDeploymentService:
    """
    Deploy explicitly cataloged RVV-native shader presets.

    This authority is intentionally separate from native overlay
    deployment. Static shader/preset references are traversed
    recursively and copied while preserving repository-relative
    topology beneath RetroVault's shader package root.

    Deployment does not own presentation assignment, platform policy,
    launch behavior, physical geometry, or per-content decisions.
    """

    PORTABLE_PREFIX = "retro-vault://shaders/"

    def __init__(
        self,
        *,
        repository_root,
        shader_root,
    ):
        self.repository_root = Path(
            repository_root
        ).expanduser().resolve()

        self.shader_root = Path(
            shader_root
        ).expanduser().resolve()

        self.package_root = (
            self.repository_root
            / "retrovault"
        ).resolve()

    @staticmethod
    def _require_native_shader(
        asset,
    ):
        if not isinstance(
            asset,
            VisualAsset,
        ):
            raise TypeError(
                "Native RVV shader deployment "
                "requires a VisualAsset."
            )

        if (
            asset.source
            is not VisualAssetSource.RVV_NATIVE
        ):
            raise ValueError(
                "Only RVV-native shader assets "
                "may use native shader deployment."
            )

        if (
            asset.asset_type
            is not VisualAssetType.SHADER
        ):
            raise ValueError(
                "Native RVV shader deployment "
                "supports shader assets only."
            )

        if not asset.reference.startswith(
            NativeShaderDeploymentService
            .PORTABLE_PREFIX
        ):
            raise ValueError(
                "Native RVV shader must use a "
                "portable shader reference."
            )

    @staticmethod
    def _safe_relative_path(
        value,
    ):
        path = Path(value)

        if path.is_absolute():
            raise ValueError(
                "Native RVV shader deployment "
                "path must be relative."
            )

        if not path.parts:
            raise ValueError(
                "Native RVV shader deployment "
                "path must not be empty."
            )

        if any(
            part in ("", ".", "..")
            for part in path.parts
        ):
            raise ValueError(
                "Native RVV shader deployment "
                "path contains unsafe components."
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
            path.relative_to(root)
        except ValueError as exc:
            raise ValueError(
                message
            ) from exc

    def _relative_preset(
        self,
        asset,
    ):
        value = asset.reference[
            len(self.PORTABLE_PREFIX):
        ]

        relative = self._safe_relative_path(
            value
        )

        if (
            relative.suffix.casefold()
            not in _PRESET_EXTENSIONS
        ):
            raise ValueError(
                "Native RVV shader reference "
                "must identify a supported preset."
            )

        return relative

    def _source_preset(
        self,
        relative_preset,
    ):
        source = (
            self.package_root
            / relative_preset
        ).resolve()

        self._assert_within(
            source,
            self.package_root,
            message=(
                "Native RVV shader source escaped "
                "the repository package root."
            ),
        )

        if not source.is_file():
            raise ValueError(
                "Native RVV shader preset does "
                f"not exist: {source}"
            )

        return source

    @staticmethod
    def _contains_runtime_token(
        reference,
    ):
        start = 0

        while True:
            opening = reference.find(
                "$",
                start,
            )

            if opening < 0:
                return False

            closing = reference.find(
                "$",
                opening + 1,
            )

            if closing < 0:
                return False

            token = reference[
                opening + 1:closing
            ]

            if (
                token
                and all(
                    character.isalnum()
                    or character in "_-"
                    for character in token
                )
            ):
                return True

            start = closing + 1

    @staticmethod
    def _static_references(
        preset,
    ):
        text = guard.read(preset, single=False).decode("utf-8", errors="replace")

        references = []

        for line in text.splitlines():
            stripped = line.strip()

            if not stripped:
                continue

            reference_match = (
                _REFERENCE_DIRECTIVE.match(
                    line
                )
            )

            if reference_match:
                value = next(
                    item
                    for item
                    in reference_match.groups()
                    if item is not None
                )
            else:
                shader_match = (
                    _SHADER_ASSIGNMENT_REFERENCE
                    .match(
                        line
                    )
                )

                if not shader_match:
                    continue

                value = (
                    shader_match.group(1)
                )

            value = value.replace(
                "\\\\",
                "/",
            )

            if (
                NativeShaderDeploymentService
                ._contains_runtime_token(
                    value
                )
            ):
                raise ValueError(
                    "RVV-native shader dependencies "
                    "must be statically resolvable; "
                    f"runtime token found: {value}"
                )

            references.append(
                value
            )

        return tuple(
            references
        )

    def _resolve_dependency(
        self,
        owner,
        reference,
    ):
        reference_path = Path(
            reference
        ).expanduser()

        if reference_path.is_absolute():
            raise ValueError(
                "RVV-native shader dependencies "
                "must use portable relative references."
            )

        if (
            reference_path.suffix.casefold()
            not in _DEPENDENCY_EXTENSIONS
        ):
            raise ValueError(
                "Native RVV shader dependency "
                "uses an unsupported file type."
            )

        candidate = (
            owner.parent
            / reference_path
        ).resolve()

        try:
            candidate.relative_to(
                self.package_root
            )
        except ValueError:
            return self._resolve_external_dependency(
                owner,
                reference_path,
            )

        if not candidate.is_file():
            raise ValueError(
                "Native RVV shader dependency "
                f"does not exist: {candidate}"
            )

        return candidate

    def _resolve_external_dependency(
        self,
        owner,
        reference_path,
    ):
        owner_relative = owner.relative_to(
            self.package_root
        )

        deployed_owner = (
            self.shader_root
            / "retrovault"
            / owner_relative
        ).resolve()

        candidate = (
            deployed_owner.parent
            / reference_path
        ).resolve()

        self._assert_within(
            candidate,
            self.shader_root,
            message=(
                "Native RVV shader external dependency "
                "escaped the configured shader root."
            ),
        )

        if not candidate.is_file():
            raise ValueError(
                "Native RVV shader external dependency "
                f"does not exist: {candidate}"
            )

        return candidate

    def _dependency_closure(
        self,
        source_preset,
    ):
        pending = [
            source_preset
        ]

        discovered = {}

        while pending:
            current = pending.pop()

            relative = current.relative_to(
                self.package_root
            )

            if relative in discovered:
                continue

            discovered[
                relative
            ] = current

            if (
                current.suffix.casefold()
                not in _PRESET_EXTENSIONS
            ):
                continue

            for reference in self._static_references(
                current
            ):
                dependency = (
                    self._resolve_dependency(
                        current,
                        reference,
                    )
                )

                try:
                    dependency_relative = (
                        dependency.relative_to(
                            self.package_root
                        )
                    )
                except ValueError:
                    # Installed third-party shader dependencies are
                    # validated beneath the configured shader root,
                    # but remain externally owned and are not copied.
                    continue

                if (
                    dependency_relative
                    not in discovered
                ):
                    pending.append(
                        dependency
                    )

        ordered = tuple(
            sorted(
                discovered.items(),
                key=lambda item: (
                    item[0].as_posix().casefold()
                ),
            )
        )

        return (
            tuple(
                source
                for _, source in ordered
            ),
            tuple(
                relative
                for relative, _ in ordered
            ),
        )

    def plan(
        self,
        asset,
    ):
        self._require_native_shader(
            asset
        )

        relative_preset = (
            self._relative_preset(
                asset
            )
        )

        source_preset = (
            self._source_preset(
                relative_preset
            )
        )

        (
            source_files,
            relative_files,
        ) = self._dependency_closure(
            source_preset
        )

        destination_preset = (
            self.shader_root
            / "retrovault"
            / relative_preset
        ).resolve()

        self._assert_within(
            destination_preset,
            self.shader_root,
            message=(
                "Native RVV shader destination "
                "escaped the configured shader root."
            ),
        )

        return NativeShaderDeployment(
            asset_id=asset.id,
            relative_preset=relative_preset,
            source_preset=source_preset,
            source_files=source_files,
            relative_files=relative_files,
            shader_root=self.shader_root,
            destination_preset=destination_preset,
        )

    def deploy(self, asset):
        plan = self.plan(asset)
        token = asset.id.replace("/", "_")
        staging = ".retrovault-shader-staging-" + token
        backup = ".retrovault-shader-backup-" + token
        root = self.shader_root / "retrovault"
        if plan.destination_preset != root / plan.relative_preset or root == self.package_root:
            raise ValueError("Expected an unredirected shader destination")

        with guard.directory(self.shader_root.parent, create=True, lock=fcntl.LOCK_EX) as parent, ExitStack() as held:
            for name in (staging, backup):
                if parent.info(name) is not None:
                    raise guard.Changed(f"Inspect the existing shader installation folder: {parent.path / name}")

            # Reserve only the listed dependencies. Other shader packages may
            # be very large and never belong to this installer.
            targets = {}
            prior = {}
            original = {}
            payloads = {}
            installed = {}
            for relative, source in zip(plan.relative_files, plan.source_files, strict=True):
                destination = root / relative
                folder = held.enter_context(guard.directory(destination.parent, create=True))
                targets[relative] = folder
                entry = prior[relative] = folder.info(relative.name)
                if entry is not None:
                    original[relative.as_posix()] = folder.read(relative.name, expected=entry)
                payloads[relative] = guard.read(source, single=False)

            # Retain previous bytes through the last dependency and any rollback.
            recovery = held.enter_context(parent.child(backup, create=True, exclusive=True))
            inventory = guard.populate(recovery, original)

            def check(*, changing=None):
                parent.check()
                parent.verify(staging, None)
                recovery.check()
                guard.verify_tree(recovery.fd, inventory)
                for path, target in targets.items():
                    target.check()
                    if path != changing:
                        target.verify(path.name, installed.get(path, prior[path]))
                if self.plan(asset) != plan or any(
                    guard.read(source, single=False) != payloads[path]
                    for path, source in zip(plan.relative_files, plan.source_files, strict=True)
                ):
                    raise guard.Changed("Shader dependencies changed during installation")

            try:
                check()
                for path, data in payloads.items():
                    if original.get(path.as_posix()) == data:
                        continue
                    installed[path] = targets[path].write(
                        path.name, data, expected=prior[path],
                        check=lambda path=path: check(changing=path),
                        prefix=".retrovault-shader-staging-",
                    )
                check()
            except BaseException as primary:
                problems = []
                for path, published in reversed(installed.items()):
                    target = targets[path]
                    try:
                        target.check()
                        if prior[path] is None:
                            with guard.detached(target.fd, path.name, published) as (temp, current):
                                target.verify(temp, current)
                                os.unlink(temp, dir_fd=target.fd)
                                os.fsync(target.fd)
                        else:
                            target.write(path.name, original[path.as_posix()], expected=published,
                                         mode=prior[path].st_mode & 0o777)
                    except (OSError, ValueError) as cleanup:
                        problems.append(f"{path}: {cleanup}")
                if problems or isinstance(primary, guard.PublicationUncertain):
                    raise guard.PublicationUncertain(
                        f"Inspect {recovery.path}. Incomplete shader rollback: {problems}"
                    ) from primary
                try:
                    guard.remove_tree(parent, backup, inventory)
                except (OSError, ValueError) as cleanup:
                    primary.add_note(f"Inspect {recovery.path}. Cleanup failed: {cleanup}")
                raise
            try:
                guard.remove_tree(parent, backup, inventory)
            except (OSError, ValueError) as cleanup:
                raise guard.PublicationUncertain(
                    f"Shader installed. Inspect {recovery.path}: {cleanup}"
                ) from cleanup
        return plan
