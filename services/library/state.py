from config.paths import config_file
import json
from services import file_guard as guard
from services.library.identity_migration import write_store
from pathlib import Path


def _default_state_file() -> Path:
    return config_file('library-state.json')



from services.library.identity import game_identity, family_identities


class LibraryState:
    def __init__(
        self,
        state_file=None,
    ):
        self.state_file = Path(
            state_file
            or _default_state_file()
        ).expanduser()

    def _read(self, source=None):
        source = source or guard.Snapshot(self.state_file)
        if source.data is None:
            return {
                "favorites": [],
                "recent": [],
            }

        try:
            data = json.loads(source.data.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(
                "Invalid RetroVault Library "
                f"state: {self.state_file}"
            ) from exc

        if not isinstance(data, dict):
            raise ValueError(
                "RetroVault Library state "
                "must contain a JSON object."
            )

        if type(data.get("version", 1)) is not int or data.get("version", 1) not in (1, 2):
            raise ValueError("Unsupported RetroVault Library state version.")
        if set(data) - {"version", "favorites", "recent"}:
            raise ValueError("Unsupported RetroVault Library state fields.")

        favorites = data.get(
            "favorites",
            [],
        )

        if not isinstance(
            favorites,
            list,
        ):
            raise ValueError(
                "RetroVault Library favorites "
                "must contain a JSON list."
            )

        if not all(
            isinstance(item, str)
            for item in favorites
        ):
            raise ValueError(
                "RetroVault Library favorites "
                "must contain string identities."
            )

        recent = data.get(
            "recent",
            [],
        )

        if not isinstance(
            recent,
            list,
        ):
            raise ValueError(
                "RetroVault Library recent "
                "history must contain a JSON list."
            )

        if not all(
            isinstance(item, str)
            for item in recent
        ):
            raise ValueError(
                "RetroVault Library recent "
                "history must contain string identities."
            )

        return {
            "favorites": list(
                dict.fromkeys(
                    favorites
                )
            ),
            "recent": list(
                dict.fromkeys(
                    recent
                )
            ),
        }

    def _write(self, data, source, migrate=False):
        write_store(source, dict(data, version=2), migrate=migrate)

    def recent(
        self,
        limit=20,
    ):
        return self._read()[
            "recent"
        ][:limit]

    def record_played(
        self,
        game,
    ):
        identity = game_identity(
            game
        )

        source = guard.Snapshot(self.state_file)
        data = self._read(source)

        recent = [
            item
            for item in data["recent"]
            if item != identity
        ]

        recent.insert(
            0,
            identity,
        )

        data["recent"] = recent[:20]

        self._write(data, source)

        return identity

    def favorites(self):
        return set(
            self._read()[
                "favorites"
            ]
        )

    def is_favorite(
        self,
        game,
    ):
        return (
            game_identity(game)
            in self.favorites()
        )

    def set_favorite(
        self,
        game,
        favorite,
    ):
        identity = game_identity(
            game
        )

        source = guard.Snapshot(self.state_file)
        data = self._read(source)

        favorites = set(
            data["favorites"]
        )

        if favorite:
            favorites.add(
                identity
            )
        else:
            favorites.difference_update(family_identities(game))

        data["favorites"] = sorted(
            favorites
        )

        self._write(data, source)

    def apply(
        self,
        games,
    ):
        favorites = self.favorites()

        for game in games:
            rom = getattr(
                game,
                "rom",
                "",
            )

            if not rom:
                game.favorite = False
                continue

            game.favorite = (
                game_identity(game)
                in favorites
            )

        return games

    def validate_identity_migration(self):
        self._read()

    def migrate_identities(self, mapping):
        from services.library.identity_migration import mapped_list
        source = guard.Snapshot(self.state_file)
        data = self._read(source)
        migrated = {key: mapped_list(data[key], mapping) for key in ("favorites", "recent")}
        if source.data is not None:
            raw = json.loads(source.data)
            if migrated != data or raw.get("version") != 2:
                self._write(migrated, source, True)
