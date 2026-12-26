from pathlib import Path

from config import ConfigLoader, ConfigWriter


def _canonical_path(path):
    return str(
        Path(path)
        .expanduser()
        .resolve()
    )


class ImportSourceStore:

    def __init__(
        self,
        config_loader=None,
        config_writer=None,
    ):
        self.loader = (
            config_loader
            if config_loader is not None
            else ConfigLoader()
        )

        self.writer = (
            config_writer
            if config_writer is not None
            else ConfigWriter(runtime_file=self.loader.runtime_file)
        )

    def sources(self):
        config = self.loader.load()

        return list(
            config
            .get("library", {})
            .get("sources", [])
        )

    def persist_directory(self, directory, *, source_id="bulk-import",
                          source_name="Bulk Import", changes=(), expected_sources=None):
        """Publish folder and import choices together, preserving unrelated settings."""
        canonical = _canonical_path(directory)
        original = self.sources()
        if expected_sources is not None and original != expected_sources:
            raise ValueError('The game folders changed. Add the folder again.')
        sources = [dict(item) for item in original]
        source = None
        for item in sources:
            try:
                existing = _canonical_path(item['path'])
            except (OSError, RuntimeError):
                existing = item['path']
            if existing == canonical:
                source = item
                break
        added = source is None
        if added:
            ids = {item['id'] for item in sources}
            candidate, suffix = str(source_id), 2
            while candidate in ids:
                candidate = f'{source_id}-{suffix}'
                suffix += 1
            source = dict(id=candidate, name=str(source_name), enabled=True,
                          type='local', path=canonical)
            sources.append(source)
        if changes:
            root = Path(canonical)
            if any(not Path(path).is_relative_to(root) for path, _ in changes):
                raise ValueError('A selected file points outside the game folder.')
            # An overlapping parent must not re-add a skipped game on Refresh.
            # Keep decisions with their folders so removal and relocation are safe.
            for item in sources:
                base = Path(item['path']).expanduser().resolve()
                if not (root.is_relative_to(base) or base.is_relative_to(root)):
                    continue
                rules = dict(item.get('rom_choices', {}))
                for path, members in changes:
                    if not Path(path).is_relative_to(base):
                        continue
                    relative = str(Path(path).relative_to(base))
                    if members is None:
                        rules.pop(relative, None)
                    else:
                        rules[relative] = list(members)
                if rules:
                    item['rom_choices'] = rules
                else:
                    item.pop('rom_choices', None)
        if sources != original:
            update = {'library': {'sources': sources}}
            if expected_sources is None:
                self.writer.update(update)
            else:
                defaults = self.loader._load_defaults().get('library', {}).get('sources', [])

                def unchanged(current):
                    if current.get('library', {}).get('sources', defaults) != expected_sources:
                        raise ValueError('The game folders changed. Add the folder again.')

                self.writer.update(update, check_current=unchanged)
        return {'added': added, 'source': source, 'sources': tuple(sources)}

    def rename_source(
        self,
        source_id,
        name,
    ):
        source_id = str(
            source_id
        )
        name = str(
            name
        ).strip()

        if not name:
            raise ValueError(
                "Library source name is required."
            )

        sources = self.sources()

        for index, source in enumerate(
            sources
        ):
            if str(
                source.get(
                    "id",
                    "",
                )
            ) != source_id:
                continue

            updated = dict(
                source
            )
            updated[
                "name"
            ] = name

            sources[
                index
            ] = updated

            self.writer.update(
                {
                    "library": {
                        "sources": sources,
                    }
                }
            )

            return {
                "source": updated,
                "sources": tuple(
                    sources
                ),
            }

        raise ValueError(
            "Library source not found: "
            f"{source_id}"
        )


    def set_source_enabled(
        self,
        source_id,
        enabled,
    ):
        source_id = str(
            source_id
        )
        enabled = bool(
            enabled
        )

        sources = self.sources()

        target_index = None

        for index, source in enumerate(
            sources
        ):
            if str(
                source.get(
                    "id",
                    "",
                )
            ) == source_id:
                target_index = index
                break

        if target_index is None:
            raise ValueError(
                "Library source not found: "
                f"{source_id}"
            )

        if not enabled:
            enabled_count = sum(
                1
                for source in sources
                if source.get(
                    "enabled",
                    False,
                )
            )

            if (
                sources[
                    target_index
                ].get(
                    "enabled",
                    False,
                )
                and enabled_count <= 1
            ):
                raise ValueError(
                    "At least one library source "
                    "must remain enabled."
                )

        updated = dict(
            sources[
                target_index
            ]
        )
        updated[
            "enabled"
        ] = enabled

        sources[
            target_index
        ] = updated

        self.writer.update(
            {
                "library": {
                    "sources": sources,
                }
            }
        )

        return {
            "source": updated,
            "sources": tuple(
                sources
            ),
        }


    def remove_source(
        self,
        source_id,
    ):
        source_id = str(
            source_id
        )

        sources = self.sources()

        target_index = None

        for index, source in enumerate(
            sources
        ):
            if str(
                source.get(
                    "id",
                    "",
                )
            ) == source_id:
                target_index = index
                break

        if target_index is None:
            raise ValueError(
                "Library source not found: "
                f"{source_id}"
            )

        source = sources[
            target_index
        ]

        if (
            source.get(
                "enabled",
                False,
            )
            and sum(
                1
                for candidate in sources
                if candidate.get(
                    "enabled",
                    False,
                )
            ) <= 1
        ):
            raise ValueError(
                "At least one library source "
                "must remain enabled."
            )

        removed = sources.pop(
            target_index
        )

        self.writer.update(
            {
                "library": {
                    "sources": sources,
                }
            }
        )

        return {
            "removed": removed,
            "sources": tuple(
                sources
            ),
        }
