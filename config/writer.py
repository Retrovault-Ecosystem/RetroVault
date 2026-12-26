import json
import fcntl
from services import file_guard as guard
from .loader import _merge_config
from .validation import validate_config
from pathlib import Path

from .loader import (
    _default_runtime_file,
)




class ConfigWriter:
    def __init__(
        self,
        runtime_file=None,
    ):
        self.runtime_file = Path(
            runtime_file
            or _default_runtime_file()
        ).expanduser()

    def _validate_mapping(
        self,
        data,
    ):
        if not isinstance(
            data,
            dict,
        ):
            raise ValueError(
                "RetroVault runtime configuration "
                "must be a mapping."
            )

    def _read_existing(self, parent, current):
        if current is None:
            return {}

        try:
            data = json.loads(
                parent.read(self.runtime_file.name, expected=current).decode('utf-8')
            )
        except json.JSONDecodeError as exc:
            raise ValueError(
                "Invalid RetroVault runtime "
                f"configuration: {self.runtime_file}"
            ) from exc

        self._validate_mapping(
            data
        )

        return data

    def _publish(self, parent, current, data):
        validate_config(data)
        payload = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode('utf-8')
        parent.write(self.runtime_file.name, payload, expected=current)

    def write(self, data):
        self._validate_mapping(data)
        with guard.directory(self.runtime_file.parent, create=True, lock=fcntl.LOCK_EX) as parent:
            self._publish(parent, parent.info(self.runtime_file.name), data)

    def update(self, overrides, *, check_current=None):
        self._validate_mapping(overrides)
        # Hold one lock and one base version from the read through publication.
        with guard.directory(self.runtime_file.parent, create=True, lock=fcntl.LOCK_EX) as parent:
            current = parent.info(self.runtime_file.name)
            existing = self._read_existing(parent, current)
            if check_current is not None:
                check_current(existing)
            self._publish(parent, current, _merge_config(existing, overrides))
