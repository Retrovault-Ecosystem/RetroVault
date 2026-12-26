"""Original 0BSD Pokémon Mini cartridge, including power-button EEPROM commit."""


def make_rom():
    # MINX code begins immediately after the cartridge signature. The
    # virtual console supplies the interrupt-masked FreeBIOS startup.
    rom = bytearray(0x2100) + b'MN'
    jumps = []
    labels = {}

    def op(*code):
        rom.extend(code)

    def put(port, value):
        op(0xdd, port, value)

    def branch(code, label):
        jumps.append((len(rom), label))
        op(code, 0, 0)

    def display(bits):
        for row in range(8):
            for cmd in (0xb0 + row, 0x00, 0x10):
                put(0xfe, cmd)
            for x in range(2):
                op(0xb1, 48)
                put(0xff, 255 if bits[2 * (row // 4) + x] == '1' else 0)
                op(0x89, 0xe7, 0xfb)

    def stop():
        put(0x60, 12)
        put(0x61, 8)
        put(0x61, 12)

    def send(byte):
        # MSB first, ninth clock for the acknowledgment.
        for i in range(7, -2, -1):
            pin = 4 if i >= 0 and byte & (1 << i) else 0
            for output in (0, pin, pin | 8):
                put(0x61, output)

    def address(offset):
        put(0x61, 12)
        put(0x60, 12)
        put(0x61, 8)
        for b in (0xa0, 0, offset):
            send(b)

    def wait(mask):
        for pressed in (True, False):
            top = len(rom)
            op(0xdc, 0x52, 0x80)
            branch(0xee, 'off')
            op(0xdc, 0x52, mask)
            op(0xe7 if pressed else 0xe6, (top - len(rom) - 1) & 255)

    op(0x9f, 0xc0, 0xb4, 0x20)
    for port, value in ((0x80, 0), (0xfe, 0xaf), (0xfe, 0xa4), (0xfe, 0xa6),
                        (0x19, 0x20), (0x1d, 0), (0x1c, 10), (0x4a, 27),
                        (0x4b, 1), (0x4c, 142), (0x4d, 0), (0x48, 0x86),
                        (0x70, 0), (0x71, 1)):
        put(port, value)
    address(0)
    for value in (0, 4, 12, 8):
        put(0x61, value)
    send(0xa1)
    put(0x61, 0)
    put(0x60, 8)
    put(0x61, 8)
    op(0xdc, 0x61, 4)
    branch(0xee, 'resume')
    stop()
    display('1000')
    branch(0xf3, 'ready')
    labels['resume'] = len(rom)
    stop()
    display('0110')
    labels['ready'] = len(rom)
    wait(2)
    display('0100')
    wait(1)
    address(0)
    send(1)
    stop()
    display('0010')
    wait(2)
    display('0001')
    wait(2)
    display('1001')
    labels['standby'] = len(rom)
    op(0xdc, 0x52, 0x80)
    branch(0xef, 'standby')
    labels['off'] = len(rom)
    # Only the virtual power button writes byte one. Capturing before
    # terminal power-off would leave this at the erased value of $ff.
    address(1)
    send(0x5a)
    stop()
    op(0xce, 0xae)
    for offset, target in jumps:
        rom[offset+1:offset+3] = (labels[target] - offset - 2).to_bytes(2, 'little', signed=True)
    return bytes(rom.ljust(32768, b'\0'))
