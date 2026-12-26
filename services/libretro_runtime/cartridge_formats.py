"""Small cartridge formats that need more than an extension to identify them.

These checks bound the parser and narrow ambiguous inputs. They cannot prove
that arbitrary programs work or that a file has a trustworthy origin.
"""
from binascii import Error, unhexlify
from io import BytesIO
from zlib import crc32

_N64_HEADERS = {'.z64': bytes.fromhex('80371240'), '.v64': bytes.fromhex('37804012'),
                '.n64': bytes.fromhex('40123780')}

SMALL_FORMATS = {'.hex': 128 * 1024, '.wasm': 65536, '.uw8': 256 * 1024, '.sv': 512 * 1024, '.uze': 65536 + 512,
                 '.min': 2 * 1024 * 1024, '.myv': 24 * 1024,
                 '.gtr': 2 * 1024 * 1024, '.p8': 256 * 1024,
                 '.vms': 200 * 512, '.nx': 256 * 1024,
                 '.lutro': 16 * 1024**2,
                 '.cas': 32 * 1280,
                 '.com': 65280, '.adf': 901120, '.st': 737280,
                 '.pz': 512 * 1024, '.pzp': 512 * 1024,
                 '.prg': 0xf800 - 1, '.sc': 49152, '.crt': 16384, '.m5': 16384, '.mx1': 32768, '.mx2': 32768,
                 '.p': 0x7ffc - 0x4009, '.sna': 256 + 131072, '.vec': 64 * 1024,
                 '.nds': 16 * 1024 * 1024, '.exe': 2 * 1024 * 1024,
                 '.z64': 16 * 1024**2, '.v64': 16 * 1024**2, '.n64': 16 * 1024**2,
                 '.car': 128 * 1024 + 16,
                 '.cpr': 12 + 32 * (8 + 16384),
                 '.j64': 6 * 1024**2, '.jag': 6 * 1024**2,
                 '.ngc': 4 * 1024 * 1024, '.npc': 4 * 1024 * 1024,
                 '.ch8': 65024, '.sc8': 65024, '.xo8': 65024}


def commodore_program(data: bytes) -> int:
    """Identify a linked BASIC program with a model-specific load address."""
    base = int.from_bytes(data[:2], 'little')
    end = {3: 0xf800, 0x0401: 0x8000, 0x0801: 0xa000, 0x1201: 0x4000, 0x1001: 0x8000}.get(base, 0)
    if not 10 <= len(data) <= end - base + 2:
        raise ValueError('Choose a self-starting Commodore PRG with a BASIC loader.')
    offset = 2
    while True:
        link = int.from_bytes(data[offset:offset+2], 'little')
        if not link and offset > 2:
            if base == 3:
                # The CBM-II models use the same address in different
                # banks. Require a self-starting cc65 selector stub.
                if (len(data) < 0x202 or offset != 78
                        or any(int.from_bytes(data[i:i+2], 'little') != link
                               for i, link in ((2, 17), (16, 25), (24, 39), (38, 47), (46, 57), (56, 79)))
                        or data[50:56] != b'\x9e 256\0'
                        or data[60:70] != b'\x83 120,169,' or data[71:78] != b',133,0\0'
                        or data[70] not in (48, 49)):
                    raise ValueError('Choose a CBM-II program with a cc65 bank selector.')
                return base | ((data[70] - 48) << 16)
            return base
        next_line = link - base + 2
        if not offset + 6 <= next_line <= len(data) - 2 or data[next_line - 1]:
            raise ValueError('Incomplete Commodore program or invalid BASIC links.')
        offset = next_line


def _arduboy(data: bytes) -> None:
    # The core reads just the first contiguous chunk into 32 KiB of AVR
    # flash. Reject gaps, overlap, truncation and extra data rather than
    # silently running part of a program. One optional zero base record.
    address = 0
    lines = data.split(b'\n')
    if not lines[-1]:
        lines.pop()
    for index, raw in enumerate(lines):
        line = raw.removesuffix(b'\r')
        if not line.startswith(b':') or not 11 <= len(line) <= 129:
            break
        try:
            record = unhexlify(line[1:])
        except Error:
            break
        if len(record) != 5 + record[0] or sum(record) & 255:
            break
        offset, kind = int.from_bytes(record[1:3], 'big'), record[3]
        if kind in (2, 4) and index == offset == 0 and record[4:-1] == b'\0\0':
            continue
        if kind == 1 and offset == record[0] == 0 and address and index == len(lines)-1:
            return
        if kind != 0 or offset != address or not record[0] or address + record[0] > 32768:
            break
        address += record[0]
    raise ValueError('Choose one complete Arduboy HEX cartridge with valid checksums.')


