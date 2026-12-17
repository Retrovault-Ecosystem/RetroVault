from contextlib import ExitStack
import errno
import fcntl
import os
import secrets
import stat
from pathlib import Path

from services import file_guard as guard

from .models import (
    AssetRevision,
    AssetExecutionResult,
    AssetLayoutMove,
    AssetLayoutPlan,
    AssetLayoutResult,
    AssetMove,
    AssetPackagePlan,
    AssetPackageResult,
    AssetPlan,
)


OVERLAY_IMAGE_EXTENSIONS = {
    ".jpeg",
    ".jpg",
    ".png",
    ".webp",
}

SHADER_EXTENSIONS = {
    ".cg",
    ".cgp",
    ".glsl",
    ".glslp",
    ".slang",
    ".slangp",
}


class AssetOrganizer:
    """Build safe recursive asset move plans."""

    def plan(
        self,
        source_root,
        overlay_directory,
        shader_directory,
    ):
        source = Path(
            source_root
        ).expanduser().resolve(
            strict=False
        )
        overlays = Path(
            overlay_directory
        ).expanduser().resolve(
            strict=False
        )
        shaders = Path(
            shader_directory
        ).expanduser().resolve(
            strict=False
        )

        errors = []

        if not source.is_dir():
            errors.append(
                "Import source is not a readable directory."
            )

            return AssetPlan(
                source_root=source,
                moves=(),
                skipped=(),
                errors=tuple(errors),
            )

        if self._overlaps(
            source,
            overlays,
        ):
            errors.append(
                "Overlay destination overlaps the import source."
            )

        if self._overlaps(
            source,
            shaders,
        ):
            errors.append(
                "Shader destination overlaps the import source."
            )

        if errors:
            return AssetPlan(
                source_root=source,
                moves=(),
                skipped=(),
                errors=tuple(errors),
            )

        files = sorted(
            (
                path
                for path in source.rglob("*")
                if path.is_file() and not path.is_symlink()
            ),
            key=lambda path: (
                str(
                    path.relative_to(source)
                ).casefold()
            ),
        )

        planned = {}
        recognized = set()

        for path in files:
            if path.suffix.casefold() != ".cfg":
                continue

            try:
                descriptor = path.lstat()
                references = self._overlay_references(path)
            except OSError as error:
                errors.append(f"Cannot inspect {path}: {error}")
                continue

            if not references:
                continue

            self._add_move(
                planned,
                errors,
                "overlay",
                path,
                overlays
                / path.relative_to(source),
                descriptor=descriptor,
            )
            recognized.add(path)

            for reference in references:
                image = self._resolve_reference(
                    path,
                    reference,
                )

                try:
                    relative = image.relative_to(
                        source
                    )
                except ValueError:
                    errors.append(
                        "Overlay reference escapes "
                        f"the import source: {image}"
                    )
                    continue

                if (
                    image.suffix.casefold()
                    not in OVERLAY_IMAGE_EXTENSIONS
                ):
                    errors.append(
                        "Overlay reference is not a "
                        f"supported image: {image}"
                    )
                    continue

                if not image.is_file():
                    errors.append(
                        "Overlay image is missing: "
                        f"{image}"
                    )
                    continue

                self._add_move(
                    planned,
                    errors,
                    "overlay",
                    image,
                    overlays / relative,
                )
                recognized.add(image)

        for path in files:
            if (
                path.suffix.casefold()
                not in SHADER_EXTENSIONS
            ):
                continue

            self._add_move(
                planned,
                errors,
                "shader",
                path,
                shaders
                / path.relative_to(source),
            )
            recognized.add(path)

        moves = tuple(
            sorted(
                planned.values(),
                key=lambda move: (
                    move.category,
                    str(
                        move.destination
                    ).casefold(),
                ),
            )
        )

        skipped = tuple(
            path
            for path in files
            if path not in recognized
        )

        return AssetPlan(
            source_root=source,
            moves=moves,
            skipped=skipped,
            errors=tuple(
                dict.fromkeys(
                    errors
                )
            ),
        )

    def plan_mega_bezel_layout(
        self,
        source_directory,
        shader_directory,
    ):
        source_root = Path(
            source_directory
        ).expanduser().resolve(
            strict=False
        )
        shader_root = Path(
            shader_directory
        ).expanduser().resolve(
            strict=False
        )

        if not source_root.is_dir():
            return AssetLayoutPlan(
                source_root=source_root,
                moves=(),
                errors=(
                    "Mega Bezel source is not "
                    "a readable directory.",
                ),
            )

        specifications = (
            (
                "Mega Bezel",
                "Mega_Bezel_V*/Mega_Bezel",
                (
                    shader_root
                    / "shaders_slang"
                    / "bezel"
                    / "Mega_Bezel"
                ),
            ),
            (
                "HSM Mega Bezel Examples",
                (
                    "HSM_Mega_Bezel_Examples_V*/"
                    "HSM_Mega_Bezel_Examples"
                ),
                (
                    shader_root
                    / "Mega_Bezel_Packs"
                    / "HSM_Mega_Bezel_Examples"
                ),
            ),
            (
                "OrionsAngel Console Pack",
                "Orionsangel-Original-Console*",
                (
                    shader_root
                    / "Mega_Bezel_Packs"
                    / (
                        "Orionsangel-"
                        "Original-Console-main"
                    )
                ),
            ),
        )

        moves = []
        errors = []

        for (
            component,
            pattern,
            destination,
        ) in specifications:
            matches = sorted(
                (
                    candidate
                    for candidate in source_root.glob(
                        pattern
                    )
                    if candidate.is_dir()
                ),
                key=lambda candidate: (
                    str(candidate).casefold()
                ),
            )

            if len(matches) != 1:
                errors.append(
                    (
                        f"{component} component "
                        "was not found uniquely."
                    )
                )
                continue

            component_source = matches[0]

            if destination.exists():
                errors.append(
                    (
                        f"{component} destination "
                        "already exists: "
                        f"{destination}"
                    )
                )

            if self._overlaps(
                component_source,
                destination,
            ):
                errors.append(
                    (
                        f"{component} destination "
                        "overlaps its source."
                    )
                )

            revision, files = _package_preview(component_source, destination, component, errors)
            if not files:
                errors.append(f"{component} contains no files.")
            moves.append(
                AssetLayoutMove(
                    component=component, source=component_source, destination=destination,
                    file_count=len(files), total_bytes=sum(files.values()), revision=revision,
                )
            )

        return AssetLayoutPlan(
            source_root=source_root,
            moves=tuple(moves),
            errors=tuple(
                dict.fromkeys(
                    errors
                )
            ),
        )

    def execute_layout(
        self,
        plan,
    ):
        if not isinstance(
            plan,
            AssetLayoutPlan,
        ):
            raise TypeError(
                "Expected an AssetLayoutPlan."
            )

        if not plan.ready:
            raise ValueError(
                "Asset layout plan is not ready."
            )

        _transfer(plan.moves, "Canonical layout", "Layout component")
        return AssetLayoutResult(moves=plan.moves)

    def plan_shader_package(
        self,
        source_directory,
        shader_directory,
    ):
        source = Path(
            source_directory
        ).expanduser().resolve(
            strict=False
        )
        shader_root = Path(
            shader_directory
        ).expanduser().resolve(
            strict=False
        )
        destination = (
            shader_root
            / source.name
        )

        errors = []

        if not source.is_dir():
            errors.append(
                "Shader package source is not "
                "a readable directory."
            )

            return AssetPackagePlan(
                category="shader",
                source=source,
                destination=destination,
                file_count=0,
                total_bytes=0,
                errors=tuple(errors),
            )

        if self._overlaps(
            source,
            destination,
        ):
            errors.append(
                "Shader destination overlaps "
                "the package source."
            )

        if destination.exists():
            errors.append(
                "Shader package destination "
                f"already exists: {destination}"
            )

        revision, files = _package_preview(source, destination, "Shader package", errors)
        presets = [
            path
            for path in files
            if path.suffix.casefold()
            in {
                ".cgp",
                ".glslp",
                ".slangp",
            }
        ]

        if not presets:
            errors.append(
                "Directory contains no supported "
                "shader presets."
            )

        overlay_descriptors = [
            path
            for path in files
            if (
                path.suffix.casefold() == ".cfg"
                and self._overlay_references(path)
            )
        ]

        if overlay_descriptors:
            errors.append(
                "Directory also contains overlay "
                "descriptors and is not a pure "
                "shader package."
            )

        return AssetPackagePlan(
            category="shader", source=source, destination=destination,
            file_count=len(files), total_bytes=sum(files.values()),
            errors=tuple(dict.fromkeys(errors)), revision=revision,
        )

    def execute_package(
        self,
        plan,
    ):
        if not isinstance(
            plan,
            AssetPackagePlan,
        ):
            raise TypeError(
                "Expected an AssetPackagePlan."
            )

        if not plan.ready:
            raise ValueError(
                "Asset package plan is not ready."
            )

        _transfer((plan,), "Shader package", "Package contents")
        return AssetPackageResult(
            category=plan.category,
            source=plan.source,
            destination=plan.destination,
            file_count=plan.file_count,
            total_bytes=plan.total_bytes,
        )

    def execute(
        self,
        plan,
    ):
        if not isinstance(
            plan,
            AssetPlan,
        ):
            raise TypeError(
                "Expected an AssetPlan."
            )

        if not plan.ready:
            raise ValueError(
                "Asset plan is not ready."
            )

        _transfer(plan.moves, "Asset", "Planned source")
        return AssetExecutionResult(moved=plan.moves)

    @staticmethod
    def _overlaps(
        first,
        second,
    ):
        try:
            first.relative_to(second)
            return True
        except ValueError:
            pass

        try:
            second.relative_to(first)
            return True
        except ValueError:
            return False

    @staticmethod
    def _resolve_reference(
        config_path,
        reference,
    ):
        path = Path(
            reference
        ).expanduser()

        if not path.is_absolute():
            path = (
                config_path.parent
                / path
            )

        return path.resolve(
            strict=False
        )

    @staticmethod
    def _overlay_references(
        config_path,
    ):
        try:
            lines = guard.read(config_path).decode("utf-8", errors="replace").splitlines()
        except (OSError, ValueError):
            return ()

        references = []

        for line in lines:
            stripped = line.strip()

            if (
                not stripped
                or stripped.startswith("#")
                or "=" not in stripped
            ):
                continue

            key, value = stripped.split(
                "=",
                1,
            )

            key = key.strip().casefold()

            if not (
                key.startswith("overlay")
                and key.endswith("_overlay")
            ):
                continue

            value = (
                value.strip()
                .strip('"')
                .strip("'")
            )

            if (
                value
                and value not in references
            ):
                references.append(value)

        return tuple(references)

    @staticmethod
    def _add_move(
        planned,
        errors,
        category,
        source,
        destination,
        *,
        descriptor=None,
    ):
        destination = destination.absolute()

        existing = planned.get(
            destination
        )

        if (
            existing is not None
            and existing.source != source
        ):
            errors.append(
                "Multiple files target the same "
                f"destination: {destination}"
            )
            return

        if destination.exists() or destination.is_symlink():
            errors.append(
                "Destination already exists: "
                f"{destination}"
            )
            return

        try:
            revision = _preview(source, destination, tree=False)
            if descriptor is not None:
                guard.require(source.name, descriptor, dict(revision.entries)["."])
        except (OSError, ValueError) as error:
            errors.append(f"Cannot verify {source}: {error}")
            return
        planned[destination] = AssetMove(
            category=category, source=source, destination=destination, revision=revision
        )


