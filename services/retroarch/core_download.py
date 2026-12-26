"""Opt-in, signed Libretro downloads for the RetroArch player on Linux.

No indexing requests or remote code execution. An injected transfer writes to
a bounded, seekable private stream. Only the signed object can be published.
Managed Libretro uses its own exact builds and never reads this directory.
"""

from contextlib import ExitStack
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
from tempfile import TemporaryFile
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED
import zlib

from config.paths import data_home
from services import file_guard as guard


PROVIDER = 'https://buildbot.libretro.com/nightly/linux/x86_64/latest/'
_MAX_ZIP = 128 * 1024 * 1024
_MAX_FILE = 384 * 1024 * 1024
_OPENSSL = '/usr/bin/openssl'

# Intersection of our core IDs with Libretro's Linux x86_64 .index-extended
# (2026-12-26, SHA256 fceffc0383486dd9f0e14993ee6be1bf32e3ecad051d1718f600d1cc81ad0607).
# This only determines what can be requested. It grants no authority to play.
_NAMES = {stem.casefold(): stem + '_libretro.so' for stem in """
2048 81 a5200 amiarcadia amiberry anarch applewin ardens arduous atari800 azahar b2 bbkemu bennugd
bk blastem bluemsx boom3 boytacean bsnes bsnes-jg bsnes2014_accuracy bsnes2014_balanced
bsnes2014_performance bsnes_cplusplus98 bsnes_hd_beta bsnes_mercury_accuracy
bsnes_mercury_balanced bsnes_mercury_performance cannonball cap32 cdi2015 cemu chailove citra
citra2018 clownmdemu coolbaremu craft crocods cubspielecom desmume desmume2015 dice dingooemu
dinothawr dirksimple dolphin dosbox dosbox_core dosbox_pure dosbox_svn DoubleCherryGB doukutsu_rs
easyrpg ecwolf eduke32 eka2l1 emuscv ep128emu_core fbalpha2012 fbalpha2012_cps1 fbalpha2012_cps2
fbalpha2012_cps3 fbalpha2012_neogeo fbneo fceumm fixgb fixnes flashem flycast fmsx freechaf
freeintv frodo fsuae funacan fuse galaksija gam4980 gambatte gametank gba_ds gearboy gearcoleco
geargrafx gearlynx gearsystem geartowns genesis_plus_gx genesis_plus_gx_wide geolith gong gpsp gw
handy hatari hatari2014 hatarib hbmame holani hyperscanemu hypseushw irogb jaxe jollycv jumpnbump
kronos linuxloader lowresnx lutro m2000 mame mame2000 mame2003 mame2003_midway mame2003_plus
mame2010 mame2015 mame2016 mcsoftserve mednafen_gba mednafen_lynx mednafen_ngp mednafen_pce
mednafen_pce_fast mednafen_pcfx mednafen_psx mednafen_psx_hw mednafen_saturn mednafen_snes
mednafen_supafaust mednafen_supergrafx mednafen_vb mednafen_wswan melonds melondsds mesen mesen-s
mesen2 meteor mgba minivmac mojozork mrboom mu mupen64plus_next n64emu native32emu nekop2 neocd
nestopia noods np2kai nside_sfc_balanced nuance numero nxengine o2em oberon odin omicron openlara
openmsx opera panda3ds parallel_dc parallel_n64 pcee2 pcem pcsx2 pcsx_rearmed pd777 picodrive
piece play playdiaemu pokemini pokket potator ppsspp prboom prosystem puae puae2021 px68k qemu
quasi88 quicknes race reminiscence retro8 riverhorse rpcs3 rust_dos rustynes same_cdi sameboy
sameduck scummvm shadps4 skyemu smsplus snes9x snes9x2002 snes9x2005 snes9x2005_plus snes9x2010
spmp8000emu squirreljme stella stella2014 stella2023 superbroswar supermodel swanstation
tamalibretro tgbdual theodore thepowdertoy tia tic80 tyrquake uw8 uzdoom uzem vaporspec vba_next
vbam vecx vemulator vice_x128 vice_x64 vice_x64sc vice_xcbm2 vice_xcbm5x0 vice_xpet vice_xplus4
vice_xscpu64 vice_xvic vircon32 virtualjaguar virtualxt vita3k vitaquake2 vitaquake2-rogue
vitaquake2-xatrix vitaquake2-zaero vitaquake3 wasm4 wqxemu x1 x16emu xemu xenia_edge xrick
yabasanshiro yabause ymir
""".split()}

# Libretro/RetroArch a40a687bc55499350f06a20e74924d8336d085dd,
# core_signing_keys.h, current public key only. Format in tools/core_sign.py.
_KEY_ID = bytes.fromhex('d28989b6af403a92')
_PUBLIC_KEY = b"""-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE9TR0iwCclC7HapraV4ZrA8R2iqq+
tsKd4Dm9EsRAXBVkRUqUsvvpT+iuSGBqYplhNgUI0Lh7N+jH0zQ8bqFeKw==
-----END PUBLIC KEY-----
"""


def directory() -> Path:
    return data_home() / 'retrovault' / 'retroarch-cores'


def filename(identity: str) -> str | None:
    if sys.platform == 'linux' and os.uname().machine == 'x86_64' and sys.maxsize > 2**32:
        return _NAMES.get(identity.casefold())
    return None


def supported(identity: str) -> bool:
    return bool(filename(identity) and os.access(_OPENSSL, os.X_OK))


def _der_int(field):
    magnitude = field.lstrip(b'\0') or b'\0'
    if magnitude[0] & 128:
        magnitude = b'\0' + magnitude
    return bytes((2, len(magnitude))) + magnitude


