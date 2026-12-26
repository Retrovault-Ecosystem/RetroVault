"""Build an MMC1 battery cartridge from the project-owned NES diagnostic."""

from hashlib import sha256


def cartridge(original: bytes) -> bytes:
    if (sha256(original).hexdigest() != 'f3233ceb6cbdd6c7ccd41981c2365dbe3e0c231bd5f6276d1ae3232a3bb4ffd5'
            or len(original) != 16 + 16384 + 8192):
        raise ValueError('Expected the reviewed NES gameplay diagnostic.')
    header = bytearray(original[:16])
    header[4] = 2
    header[6] = 0x12  # MMC1 with battery-backed cartridge RAM.
    # The low and reset banks contain the same code, CHR is unchanged.
    return bytes(header) + 2 * original[16:16400] + original[16400:]