def _preview(source, destination, *, tree):
    """Observe the whole move before confirmation, including missing parents."""
    base = destination.parent
    while not base.exists() and not base.is_symlink():
        if base.parent == base:
            raise ValueError("Destination has no local parent")
        base = base.parent
    with guard.directory(base) as ancestor, guard.directory(source.parent) as folder:
        info = folder.info(source.name)
        digest = None
        if tree:
            with folder.child(source.name) as package:
                entries = guard.scan(package.fd)
                package.check()
        else:
            with guard.regular(folder.fd, source.name, expected=info) as (handle, _):
                digest = guard.fingerprint(handle.fileno(), info.st_size)
            entries = {".": info}
        folder.verify(source.name, entries["."])
        folder.check()
        ancestor.check()
        return AssetRevision(source, destination, folder.original, base, ancestor.original,
                             tuple(entries.items()), digest)


def _package_preview(source, destination, label, errors):
    try:
        revision = _preview(source, destination, tree=True)
    except (OSError, ValueError) as error:
        errors.append(f"Cannot verify {label}: {error}")
        return None, {}
    files = {}
    for name, info in revision.entries:
        if stat.S_ISLNK(info.st_mode):
            errors.append(f"{label} contains symbolic links.")
        elif stat.S_ISDIR(info.st_mode):
            continue
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            errors.append(f"{label} contains a special or multiply linked file: {name}")
        else:
            files[source / name] = info.st_size
    return revision, files


