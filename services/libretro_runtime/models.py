"""Frozen experimental inputs; these assertions do not establish authenticity."""
from dataclasses import dataclass
from pathlib import PurePosixPath

SOURCE_COMMIT = 'ac0d00a7fc01166f84c7bac01d1084ebfd2b865e'
HEADER_SHA256 = '83b26122cc65d5b1db7f4ddb5b10cc69799dadabb4f6e95c461e83e66d877252'
OVERRIDES = (
    ('fceumm_hdpacks', 'disabled'), ('fceumm_ntsc_filter', 'disabled'),
    ('fceumm_game_genie', 'disabled'), ('fceumm_sndrate_hint', '48KHz'),
    ('fceumm_overclocking', 'disabled'),
)

@dataclass(frozen=True)
class Limits:
    startup_seconds: int = 15
    session_seconds: int = 60
    shutdown_seconds: int = 3
    message_bytes: int = 65536
    capture_bytes: int = 4194304
    rom_bytes: int = 16777216
    width: int = 1024
    height: int = 1024
    pitch: int = 4096
    audio_frames: int = 12000  # 250 ms at the fixed 48 kHz
    memory_bytes: int = 536870912  # external enforcement obligation
    storage_bytes: int = 67108864  # external enforcement obligation

@dataclass(frozen=True)
class LaunchRequest:
    run_id: str
    core_path: str
    core_sha256: str
    content_path: str
    content_sha256: str
    system_directory: str
    save_directory: str
    build_manifest_sha256: str
    absent_options: tuple[str, ...] = ()
    source_commit: str = SOURCE_COMMIT

    def validate(self):
        if type(self.run_id) is not str or not 1 <= len(self.run_id) <= 64:
            raise ValueError('Invalid run identifier')
        if any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in self.run_id):
            raise ValueError('Invalid run identifier')
        if self.source_commit != SOURCE_COMMIT:
            raise ValueError('Unapproved source commit')
        for value in (self.core_sha256, self.content_sha256, self.build_manifest_sha256):
            if type(value) is not str or len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
                raise ValueError('Invalid digest')
        for value in (self.core_path, self.content_path, self.system_directory, self.save_directory):
            if type(value) is not str or '\0' in value or not PurePosixPath(value).is_absolute() or '..' in PurePosixPath(value).parts:
                raise ValueError('Invalid absolute path')
            if len(value.encode('utf-8')) >= 2048:
                raise ValueError('Path exceeds core limit')
        if not self.content_path.endswith('.nes'):
            raise ValueError('D1 accepts one loose .nes file')
        if type(self.absent_options) is not tuple or len(set(self.absent_options)) != len(self.absent_options):
            raise ValueError('Invalid absent-option declaration')
        if any(k not in ('fceumm_hdpacks', 'fceumm_ntsc_filter') for k in self.absent_options):
            raise ValueError('Only build-conditional overrides may be absent')