def _uint(stream: BytesIO) -> int:
    value = 0
    for shift in (0, 7, 14, 21, 28):
        data = stream.read(1)
        if not data or (shift == 28 and data[0] > 15):
            break
        value |= (data[0] & 127) << shift
        if not data[0] & 128:
            return value
    raise ValueError('Invalid cartridge field length.')


def _read(stream: BytesIO, length: int) -> bytes:
    value = stream.read(length)
    if len(value) != length:
        raise ValueError('Incomplete WebAssembly cartridge.')
    return value


_WASM4_FUNCTIONS = frozenset(b'blit blitSub line hline vline oval rect text textUtf8 textUtf16 '
                             b'tone diskr diskw trace traceUtf8 traceUtf16 tracef'.split())


_MICRO_FUNCTIONS = frozenset(
    b'acos asin atan atan2 cos exp log sin tan pow logChar fmod random randomf randomSeed '
    b'cls setPixel getPidel hline rectangle circle rectangleOutline circleOutline line blitSprite '
    b'grabSprite isButtonPressed isButtonTriggered time printChar printString printInt setTextColor '
    b'setBackgroundColor setCursorPosition playNote sndGes'.split()
)


def _wasm_cart(data: bytes, *, micro: bool) -> None:
    functions = _MICRO_FUNCTIONS if micro else _WASM4_FUNCTIONS
    update_name = b'upd' if micro else b'update'
    pages = 4 if micro else 1
    label = 'MicroW8' if micro else 'WASM-4'
    # Do not treat generic browser modules or WASI programs as cartridges.
    # Inspect actual sections, never substrings in arbitrary metadata.
    stream = BytesIO(data)
    if stream.read(8) != b'\0asm\1\0\0\0':
        raise ValueError(f'Expected an uncompressed {label} cartridge.')
    memory = update = False
    seen = set()
    while stream.tell() < len(data):
        section = _uint(stream)
        body = BytesIO(_read(stream, _uint(stream)))
        if section == 0:
            continue
        if section > 12 or section in seen:
            raise ValueError('Unexpected WebAssembly section.')
        seen.add(section)
        if section not in (2, 7):
            continue
        count = _uint(body)
        if count > 256:
            raise ValueError('Too many WebAssembly imports or exports.')
        for _ in range(count):
            if section == 2 and _read(body, _uint(body)) != b'env':
                raise ValueError(f'External module imports are unavailable on {label}.')
            name = _read(body, _uint(body))
            kind = _uint(body)
            if section == 7:
                _uint(body)
                update |= kind == 0 and name == update_name
            elif kind == 0 and name in functions:
                _uint(body)
            elif kind == 2 and name == b'memory' and not memory:
                flags = _uint(body)
                if flags > 1 or _uint(body) != pages or (flags and _uint(body) != pages):
                    raise ValueError(f'{label} requires {64 * pages} KiB of memory.')
                memory = True
            else:
                raise ValueError(f'Unsupported {label} import.')
        if body.read(1):
            raise ValueError('Unexpected WebAssembly section data.')
    if not memory or not update or 5 in seen or 10 not in seen:
        raise ValueError(f'Choose a {label} game with imported memory and an update function.')


def mega_duck_cartridge(header: bytes, size: int) -> bool:
    """Size is only a hint for this headerless system. Require folder or user context too."""
    return (size in (32768, 65536, 131072, 262144)
            and len(header) >= 512 and not header[0x100:0x110].upper().startswith(b'SEGA')
            and header[:4] not in (b'NES\x1a', b'CART', b'RIFF', b'\x7fELF'))


def genesis_cartridge(header: bytes, size: int) -> bool:
    """Disambiguate a raw .bin from a CD track, 32X image or arbitrary file."""
    identity = b' '.join(header[0x100:0x110].upper().split())
    if (len(header) < 512 or size < 1024 or size % 2
            or not identity.startswith((b'SEGA GENESIS', b'SEGA MEGA DRIVE', b'SEGA MEGADRIVE'))
            or b'32X' in identity):
        return False
    entry = int.from_bytes(header[4:8], 'big')
    start = int.from_bytes(header[0x1a0:0x1a4], 'big')
    end = int.from_bytes(header[0x1a4:0x1a8], 'big')
    return start == 0 and 512 <= entry <= end < size and entry % 2 == 0