def _verify(folder, name, entries, digest, *, moved=False):
    folder.check()
    root = entries["."]
    current = folder.info(name)
    guard.require(name, root, current, moved=moved)
    if stat.S_ISDIR(root.st_mode):
        with folder.child(name) as package:
            guard.verify_tree(package.fd, entries, moved=moved)
    else:
        with guard.regular(folder.fd, name, expected=current) as (handle, info):
            if guard.fingerprint(handle.fileno(), info.st_size) != digest:
                raise guard.Changed(f"Asset contents changed: {name}")
    folder.verify(name, current)
    folder.check()
    return current


def _copy_file(source, name, target, dest, info, digest=None):
    """Same no-clobber commit for a file copied between filesystems."""
    with guard.regular(source.fd, name, expected=info) as (handle, _):
        if digest is None:
            digest = guard.fingerprint(handle.fileno(), info.st_size)

        def check_source():
            source.check()
            source.verify(name, info)

        with target.writer(dest, expected=None, digest=digest, check=check_source) as pending:
            remaining = info.st_size
            while remaining:
                block = handle.read(min(remaining, 1024 * 1024))
                if not block or pending.stream.write(block) != len(block):
                    raise OSError(f"Incomplete copy: {name}")
                remaining -= len(block)
            pending.stream.flush()
            fd = pending.stream.fileno()
            _set_metadata(handle.fileno(), fd, info)
        return pending.published