@lru_cache(maxsize=128)
def _signature(name: str, receipt: bytes) -> bytes:
    """Authenticate the exact filename and SHA-256 before asking for a ZIP."""
    header = receipt[:-64]
    expected = name.encode('ascii')
    if (len(header) != 57 + len(expected) or header[:16] != b'RACSIG01' + _KEY_ID
            or not int.from_bytes(header[16:24], 'big')
            or header[56:] != bytes([len(expected)]) + expected):
        raise ValueError('The signature is missing or belongs to a different core or signing key.')
    pair = _der_int(receipt[-64:-32]) + _der_int(receipt[-32:])
    with TemporaryFile() as key, TemporaryFile() as signature:
        key.write(_PUBLIC_KEY)
        signature.write(bytes((48, len(pair))) + pair)
        key.seek(0)
        signature.seek(0)
        try:
            result = subprocess.run(
                [_OPENSSL, 'dgst', '-sha256', '-verify', f'/proc/self/fd/{key.fileno()}',
                 '-signature', f'/proc/self/fd/{signature.fileno()}'],
                pass_fds=(key.fileno(), signature.fileno()), input=header, timeout=5,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={'PATH': '/usr/bin', 'OPENSSL_CONF': '/dev/null', 'LANG': 'C'})
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError('Cannot verify this core. Check the local OpenSSL installation.') from error
    if result.returncode:
        raise ValueError('The Libretro signature could not be verified.')
    return header[24:56]


def _private(info):
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError('The RetroVault download or its directory is not protected from other writers.')


def _check_binary(head):
    if (len(head) < 64 or head[:7] != b'\x7fELF\x02\x01\x01'
            or head[16:20] != b'\x03\x00\x3e\x00'):
        raise ValueError('Expected a Linux x86-64 shared library.')


def _proof_name(name, digest):
    # An incomplete installation may leave a harmless proof. Deleting the .so
    # never requires deleting or replacing a receipt to install a fresh build.
    return f'.{name}.{digest.hex()}.sig'


def installed(identity: str) -> Path | None:
    """An offline lookup. Damaged files block use instead of triggering a download."""
    name = filename(identity)
    if not name:
        return None
    root = directory()
    with ExitStack() as held:
        try:
            folder = held.enter_context(guard.directory(root))
        except FileNotFoundError:
            return None
        observed = folder.info(name)
        if observed is None:
            return None
        _private(os.fstat(folder.fd))
        _private(observed)
        with guard.regular(folder.fd, name, expected=observed) as (file, info):
            if not 64 <= info.st_size <= _MAX_FILE:
                raise ValueError('Unexpected size for a downloaded core.')
            _check_binary(file.read(64))
            digest = guard.fingerprint(file.fileno(), info.st_size)
            try:
                receipt = folder.read(_proof_name(name, digest), limit=384)
            except FileNotFoundError as error:
                raise ValueError('The downloaded core has changed or lost its signature.') from error
            if _signature(name, receipt) != digest:
                raise ValueError('The installed core has changed.')
        folder.check()
        return root / name


def _single_member(source, name):
    # Bound the central directory before ZipFile allocates records for it.
    size = source.seek(0, os.SEEK_END)
    if not 22 <= size <= _MAX_ZIP:
        raise ValueError('Invalid core archive size.')
    source.seek(-22, os.SEEK_END)
    tag, disk, start, count, total, length, offset, comment = struct.unpack('<4s4H2IH', source.read(22))
    if (tag != b'PK\005\006' or disk or start or count != 1 or total != 1 or comment
            or length > 4096 or offset + length + 22 != size):
        raise ValueError('Expected a single core in an ordinary ZIP file.')
    with ZipFile(source) as archive:
        if len(archive.infolist()) != 1:
            raise ValueError('Unexpected extra files in the core archive.')
        item = archive.infolist()[0]
        if (item.orig_filename != name or item.header_offset or item.flag_bits & 1
                or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                or not 64 <= item.file_size <= _MAX_FILE):
            raise ValueError('This ZIP does not contain the expected core file.')
        with archive.open(item) as input_file:
            header = input_file.read(64)
            _check_binary(header)
            yield header
            while chunk := input_file.read(1024 * 1024):
                yield chunk


def install(identity, transfer, *, check):
    """Only the user's chosen core, in a private directory, without replacement."""
    name = filename(identity)
    if not name or not supported(identity):
        raise ValueError('This core download needs Linux x86-64 and OpenSSL.')
    check()
    current = installed(identity)
    if current:
        return current
    proof = BytesIO()
    transfer(PROVIDER + name + '.sig', 384, proof)
    receipt = proof.getvalue()
    expected = _signature(name, receipt)
    check()
    with TemporaryFile() as payload:
        transfer(PROVIDER + name + '.zip', _MAX_ZIP, payload)
        check()
        with guard.directory(directory(), create=True) as folder:
            _private(os.fstat(folder.fd))
            proof_name = _proof_name(name, expected)
            if folder.info(proof_name) is None:
                folder.write(proof_name, receipt, expected=None, mode=0o600, check=check)
            elif _signature(name, folder.read(proof_name, limit=384)) != expected:
                raise ValueError('A previous signature disagrees with this download.')
            try:
                with folder.writer(name, expected=None, mode=0o600, digest=expected,
                                   check=check, prefix='.core-') as pending:
                    for block in _single_member(payload, name):
                        if pending.stream.write(block) != len(block):
                            raise OSError('The core was not written completely.')
            except (BadZipFile, EOFError, NotImplementedError, zlib.error, struct.error) as error:
                raise ValueError('The core archive is damaged or unsupported.') from error
    if installed(identity) != directory() / name:
        raise ValueError('Could not confirm the installed RetroArch core.')
    return directory() / name