def _interleaved_genesis(data: bytes) -> None:
    """Accept only a single SMD dump with a complete 16 KiB bank layout."""
    size = len(data) - 512
    if (size <= 0 or size > 4 * 1024 * 1024 or size % 16384
            or data[0] != (size // 16384) % 256 or data[1] != 3
            or any(data[2:8]) or data[8:11] != b'\xaa\xbb\x06'):
        raise ValueError('Use one complete Genesis .smd file. Split cartridges are unsupported.')
    # The first 8 KiB stores odd bytes, then even. Reconstruct only
    # the header here. Send the original, hash-bound file to the core.
    header = bytearray(512)
    header[::2] = data[8704:8960]
    header[1::2] = data[512:768]
    if not genesis_cartridge(header, size) or data[256:260] == b'SEGA':
        raise ValueError('Missing or ambiguous interleaved Genesis cartridge header.')


def _dual_screen(data: bytes) -> None:
    """Bound the two boot programs before handing a DS image to the interpreter."""
    if len(data) < 512 or data[0x12] != 0:
        raise ValueError('Use a standard Nintendo DS cartridge, without DSi extensions.')
    crc = 0xffff
    for byte in data[:0x15e]:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xa001 if crc & 1 else 0)
    if crc != int.from_bytes(data[0x15e:0x160], 'little'):
        raise ValueError('Nintendo DS header checksum failed.')
    regions = []
    for offset in (32, 48):
        pos, entry, base, length = (int.from_bytes(data[j:j+4], 'little')
                                    for j in range(offset, offset+16, 4))
        ram = [(0x02000000, 0x02400000)]
        if offset == 48:
            ram.append((0x037f8000, 0x03810000))
        if (pos < 512 or (pos | base | length) & 3 or length < 4 or pos + length > len(data)
                or not base <= (entry & ~1) < base + length
                or not any(lo <= base and base + length <= hi for lo, hi in ram)
                or any(pos < end and start < pos + length for start, end in regions)):
            raise ValueError('Invalid Nintendo DS boot program or memory range.')
        if offset == 32 and 0x4000 <= pos < 0x8000 and length < 2048:
            raise ValueError('The Nintendo DS boot program is incomplete.')
        regions.append((pos, pos + length))


def check_cpc_snapshot(data: bytes) -> None:
    """Amstrad V1 snapshots share a suffix with Sinclair snapshots."""
    if (len(data) not in (256 + 65536, 256 + 131072) or data[:8] != b'MV - SNA'
            or data[16] != 1 or data[37] > 2 or data[90] > 15
            or int.from_bytes(data[107:109], 'little') * 1024 != len(data) - 256):
        raise ValueError('Choose a self-contained 64K or 128K Amstrad CPC V1 SNA snapshot.')


def _gx4000(data: bytes) -> None:
    # Caprice places nonempty chunks in encounter order. Admit only
    # consecutive banks, without metadata, gaps or truncated data.
    if (data[:4] != b'RIFF' or data[8:12] != b'AMS!'
            or int.from_bytes(data[4:8], 'little') != len(data) - 8):
        raise ValueError('Choose a GX4000 cartridge with an intact CPR header.')
    start = 12
    for index in range(32):
        size = int.from_bytes(data[start+4:start+8], 'little')
        if (data[start:start+4] != f'cb{index:02}'.encode('ascii')
                or not 0 < size <= 16384 or size % 2):
            break
        start += 8 + size
        if start == len(data):
            return
    raise ValueError('Choose a GX4000 cartridge with up to 32 ordered ROM banks.')