def _set_metadata(source_fd, destination_fd, entry):
    # Refuse to discard desktop tags or an access ACL on a less capable volume.
    for key in os.listxattr(source_fd):
        if key.startswith(("user.", "system.posix_acl_")):
            os.setxattr(destination_fd, key, os.getxattr(source_fd, key))
    os.fchmod(destination_fd, entry.st_mode & 0o777)
    os.utime(destination_fd, ns=(entry.st_atime_ns, entry.st_mtime_ns))


def _copy_across(source, target, move, original):
    """Build a private, verified copy. Retire sources only after the whole batch."""
    name, dest = move.source.name, move.destination.name
    if not stat.S_ISDIR(original["."].st_mode):
        return {".": _copy_file(source, name, target, dest, original["."], move.revision.digest)}

    temporary = ".retrovault-import-" + secrets.token_hex(16)
    copied = {}

    def fill(left, right, prefix):
        for leaf in os.listdir(left.fd):
            key = prefix + leaf
            info = original.get(key)
            if info is None:
                raise guard.Changed(f"Unexpected package entry: {key}")
            left.verify(leaf, info)
            if stat.S_ISDIR(info.st_mode):
                with left.child(leaf) as sub, right.child(leaf, create=True, exclusive=True) as out:
                    guard.require(key, info, os.fstat(sub.fd))
                    try:
                        fill(sub, out, key + "/")
                    finally:
                        # Record the owned directory even when a nested copy
                        # failed. Unknown additions still fail verify_tree.
                        copied[key] = os.fstat(out.fd)
            else:
                copied[key] = _copy_file(left, leaf, right, leaf, info)
        _set_metadata(left.fd, right.fd, os.fstat(left.fd))
        os.fsync(right.fd)

    with source.child(name) as src, target.child(temporary, create=True, exclusive=True) as stage:
        try:
            fill(src, stage, "")
            copied["."] = os.fstat(stage.fd)
            if copied.keys() != original.keys():
                raise guard.Changed("Incomplete package copy")
            _verify(source, name, original, None)
            _verify(target, temporary, copied, None)
            guard.rename(target.fd, temporary, target.fd, dest, guard.NOREPLACE)
        except BaseException as primary:
            try:
                # Never adopt foreign additions into the cleanup inventory.
                copied["."] = os.fstat(stage.fd)
                guard.remove_tree(target, temporary, copied)
            except (OSError, ValueError) as cleanup:
                primary.add_note(f"Check {target.path / temporary}. Cleanup failed: {cleanup}")
            raise
    return copied


def _publish(source, target, move, original):
    name, dest = move.source.name, move.destination.name
    if os.fstat(target.fd).st_dev == original["."].st_dev:
        try:
            with guard.detached(source.fd, name, original["."]) as (private, selected):
                # Check the actual detached entry before moving it out of its
                # directory. A source-name substitution must stay at source.
                _verify(source, private, original, move.revision.digest, moved=True)
                target.check()
                source.verify(private, selected)
                guard.rename(source.fd, private, target.fd, dest, guard.NOREPLACE)
            return dict(original), False
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            # Separate mounts can share st_dev. The source must be back in
            # place before switching to copy mode.
            original["."] = _verify(source, name, original, move.revision.digest, moved=True)
    return _copy_across(source, target, move, original), True


