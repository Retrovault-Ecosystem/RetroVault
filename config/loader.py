import copy
import json
import os
from pathlib import Path

import yaml

from .paths import config_file
from .validation import validate_config


DEFAULT_CONFIG_FILE = (
    Path(__file__).resolve().parent
    / "retroarch.yaml"
)


def _default_runtime_file() -> Path:
    return config_file('runtime.json')


def _merge_config(
    base,
    override,
):
    if not (
        isinstance(base, dict)
        and isinstance(
            override,
            dict,
        )
    ):
        return copy.deepcopy(
            override
        )

    result = copy.deepcopy(
        base
    )

    for key, value in (
        override.items()
    ):
        if (
            key in result
            and isinstance(
                result[key],
                dict,
            )
            and isinstance(
                value,
                dict,
            )
        ):
            result[key] = (
                _merge_config(
                    result[key],
                    value,
                )
            )
        else:
            result[key] = (
                copy.deepcopy(
                    value
                )
            )

    return result


class ConfigLoader:
    # Set only by the trial application's composition root.
    desktop_trial = False

    @property
    def direct_selection_file(self):
        if self.desktop_trial and self.runtime_file == _default_runtime_file():
            return config_file('desktop-trial-consoles.json')
        return None

    def __init__(
        self,
        default_file=None,
        runtime_file=None,
    ):
        self.default_file = Path(
            default_file
            or DEFAULT_CONFIG_FILE
        )

        self.runtime_file = Path(
            runtime_file
            or _default_runtime_file()
        ).expanduser()

    def _load_defaults(self):
        with self.default_file.open(
            "r",
            encoding="utf-8",
        ) as file:
            try:
                data = yaml.safe_load(file)
            except yaml.YAMLError as exc:
                raise ValueError(f"Invalid defaults YAML: {self.default_file}: {exc}") from exc

        if data is None:
            return {}

        if not isinstance(
            data,
            dict,
        ):
            raise ValueError(
                "RetroVault default configuration "
                "must contain a YAML mapping."
            )

        return data

    def _load_runtime_override(self):
        if not self.runtime_file.is_file():
            return {}

        try:
            data = json.loads(
                self.runtime_file.read_text(
                    encoding="utf-8"
                )
            )
        except json.JSONDecodeError as exc:
            raise ValueError(
                "Invalid RetroVault runtime "
                f"configuration: {self.runtime_file}"
            ) from exc

        if not isinstance(
            data,
            dict,
        ):
            raise ValueError(
                "RetroVault runtime configuration "
                "must contain a JSON object."
            )

        return data

    def load(self):
        defaults = (
            self._load_defaults()
        )

        runtime = (
            self._load_runtime_override()
        )

        try:
            from .library_preferences import normalize_loaded_preferences
            merged = validate_config(normalize_loaded_preferences(_merge_config(defaults, runtime)))
            selection = self.direct_selection_file
            if selection is not None:
                platforms = []
                if selection.is_file():
                    values = json.loads(selection.read_text(encoding='utf-8'))
                    if (type(values) is not dict or values.keys() != {'emulation'}
                            or type(values['emulation']) is not dict
                            or values['emulation'].keys() != {'libretro_direct_platforms'}):
                        raise ValueError('Invalid desktop trial console selection.')
                    platforms = validate_config(values)['emulation']['libretro_direct_platforms']
                    from services.emulators.models import NES, SNES
                    if not set(platforms) <= {NES, SNES}:
                        raise ValueError('The desktop trial supports NES and SNES.')
                merged.setdefault('emulation', {})['libretro_direct_platforms'] = platforms
                merged['emulation'].pop('libretro_core_choices', None)
                merged['emulation'].pop('alternate_platforms', None)
                # The trial has its own two-system player selection.
                merged['emulation']['preferred_player'] = 'retroarch'
                merged['emulation']['desktop_trial'] = True
            return merged
        except ValueError as exc:
            raise ValueError(f"Invalid configuration ({self.default_file}, {self.runtime_file}): {exc}") from exc
