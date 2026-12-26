"""0BSD · full-width SRAM variant of RetroVault's original Genesis cartridge."""

from hashlib import sha256


BASE = "55091a617db90d55cdc39c7e83a128afcf75d3be7ff2306bf664a76f482192de"


def cartridge(original: bytes) -> bytes:
    """Advertise both byte lanes for the existing 68000 word stores.

    The original diagnostic writes 16-bit words at $200000. Some ports
    honor the low-byte-only flag in the original RA header. $E020 instead
    declares 16-bit battery SRAM with both lanes present. The program and
    checksummed portion beginning at $200 are unchanged.
    """
    if sha256(original).hexdigest() != BASE:
        raise ValueError("Expected the original RetroVault Genesis diagnostic.")
    return original[:0x1B2] + b"\xe0" + original[0x1B3:]


if __name__ == "__main__":
    from argparse import ArgumentParser
    from pathlib import Path

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = cartridge(args.original.read_bytes())
    with args.output.open("xb") as stream:
        stream.write(result)
    print(sha256(result).hexdigest())