def _check_lutro(data: bytes) -> None:
    """Check a flat ZIP cartridge in memory without extracting paths.

    The engine and Python must agree about every name and size. No split,
    encrypted, data-descriptor, ZIP64, symlink or embedded archive entries.
    Require the game's state API too. The engine checks it again at load.
    """
    import re
    import struct
    import zlib

    error = 'Choose a standard .lutro game with main.lua and built-in save-state support.'
    end = len(data) - 22
    if end < 30 or data[end:end+8] != b'PK\x05\x06\0\0\0\0':
        raise ValueError(error)
    records, count, size, pos, comment = struct.unpack_from('<HHIIH', data, end+8)
    if not records == count or not 0 < count <= 256 or comment or pos + size != end:
        raise ValueError(error)
    def check_extra(field):
        # Time and POSIX owner metadata from standard ZIP writers are
        # ignored. No path aliases, encryption flags or size overrides.
        while field:
            if len(field) < 4:
                raise ValueError(error)
            kind, n = struct.unpack_from('<HH', field)
            if kind not in (0x5455, 0x7875, 0x7855, 0x000a) or n > len(field)-4:
                raise ValueError(error)
            field = field[4+n:]

    names = set()
    area = pos
    cursor = total = 0
    methods = set()
    for _ in range(count):
        if pos + 46 > end or data[pos:pos+4] != b'PK\x01\x02':
            raise ValueError(error)
        flags, method, _, _, checksum, packed, raw, length, extra, note, disk, _, attr, offset = (
            struct.unpack_from('<4H3I5H2I', data, pos+8))
        start = pos + 46
        pos = start + length + extra + note
        total += raw
        if (pos > end or offset != cursor or disk or flags & ~0x806
                or method not in (0, 8) or (method == 0 and packed != raw)
                or attr >> 28 not in (0, 4, 8) or extra > 256 or note or not 0 < length <= 192
                or total > 32*1024*1024 or raw > 8*1024*1024
                or cursor + 30 + length + packed > area
                or data[cursor:cursor+4] != b'PK\x03\x04'
                or data[cursor+4:cursor+28] != data[start-40:start-16]):
            raise ValueError(error)
        filename = data[start:start+length]
        title = filename.decode('utf-8' if flags & 2048 else 'ascii')
        path = title.removesuffix('/')
        local = cursor + 30 + length
        local_extra, = struct.unpack_from('<H', data, cursor+28)
        body = local + local_extra
        if local_extra > 256 or body + packed > area:
            raise ValueError(error)
        check_extra(data[local:body])
        check_extra(data[start+length:pos])
        cursor = body + packed
        if (filename != data[local-length:local] or path.casefold() in names
                or any(not part or part.startswith('.') for part in path.split('/'))
                or any(c in '\\:' or not c.isprintable() for c in path)):
            raise ValueError(error)
        names.add(path.casefold())
        if title.endswith('/'):
            if raw or packed or method or checksum:
                raise ValueError(error)
            continue
        kind = title.rpartition('.')[2].lower()
        if kind not in ('lua', 'txt', 'png', 'bmp', 'wav', 'ogg', 'json', 'csv', 'ttf', 'fnt'):
            raise ValueError(error)
        content = data[body:cursor]
        if method == 8:
            stream = zlib.decompressobj(-15)
            try:
                content = stream.decompress(content, raw + 1)
            except zlib.error as exc:
                raise ValueError(error) from exc
            if not stream.eof or stream.unused_data:
                raise ValueError(error)
        if crc32(content) != checksum or len(content) != raw:
            raise ValueError(error)
        if kind == 'lua':
            if not raw or b'\0' in content or b'\x1b' in content:
                raise ValueError(error)
            content.decode('utf-8')
            for method_name in (b'.serializeSize', b'.serialize', b'.unserialize'):
                if re.search(re.escape(method_name) + rb'\b', content):
                    methods.add(method_name)
        if title == 'main.lua':
            methods.add('main')
    if cursor != area or pos != end or len(methods) != 4:
        raise ValueError(error)