def _transfer(moves, label, description):
    """One protocol for individual files, whole packages and multi-package layouts."""
    with ExitStack() as held:
        directories = {}
        locked = set()
        prepared = []
        applied = []

        def opened(path):
            if path not in directories:
                directories[path] = held.enter_context(guard.directory(path))
            return directories[path]

        def reserve(directory):
            if directory.original not in locked:
                fcntl.flock(directory.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked.add(directory.original)

        # Check the entire preview before creating even the first destination directory.
        seen = set()
        for move in moves:
            rev = move.revision
            if rev is None or (move.source, move.destination) != (rev.source, rev.destination):
                raise guard.Changed("Move differs from the confirmed preview")
            if move.destination in seen:
                raise ValueError(f"Duplicate destination in plan: {move.destination}")
            seen.add(move.destination)
            if not move.source.exists():
                raise ValueError(f"{description} no longer exists: {move.source}")
            if move.destination.exists() or move.destination.is_symlink():
                raise ValueError(f"Planned destination now exists: {move.destination}")
            try:
                source, anchor = opened(move.source.parent), opened(rev.base)
                if (source.original, anchor.original) != (rev.parent, rev.base_identity):
                    raise guard.Changed("Parent directory changed")
                reserve(source)
                entries = dict(rev.entries)
                _verify(source, move.source.name, entries, rev.digest)
            except (ValueError, OSError) as error:
                raise guard.Changed(f"{description} changed after planning: {move.source}") from error
            prepared.append((move, source, anchor, entries))

        try:
            for move, source, target, original in prepared:
                rev = move.revision
                for part in move.destination.parent.relative_to(rev.base).parts:
                    child = target.path / part
                    if child not in directories:
                        target.check()
                        directories[child] = held.enter_context(target.child(part, create=True, exclusive=True))
                    target = directories[child]
                name, dest = move.source.name, move.destination.name
                reserve(target)
                _verify(source, name, original, rev.digest)
                target.check()
                target.verify(dest, None)
                pins, copied = _publish(source, target, move, original)
                applied.append((move, source, target, original, pins, copied))
                pins["."] = _verify(target, dest, pins, rev.digest, moved=True)
                os.fsync(target.fd)
                os.fsync(source.fd)

            for move, source, target, original, pins, copied in applied:
                _verify(target, move.destination.name, pins, move.revision.digest)
                if copied:
                    _verify(source, move.source.name, original, move.revision.digest)
                else:
                    source.verify(move.source.name, None)
        except BaseException as primary:
            errors = list(getattr(primary, "__notes__", ()))
            if isinstance(primary, guard.PublicationUncertain):
                errors.append(str(primary))
            for move, source, target, original, pins, copied in reversed(applied):
                name, dest = move.source.name, move.destination.name
                try:
                    _verify(target, dest, pins, move.revision.digest)
                    source.check()
                    if copied:
                        _verify(source, name, original, move.revision.digest)
                        guard.remove_tree(target, dest, pins)
                    else:
                        with guard.detached(target.fd, dest, pins["."]) as (temp, _):
                            _verify(target, temp, pins, move.revision.digest, moved=True)
                            source.check()
                            guard.rename(target.fd, temp, source.fd, name, guard.NOREPLACE)
                        _verify(source, name, original, move.revision.digest, moved=True)
                    os.fsync(source.fd)
                    os.fsync(target.fd)
                except (OSError, ValueError) as error:
                    errors.append(f"{move.destination}: {error}")
            if errors:
                raise RuntimeError(f"{label} move and rollback failed: " + ", ".join(errors)) from primary
            if not isinstance(primary, Exception):
                raise
            raise RuntimeError(f"{label} move failed; completed moves were rolled back.") from primary

        # Once source retirement begins, a failure must preserve all verified destinations.
        for move, source, target, original, pins, copied in applied:
            if copied:
                try:
                    def verify_target():
                        _verify(target, move.destination.name, pins, move.revision.digest)
                    verify_target()
                    guard.remove_tree(source, move.source.name, original, check=verify_target)
                    verify_target()
                except (OSError, ValueError) as error:
                    raise guard.PublicationUncertain(
                        f"Copy complete. Check both {move.source} and {move.destination}: {error}"
                    ) from error
