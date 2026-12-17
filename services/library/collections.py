from config.paths import config_file
import json
from services import file_guard as guard
from services.library.identity_migration import write_store
from pathlib import Path

from services.library.identity import game_identity, family_identities



def _default_collections_file() -> Path:
    return config_file('collections.json')



def _normalized_name(name) -> str:
    if not isinstance(name, str):
        raise ValueError(
            "Collection name must be a string."
        )

    normalized = name.strip()

    if not normalized:
        raise ValueError(
            "Collection name cannot be empty."
        )

    return normalized


class CollectionStore:
    def __init__(
        self,
        collections_file=None,
    ):
        self.collections_file = Path(
            collections_file
            or _default_collections_file()
        ).expanduser()

    def _empty_data(self):
        return {
            "version": 2,
            "collections": [],
        }

    def _read(self, source=None):
        source = source or guard.Snapshot(self.collections_file)
        if source.data is None:
            return self._empty_data()

        try:
            data = json.loads(source.data.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(
                "Invalid RetroVault collections file: "
                f"{self.collections_file}"
            ) from exc

        if not isinstance(data, dict):
            raise ValueError(
                "RetroVault collections must contain "
                "a JSON object."
            )

        if type(data.get("version")) is not int or data.get("version") not in (1, 2):
            raise ValueError(
                "Unsupported RetroVault collections version."
            )

        if set(data) - {"version", "collections"}:
            raise ValueError("Unsupported RetroVault collections fields.")

        collections = data.get(
            "collections"
        )

        if not isinstance(collections, list):
            raise ValueError(
                "RetroVault collections must contain "
                "a JSON list."
            )

        seen_names = set()
        normalized_collections = []

        for collection in collections:
            if not isinstance(collection, dict):
                raise ValueError(
                    "Each collection must be a JSON object."
                )

            if set(collection) - {"name", "games"}:
                raise ValueError("Unsupported collection fields.")

            name = _normalized_name(
                collection.get("name")
            )

            name_key = name.casefold()

            if name_key in seen_names:
                raise ValueError(
                    "Collection names must be unique."
                )

            seen_names.add(name_key)

            games = collection.get(
                "games",
                [],
            )

            if not isinstance(games, list):
                raise ValueError(
                    "Collection games must contain "
                    "a JSON list."
                )

            if not all(
                isinstance(identity, str)
                for identity in games
            ):
                raise ValueError(
                    "Collection games must contain "
                    "string identities."
                )

            normalized_collections.append(
                {
                    "name": name,
                    "games": list(
                        dict.fromkeys(games)
                    ),
                }
            )

        return {
            "version": 2,
            "collections": normalized_collections,
        }

    def _write(self, data, source, migrate=False):
        write_store(source, dict(data, version=2), migrate=migrate)

    def _find(self, data, name):
        normalized = _normalized_name(name)
        name_key = normalized.casefold()

        for collection in data["collections"]:
            if collection["name"].casefold() == name_key:
                return collection

        raise KeyError(
            f"Unknown collection: {normalized}"
        )

    def names(self):
        return [
            collection["name"]
            for collection in self._read()[
                "collections"
            ]
        ]

    def create(self, name):
        normalized = _normalized_name(name)
        source = guard.Snapshot(self.collections_file)
        data = self._read(source)

        if any(
            collection["name"].casefold()
            == normalized.casefold()
            for collection in data["collections"]
        ):
            raise ValueError(
                f"Collection already exists: {normalized}"
            )

        data["collections"].append(
            {
                "name": normalized,
                "games": [],
            }
        )

        self._write(data, source)

        return normalized

    def rename(self, current_name, new_name):
        normalized = _normalized_name(new_name)
        source = guard.Snapshot(self.collections_file)
        data = self._read(source)
        collection = self._find(
            data,
            current_name,
        )

        if any(
            candidate is not collection
            and candidate["name"].casefold()
            == normalized.casefold()
            for candidate in data["collections"]
        ):
            raise ValueError(
                f"Collection already exists: {normalized}"
            )

        collection["name"] = normalized
        self._write(data, source)

        return normalized

    def delete(self, name):
        source = guard.Snapshot(self.collections_file)
        data = self._read(source)
        collection = self._find(
            data,
            name,
        )

        data["collections"].remove(
            collection
        )

        self._write(data, source)

    def identities(self, name):
        data = self._read()

        return list(
            self._find(
                data,
                name,
            )["games"]
        )

    def add_game(self, name, game):
        identity = game_identity(game)
        source = guard.Snapshot(self.collections_file)
        data = self._read(source)
        collection = self._find(
            data,
            name,
        )

        if identity not in collection["games"]:
            collection["games"].append(
                identity
            )
            self._write(data, source)

        return identity

    def remove_game(self, name, game):
        identity = game_identity(game)
        source = guard.Snapshot(self.collections_file)
        data = self._read(source)
        collection = self._find(
            data,
            name,
        )

        remaining = [key for key in collection["games"] if key not in family_identities(game)]
        if remaining != collection["games"]:
            collection["games"] = remaining
            self._write(data, source)

        return identity

    def validate_identity_migration(self):
        self._read()

    def migrate_identities(self, mapping):
        from copy import deepcopy
        from services.library.identity_migration import mapped_list
        source = guard.Snapshot(self.collections_file)
        data = self._read(source)
        migrated = deepcopy(data)
        for collection in migrated["collections"]:
            collection["games"] = mapped_list(collection["games"], mapping)
        if source.data is not None:
            raw = json.loads(source.data)
            if migrated != data or raw.get("version") != 2:
                self._write(migrated, source, True)