def check_cartridge(suffix: str, data: bytes) -> None:
    limit = SMALL_FORMATS.get(suffix)
    if limit and not 0 < len(data) <= limit:
        raise ValueError('Cartridge size is outside the supported range.')
    if suffix in ('.j64', '.jag'):
        start = int.from_bytes(data[0x404:0x408], 'big') - 0x800000
        if (len(data) < 0x20000 or data[0x400:0x404] != bytes((4,)) * 4
                or data[:2] in (b'\x60\x1a', b'\x60\x1b', b'\x01\x50')
                or start % 2 or not 0x408 <= start <= len(data) - 2):
            raise ValueError('Choose a Jaguar game cartridge with a direct 68000 startup address.')
    elif suffix in ('.pz', '.pzp'):
        # Bound the text and reject unrelated files before native startup.
        # The game's language semantics are up to the isolated interpreter.
        text = data.decode('utf-8-sig')
        if any(ord(c) < 32 and c not in '\n\r\t' for c in text):
            raise ValueError('Expected a plain PuzzleScript text file.')
        headers = iter(('objects', 'legend', 'sounds', 'collisionlayers', 'rules', 'winconditions', 'levels'))
        wanted = next(headers)
        level = False
        for row in text.splitlines():
            if len(row) > 4096:
                raise ValueError('Use a plain PuzzleScript source file.')
            line = row.strip().lower()
            if line == wanted:
                wanted = next(headers, None)
            elif wanted is None and line.strip('=') and not line.startswith('('):
                level = True
        if not level:
            raise ValueError('Choose a complete PuzzleScript game with a level.')
    elif suffix == '.st':
        # Bootable ST floppy. The BPB is little-endian and the boot sum
        # is over big-endian 68000 words, including the final check word.
        def field(offset):
            return int.from_bytes(data[offset:offset + 2], 'little')
        if (len(data) != 737280 or field(11) != 512 or field(19) != 1440
                or field(24) != 9 or field(26) != 2 or not any(data[30:510])):
            raise ValueError('Choose a bootable 720 KiB Atari ST floppy image.')
        if sum(int.from_bytes(data[i:i + 2], 'big') for i in range(0, 512, 2)) & 0xffff != 0x1234:
            raise ValueError('The Atari ST boot checksum failed.')
    elif suffix == '.com':
        # Only self-contained 16-bit programs for the emulated CPU.
        # This is a type check, never a reason to execute on the host.
        if (len(data) < 16 or data.startswith((b'MZ', b'ZM', b'#!', b'\x7fELF', b'PK\x03\x04'))
                or not any(b > 127 for b in data[:2048]) or not any(data[:8])):
            raise ValueError('Choose a standalone DOS COM game in the DOS folder.')
    elif suffix == '.adf':
        # One bootable AmigaDOS double-density floppy. Fold the carry
        # back into the first 32 bits, including the stored check word.
        if (len(data) != 901120 or data[:3] != b'DOS' or data[3] > 7
                or not any(data[12:1024])):
            raise ValueError('Choose a bootable 880 KiB Amiga floppy image.')
        total = 0
        for index in range(0, 1024, 4):
            total += int.from_bytes(data[index:index + 4], 'big')
            total = (total & 0xffffffff) + (total >> 32)
        if total != 0xffffffff:
            raise ValueError('The Amiga boot block checksum failed.')
    elif suffix == '.cas':
        # Single self-starting P2000T BASIC tape. Each 1280-byte record
        # embeds a 32-byte header at byte 48, then 1024 bytes at 256.
        lead = data[48:80]
        total = int.from_bytes(lead[2:4], 'little')
        records = (total + 1023) // 1024
        if (data.startswith(b'FUJI') or int.from_bytes(lead[:2], 'little') != 0x6547 or lead[14:19] != b'BASBN'
                or not total or total > 0xe000 - 0x6547 or len(data) != records * 1280):
            raise ValueError('Choose a complete Philips P2000T BASIC cassette.')
        for i in range(records):
            start = i * 1280 + 48
            h = data[start:start+32]
            if (h[2:4] != h[4:6] or h[2:4] != h[19:21] or h[:21] != lead[:21]
                    or h[31] != records-i):
                raise ValueError('Missing or inconsistent P2000T tape record.')
    elif suffix == '.nx':
        # A LowRes program is plain BASIC followed by optional numbered
        # graphics/sound banks. The core compiles the code again at load.
        import re

        lines = data.decode('ascii').upper()
        program = []
        for line in lines.splitlines():
            if line.lstrip().startswith('#'):
                break
            row = re.sub(r'"[^"]*"', '', line).partition("'")[0]
            row = re.split(r'\bREM\b', row, 1)[0]
            program.append(row)
        code = '\n'.join(program)
        if (any(b < 32 and b not in (9, 10, 13) for b in data)
                or not re.search(r'(?:^|:)[ \t]*GAMEPAD[ \t]+1\b', code, re.M)
                or re.search(r'\b(?:FILES|SAVE|LOAD|KEYBOARD|INPUT|TOUCHSCREEN)\b', code)):
            raise ValueError('Choose a single-player LowRes NX gamepad program with no disk, keyboard or touch controls.')
    elif suffix == '.lutro':
        _check_lutro(data)
    elif suffix == '.vms':
        # A VMU game has executable code at zero and a program header
        # in the second block. A Dreamcast save starts with the header.
        head = data[512:640]
        icons = int.from_bytes(head[64:66], 'little')
        eye = int.from_bytes(head[68:70], 'little')
        if (not 1024 <= len(data) <= 200 * 512 or data[0] != 0x21
                or int.from_bytes(data[1:3], 'big') >= len(data)
                or not head[:16].strip(b' \x00') or any(head[76:96])
                or icons > 3 or eye > 3
                or len(data) < 640 + 512*icons + (0, 8064, 4544, 2048)[eye]):
            raise ValueError('Choose a standalone Dreamcast VMU mini-game with a program header.')
    elif suffix == '.cpr':
        _gx4000(data)
    elif suffix == '.car':
        # Std. 8K/16K and XEGS 32K/64K/128K. Reject 5200 and writable
        # devices even though the same emulator can recognize them.
        sizes = {1: 8, 2: 16, 12: 32, 13: 64, 14: 128}
        kind = int.from_bytes(data[4:8], 'big')
        if (data[:4] != b'CART' or kind not in sizes or len(data) != 16 + sizes[kind]*1024
                or int.from_bytes(data[8:12], 'big') != sum(data[16:])):
            raise ValueError('Use an intact standard or XEGS Atari 8-bit cartridge with a CAR header.')
    elif suffix in _N64_HEADERS:
        # Keep the exact source bytes and byte order for the core. Do not
        # accept an archive, disk image, or arcade set by its extension.
        if (len(data) < 4096 or len(data) % 4 or data[:4] != _N64_HEADERS[suffix]
                or not any(data[64:4096])):
            raise ValueError('Choose a Nintendo 64 cartridge in its original byte order.')
    elif suffix == '.nds':
        _dual_screen(data)
    elif suffix == '.vec':
        # Require the cartridge identifier and a bounded, terminated
        # title table, followed by the executable program.
        first = data.find(b'\x80', 5, 64)
        if data[:5] != b'g GCE' or first < 5:
            raise ValueError('Choose a Vectrex game with a cartridge header.')
        cursor = first + 3
        while cursor < len(data) and data[cursor]:
            stop = data.find(b'\x80', cursor + 4, min(1024, cursor + 260))
            if stop < 0:
                raise ValueError('The Vectrex cartridge title is incomplete.')
            cursor = stop + 1
        if len(data) <= cursor + 1 or (len(data) > 32768 and len(data) != 65536):
            raise ValueError('Choose a complete, standard Vectrex cartridge.')
    elif suffix == '.sc':
        # Avoid treating ordinary scripts as SC-3000 program cartridges.
        if (len(data) not in (8192, 16384, 24576, 32768, 49152)
                or b'\0' not in data or not any(b > 127 for b in data[:512])):
            raise ValueError('Choose a standard binary Sega SC-3000 cartridge.')
    elif suffix == '.exe':
        # PS-X homebrew only. The guest program is read as a cartridge.
        # No host process ever executes a file with this extension.
        if (len(data) < 4096 or len(data) % 2048 or data[:8] != b'PS-X EXE'
                or any(data[8:16])):
            raise ValueError('Only a standalone PlayStation PS-X EXE program can be played here.')
        entry = int.from_bytes(data[16:20], 'little')
        start = int.from_bytes(data[24:28], 'little')
        size = int.from_bytes(data[28:32], 'little')
        if (size != len(data) - 2048 or start % 4 or entry % 4
                or not 0x80010000 <= start <= entry < start + size <= 0x80200000):
            raise ValueError('The PS-X program or its memory map is incomplete.')
    elif suffix == '.prg':
        if commodore_program(data) != 0x0801:
            raise ValueError('Choose a Commodore 64 BASIC program.')
    elif suffix == '.crt':
        # This extension is also used by certificates and C64 cartridges.
        if len(data) != 16384 or data[:4] != b'MOPS':
            raise ValueError('Choose a 16 KiB Videoton TVC rear cartridge with the MOPS header.')
    elif suffix == '.m5':
        entry = int.from_bytes(data[-2:], 'big')
        if len(data) != 16384 or not 0xb000 <= entry < 0xeffe:
            raise ValueError('Choose a standalone 16 KiB MO5 cartridge with its startup vector.')
    elif suffix in ('.mx1', '.mx2'):
        # Plain memory-mapped cartridge with an executable header, no disk,
        # BASIC, SRAM mapper or external system assets.
        entry = int.from_bytes(data[2:4], 'little')
        if (len(data) not in (8192, 16384, 32768) or data[:2] != b'AB'
                or not 0x4000 <= entry < 0x4000 + len(data)):
            raise ValueError('Choose a self-contained MSX cartridge with an 8, 16 or 32 KiB headered ROM.')
    elif suffix == '.p':
        # ZX81 program image from VERSN to the end of user variables.
        first = int.from_bytes(data[3:5], 'little')
        variables = int.from_bytes(data[7:9], 'little')
        edit = int.from_bytes(data[11:13], 'little')
        if (not 0x407d <= first < variables < edit == 0x4009 + len(data)
                or data[first - 0x4009] != 0x76 or data[-1] != 0x80):
            raise ValueError('Choose a complete ZX81 program for a 16 KiB machine.')
    elif suffix == '.sna':
        # Spectrum 48K snapshots save the PC on the Z80 stack.
        # Check both bytes can be popped from the image without wrapping.
        stack = int.from_bytes(data[23:25], 'little')
        if (len(data) != 27 + 49152 or data[25] > 2 or data[26] > 7
                or not 0x4000 <= stack <= 0xfffe or data[:8] == b'MV - SNA'):
            raise ValueError('Choose a self-contained 48K Spectrum SNA snapshot.')
    elif suffix == '.p8':
        _pico8(data)
    elif suffix == '.gtr':
        # The flash-only mapper stores writes in a sidecar. Only EEPROM
        # cartridges and SAVE boards have a complete managed save path.
        battery = len(data) == 2**21 and data[-16:-12] == b'SAVE'
        if not battery and len(data) not in (8192, 32768):
            raise ValueError('Choose an 8/32 KiB GameTank game or a 2 MiB SAVE cartridge.')
        reset = int.from_bytes(data[-4:-2], 'little')
        if reset < (0xc000 if battery else 0x8000):
            raise ValueError('GameTank reset does not point to ROM.')
    elif suffix == '.myv':
        if len(data) not in (8192, 16384, 24576):
            raise ValueError('Choose an 8, 16 or 24 KiB My Vision cartridge.')
    elif suffix == '.min':
        if len(data) <= 0x2102 or data[0x2100:0x2102] != b'MN':
            raise ValueError('Choose a Pokémon Mini game with a cartridge header.')
    elif suffix == '.uze':
        body = data[512:]
        if (not body or data[:8] != b'UZEBOX\x01\x00' or len(body) % 2 or data[338]
                or int.from_bytes(data[8:12], 'little') != len(body)
                or int.from_bytes(data[334:338], 'little') != crc32(body)):
            raise ValueError('Choose an intact ATmega644P Uzebox cartridge for a standard controller.')
    elif suffix in ('.ngp', '.ngc', '.ngpc', '.npc'):
        pc = int.from_bytes(data[28:31], 'little')
        start = pc - 0x200000 if pc < 0x400000 else pc - 0x600000 if pc >= 0x800000 else -1
        if not (64 <= start < len(data) <= 4 * 1024 * 1024):
            raise ValueError('Choose a Neo Geo Pocket cartridge with a valid startup address.')
        if data[35] != (0 if suffix == '.ngp' else 16):
            raise ValueError('Use .ngp for monochrome or .ngc, .ngpc or .npc for a color cartridge.')
    elif suffix == '.smd':
        _interleaved_genesis(data)
    elif suffix == '.bin':
        if not genesis_cartridge(data[:512], len(data)):
            raise ValueError('This .bin lacks a supported Genesis cartridge header. Disc tracks cannot be played here.')
    elif suffix in ('.unf', '.unif'):
        if len(data) <= 32 or not data.startswith(b'UNIF'):
            raise ValueError('Choose a Nintendo UNIF cartridge file.')
    elif suffix == '.sg':
        if not 1024 <= len(data) <= 1024 * 1024:
            raise ValueError('Choose an SG-1000 cartridge no larger than 1 MiB.')
    elif suffix == '.a52':
        if len(data) not in {n * 1024 for n in (4, 8, 16, 32, 40, 64, 128, 256, 512)}:
            raise ValueError('Choose an Atari 5200 cartridge without a container header.')
    elif suffix == '.lnx':
        _lynx(data)
    elif suffix == '.hex':
        _arduboy(data)
    elif suffix in ('.wasm', '.uw8'):
        _wasm_cart(data, micro=suffix == '.uw8')
    elif suffix == '.sv':
        if len(data) % 16384 or int.from_bytes(data[-4:-2], 'little') < 0x8000:
            raise ValueError('Choose a complete Supervision cartridge with a valid reset vector.')
    elif suffix == '.32x':
        # The two SH-2s share a 256 KiB SDRAM. Check the initial transfer
        # before the core can use its length and offsets.
        source = int.from_bytes(data[0x3d4:0x3d8], 'big')
        target = int.from_bytes(data[0x3d8:0x3dc], 'big')
        count = int.from_bytes(data[0x3dc:0x3e0], 'big')
        if (len(data) < 0x400 or not data[0x100:0x110].startswith(b'SEGA')
                or (source | target | count) & 3 or source + count > len(data)
                or target + count > 256 * 1024 or not count):
            raise ValueError('Choose a Sega 32X cartridge with a valid startup header.')


