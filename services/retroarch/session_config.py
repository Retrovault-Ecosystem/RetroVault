from config.paths import runtime_directory
import atexit
import os
import tempfile
from pathlib import Path


def _default_runtime_directory() -> Path:
    return runtime_directory("session-runtime")


class RetroArchSessionConfig:
    """
    Create RetroVault-owned transient session configuration.

    RetroVault presentation must begin from a deterministic state.

    The session baseline explicitly clears presentation state that may
    otherwise leak from RetroArch's global/core/content configuration
    into a RetroVault-controlled launch.

    Permanent RetroArch configuration is never modified.

    Platform presentation is layered after this baseline by the normal
    RetroVault overlay/shader runtime services.
    """

    # Begin every RetroVault-controlled launch from RetroArch's
    # automatic/core-driven aspect state rather than inheriting a
    # persistent custom viewport from an unrelated prior session.
    #
    # Platform package runtime descriptors are appended after this
    # baseline and therefore remain authoritative when a platform
    # intentionally supplies calibrated fixed geometry (NES/SNES).
    #
    # Dynamic platforms may omit custom viewport keys and retain
    # libretro core SET_GEOMETRY/display-aspect authority.
    BASELINE = (
        'input_overlay_enable = "false"\n'
        'input_overlay = ""\n'
        'video_shader_enable = "false"\n'
        'video_shader = ""\n'
        'aspect_ratio_index = "0"\n'
        'video_force_aspect = "true"\n'
        'video_aspect_ratio = "-1.000000"\n'
        'video_aspect_ratio_auto = "true"\n'
    )

    def __init__(
        self,
        directory=None,
    ):
        self.directory = Path(
            directory
            if directory is not None
            else _default_runtime_directory()
        ).expanduser()

        self._created = []

        atexit.register(
            self.cleanup
        )

    def create(
        self,
        core_options_path=None,
        *,
        shader_enabled=False,
        system_bezel=False,
        save_values=None,
    ):
        self.directory.mkdir(
            parents=True,
            exist_ok=True,
        )

        payload = self.BASELINE

        if system_bezel:
            if not shader_enabled:
                raise ValueError('A system bezel needs its presentation preset.')
            # Fit the cabinet to the full window. The preset fits the original
            # core aspect and rotation to the glass, including vertical games.
            # RetroArch's Full viewport (24) also overrides the frontend's
            # initial 4:3 fit when force_aspect alone is ignored.
            payload = payload.replace('aspect_ratio_index = "0"', 'aspect_ratio_index = "24"')
            payload = payload.replace('video_force_aspect = "true"', 'video_force_aspect = "false"')
            payload += ('video_scale_integer = "false"\n'
                        'video_crop_overscan = "false"\n'
                        'video_shader_delay = "0"\n')

        if save_values:
            allowed = {'savefile_directory', 'savestate_directory',
                       'savefiles_in_content_dir', 'savestates_in_content_dir',
                       'sort_savefiles_enable', 'sort_savestates_enable',
                       'sort_savefiles_by_content_enable', 'sort_savestates_by_content_enable'}
            if set(save_values) - allowed:
                raise ValueError('Unsupported save configuration directive.')
            for key, value in save_values.items():
                if not isinstance(value, str) or any(char in value for char in '\n\r'):
                    raise ValueError('Save configuration values cannot contain newlines.')
                escaped_value = value.replace('\\', '\\\\').replace('"', '\\"')
                payload += f'{key} = "{escaped_value}"\n'

        # --set-shader selects a preset but does not enable the shader
        # pipeline. Keep inherited presets cleared, then opt in only when
        # the launcher supplies an explicit preset.
        if shader_enabled:
            payload = payload.replace(
                'video_shader_enable = "false"',
                'video_shader_enable = "true"',
            )

        if core_options_path:
            path = (
                Path(core_options_path)
                .expanduser()
                .resolve(strict=False)
            )

            escaped = (
                str(path)
                .replace("\\\\", "\\\\\\\\")
                .replace('"', '\\\"')
            )

            payload += (
                f'core_options_path = "{escaped}"\n'
                'global_core_options = "true"\n'
            )

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix="session-",
            suffix=".cfg",
            dir=self.directory,
            delete=False,
        ) as handle:
            self._created.append(Path(handle.name))
            handle.write(
                payload
            )
            handle.flush()
            os.fsync(
                handle.fileno()
            )

            runtime_file = Path(
                handle.name
            )


        return str(runtime_file)

    def cleanup(self):
        remaining = []

        for path in self._created:
            try:
                path.unlink(
                    missing_ok=True
                )
            except OSError:
                remaining.append(
                    path
                )

        self._created = remaining