def _pico8(data: bytes) -> None:
    # Mirror the text parser, including trailing whitespace. Reject side
    # files and malformed or excess rows before native array indexing.
    lines = data.split(b'\n')
    if (len(lines) < 4 or b'\x00' in data or b'#include' in data
            or not lines[0].rstrip().startswith(b'pico-8 cartridge')
            or not lines[1].startswith(b'version ') or not lines[1][8:].rstrip().isdigit()
            or lines[2].rstrip(b' \r') != b'__lua__'):
        raise ValueError('Choose a self-contained PICO-8 text cartridge (.p8).')
    limits = {b'__gfx__': (128, 128), b'__label__': (128, 128),
              b'__map__': (32, 256), b'__gff__': (2, 256),
              b'__music__': (64, 11), b'__sfx__': (64, 168)}
    section = None
    seen = set()
    rows = code = 0
    if not lines[-1]:
        lines.pop()
    for raw in lines[3:]:
        line = raw.rstrip(b' \r')
        if not line and section is None:
            continue
        if line.startswith(b'__') and len(line) > 2:
            if line not in limits or line in seen:
                raise ValueError('PICO-8 cartridge has an unsupported or repeated section.')
            section, rows = line, 0
            seen.add(section)
        elif section is None:
            code += len(line) + 1
        else:
            rows += 1
            count, length = limits[section]
            digits = line
            if section == b'__music__' and line[2:3] == b' ':
                digits = line[:2] + line[3:]
            if (rows > count or len(line) != length
                    or (section == b'__music__' and len(digits) != 10)
                    or any(c not in b'0123456789abcdefABCDEF' for c in digits)):
                raise ValueError('Check the graphics or sound data in this PICO-8 cartridge.')
    if not 1 <= code <= 131072:
        raise ValueError('PICO-8 cartridge code is empty or too large.')


def _lynx(data: bytes) -> None:
    # Handy checks BS93 first, even for names ending in .lnx. Confine
    # these self-contained programs to addressable RAM, including the header.
    if data[6:10] == b'BS93':
        base = int.from_bytes(data[2:4], 'big') - 10
        length = int.from_bytes(data[4:6], 'big')
        if 10 < length == len(data) and base >= 0 and base + length <= 65536:
            return
        raise ValueError('Invalid Atari Lynx homebrew load address or size.')
    if len(data) < 64 or data[:4] != b'LYNX' or data[8:10] != b'\1\0':
        raise ValueError('Choose a version 1 Atari Lynx cartridge or BS93 program.')
    first, second = (int.from_bytes(data[i:i+2], 'little') for i in (4, 6))
    banks = {256, 512, 1024, 2048}
    if (first not in banks or (second and second not in banks) or data[58] > 2
            or data[59] > 1 or (data[60] & 0x7f) > 5
            or len(data) != 64 + 256 * (first + second) * (1 + data[59])):
        raise ValueError('Invalid Atari Lynx cartridge layout.')
