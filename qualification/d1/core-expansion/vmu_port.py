# SPDX-License-Identifier: GPL-3.0-or-later
"""Standalone, volatile Dreamcast VMU game adapter for pinned VeMUlator.

Only load a validated VMS program. No BIOS, memory card, disk image or
real-time writeback. Emulated flash persists inside user-requested save states.
State reads check the complete record before applying any changes.
"""

import re


def _fields(names):
    return ''.join(f'    FIELD({key});\n' for key in names.split())


_CLOCK = '    RANGE(double, frequency, x==100000 || x==50000 || x==5461 || x==2730);\n'

_METHODS = {
    'ram': _fields('T1LC_Temp T1HC_Temp') + '''
    RANGE(uint16_t, T1RL_data, x <= 255);
    RANGE(uint16_t, T1RH_data, x <= 255);
    if (!item(s, data, 1024) || !item(s, wram, 512) ||
        !item(s, xram0, 124) || !item(s, xram1, 124) ||
        !item(s, xram2, 124)) return false;
''',
    'cpu': _CLOCK + '''
    RANGE(size_t, PC, x <= 65535);
    RANGE(int, state, x == 1);
    RANGE(int, EXTOld, x == 0 || x == 1);
    RANGE(int, EXTNew, x == 0 || x == 1);
    RANGE(int, currentInterrupt, x >= 0 && x <= 10);
    FLAG(P3_taken);
    FLAG(interruptsMasked);
    /* Only active interrupt numbers, never the C++ vector object. */
    int depth = interruptLevel;
    if (s->in) {
        if (s->left < sizeof(depth)) return false;
        memcpy(&depth, s->in, sizeof(depth));
    } else if (interruptQueue.size() != static_cast<size_t>(depth)) return false;
    if (depth < 0 || depth > 64) return false;
    FIELD(depth);
    if (s->apply) {
        interruptLevel = depth;
        interruptQueue.resize(depth);
    }
    for (int i = 0; i < depth; ++i) {
        int code = s->in ? 0 : interruptQueue[i];
        RANGE(int, code, x >= 0 && x <= 10);
        if (s->apply) interruptQueue[i] = code;
    }
''',
    'flash': '''
    if (IsRealFlash || IsSaveEnabled || flashWriter || !item(s, data, 131072)) return false;
''',
    'interrupts': _fields('Reset INT0 INT1 INT2 INT3 T0HOV T1HLOV SIO0 SIO1 RFB P3_data')
                  + '    FLAG(P3_Taken);\n',
    't0': '''
    RANGE(int, TRLStarted, x == 0 || x == 1);
    RANGE(int, TRHStarted, x == 0 || x == 1);
    RANGE(double, TRL_data, isfinite(x) && x >= 0 && x <= 255);
    RANGE(double, TRH_data, isfinite(x) && x >= 0 && x <= 255);
''',
    't1': '''
    RANGE(int, TRLStarted, x == 0 || x == 1);
    RANGE(int, TRHStarted, x == 0 || x == 1);
''',
    'basetimer': '''
    RANGE(double, BTR, isfinite(x) && x >= 0 && x <= 16384);
''',
    'audio': _CLOCK + '''
    RANGE(int, T1LR_reg, x >= 0 && x <= 255);
    RANGE(int, T1LC_reg, x >= 0 && x <= 255);
    FLAG(IsEnabled);
    RANGE(unsigned, audioCarry, x < FPS);
    RANGE(double, phase, isfinite(x) && x >= 0 && x < 1);
''',
    'vmu': '''
    if (BIOSExists) return false;
    RANGE(byte, prescaler, x <= 1);
    RANGE(int, pcount, x >= 0 && x <= 256);
    RANGE(int, oldPRR, x >= 0 && x <= 255);
    RANGE(int, OSC, x == 0 || x == 1);
    RANGE(int, OCR_old, x >= 0 && x <= 255);
    FLAG(inSleepState);
    FLAG(enableSound);
    FLAG(useT1ELD);
    return ram->checkpoint(s) && cpu->checkpoint(s) && flash->checkpoint(s) &&
           intHandler->checkpoint(s) && t0->checkpoint(s) && t1->checkpoint(s) &&
           baseTimer->checkpoint(s) && audio->checkpoint(s);
''',
}

_API = r'''
static bool transfer(struct cursor *s) {
    uint8_t sig[] = "RV.VMS.1";
    if (!vmu || (s->in && memcmp(sig, s->in, sizeof(sig)))) return false;
    FIELD(sig);
    if (!vmu->checkpoint(s)) return false;
    if (s->in) {
        for (size_t i = 0; i < s->left; ++i)
            if (s->in[i]) return false;
    } else {
        memset(s->out, 0, s->left);
    }
    return true;
}

RETRO_API size_t retro_serialize_size(void) { return RV_SPACE; }
RETRO_API bool retro_serialize(void *data, size_t size) {
    if (!data || size != RV_SPACE) return false;
    struct cursor s = {static_cast<uint8_t *>(data), NULL, size, false};
    return transfer(&s);
}
RETRO_API bool retro_unserialize(const void *data, size_t size) {
    if (!data || size != RV_SPACE) return false;
    struct cursor verify = {NULL, static_cast<const uint8_t *>(data), size, false};
    struct cursor apply = verify;
    apply.apply = true;
    return transfer(&verify) && transfer(&apply);
}
'''

_LOAD = '''
RETRO_API bool retro_load_game(const struct retro_game_info *game)
{
    if (!game || !game->path || !vmu || !frameBuffer || romData) return false;
    const char *ext = strrchr(game->path, '.');
    enum retro_pixel_format fmt = RETRO_PIXEL_FORMAT_RGB565;
    if (!ext || strcmp(ext, ".vms") ||
        !environment_cb(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, &fmt)) return false;
    struct retro_variable var = {"enable_flash_write", NULL};
    if (!environment_cb(RETRO_ENVIRONMENT_GET_VARIABLE, &var) ||
        !var.value || strcmp(var.value, "disabled")) return false;
    RFILE *f = rfopen(game->path, "rb");
    if (!f) return false;
    int64_t length = rfseek(f, 0, SEEK_END) == 0 ? rftell(f) : -1;
    bool ok = length >= 1024 && length <= 200 * 512 && rfseek(f, 0, SEEK_SET) == 0;
    if (ok) {
        romData = static_cast<byte *>(malloc(length));
        ok = romData != NULL;
        for (int64_t i = 0; ok && i < length; ++i) {
            int c = rfgetc(f);
            if (c < 0) ok = false;
            else romData[i] = static_cast<byte>(c);
        }
    }
    if (rfclose(f) != 0 || !ok) return false;
    vmu->flash->loadROM(romData, length, 1, game->path, false);
    vmu->startCPU();
    return true;
}
'''

_AUDIO = r'''
    /* Always emit a full frame, including silent periods. Retain the
       fractional divider across frames to keep 32768 Hz at 60 Hz video. */
    audioCarry += SAMPLE_RATE;
    unsigned count = audioCarry / FPS;
    audioCarry %= FPS;
    double ticks = 256 - T1LR_reg;
    double step = frequency / (ticks * SAMPLE_RATE);
    double duty = (T1LC_reg - T1LR_reg) / ticks;
    for (unsigned i = 0; i < count; ++i) {
        int16_t amplitude = 0;
        if (IsEnabled && step < 0.5 && duty > 0 && duty < 1) {
            amplitude = phase < duty ? -8192 : 8192;
            phase += step;
            if (phase >= 1) phase -= 1;
        }
        sampleArray[i * 2] = sampleArray[i * 2 + 1] = amplitude;
    }
    audio_cb(sampleArray, count);
}

'''


def prepare(directory, substitute, scalar):
    header = directory/'rv_state.h'
    if header.exists() or scalar.count('RV_SPACE 65536') != 1:
        raise ValueError('Unexpected VMU state cursor')
    header.write_text(scalar.replace('RV_SPACE 65536', 'RV_SPACE 139264'))

    def edit(filename, change):
        before = (directory/filename).read_bytes()
        after = change(before.decode()).encode()
        if before == after:
            raise ValueError(filename)
        substitute(filename, before, after)

    def sub(file, old, new):
        def change(text):
            if text.count(old) != 1:
                raise ValueError((file, old))
            return text.replace(old, new)
        edit(file, change)

    def section(file, start, end, new):
        source = (directory/file).read_bytes().decode()
        i = source.index(start)
        sub(file, source[i:source.index(end, i)], new)

    # RAM is initially zero. All VMU bus accesses are bounded even when a
    # program writes a nonzero LCD start address or wraps a branch.
    for file in ('ram.cpp', 'flash.cpp', 'rom.cpp'):
        edit(file, lambda text: re.sub(
            r'new (byte|size_t)\[([0-9a-fx]+)\];', r'new \1[\2]();', text))
    edit('ram.cpp', lambda text: re.sub(r'(xram[012])\[(x?address) - 0x180\]',
                                         r'\1[(\2 - 0x180) % 124]', text)
         .replace('data[adr]', 'data[adr & 1023]')
         .replace('data[address]', 'data[address & 1023]'))
    edit('flash.cpp', lambda text: text.replace('data[address]', 'data[address & 0x1ffff]'))
    edit('rom.cpp', lambda text: text.replace('data[address]', 'data[address & 0xffff]'))
    sub('flash.cpp', 'IsRealFlash   = true;', 'flashWriter = NULL;\n\tIsRealFlash   = true;')
    sub('flash.cpp', 'if(flashWriter)', '''delete[] userData;
    delete[] directory;
    delete[] FAT;
    delete[] rootBlock;
    delete[] data;
    if(flashWriter)''')
    sub('flash.cpp', 'for(j = 0; j < romSize; j++)\n      data[j] = romData[j];',
        'for(j = 0; j < 0x20000; ++j) data[j] = romData[j];\n   delete[] romData;')
    sub('cpu.cpp', '++instructionCount;', 'PC &= 0xffff;')
    sub('cpu.cpp', 'int interruptReturned = interruptQueue.back();',
        'if (interruptQueue.empty()) { state = 0; return 0; }\n'
        '        int interruptReturned = interruptQueue.back();')
    sub('cpu.cpp', 'void VE_VMS_CPU::processInterrupts()\n{',
        'void VE_VMS_CPU::processInterrupts()\n{\n'
        '    if (interruptQueue.size() >= 64) { state = 0; return; }')
    sub('cpu.cpp', 'interruptLevel = 0;', 'interruptQueue.reserve(64);\n    interruptLevel = 0;')
    # Long-running counter increments must not overflow signed integers.
    sub('vmu.cpp', 'else ccount++;', 'else if (BIOSExists) ++ccount;')
    sub('vmu.cpp', '--cycles_left;', 'if (cycles_left > 0) --cycles_left;')
    for file in ('t0.cpp', 't1.cpp'):
        edit(file, lambda text: text.replace('TRLStarted++ == 0', 'TRLStarted == 0 && (TRLStarted = 1)')
             .replace('TRHStarted++ == 0', 'TRHStarted == 0 && (TRHStarted = 1)')
             .replace('TRHStarted++;', 'TRHStarted = 1;'))
    # The 8-bit timers need a carry bit until the overflow checks run.
    edit('ram.h', lambda text: text.replace('byte T1RL_data;', 'uint16_t T1RL_data;')
         .replace('byte T1RH_data;', 'uint16_t T1RH_data;'))
    sub('audio.h', 'int T1LR_reg;', 'unsigned audioCarry = 0;\n    double phase = 0;\n    int T1LR_reg;')
    sub('audio.h', 'retro_audio_sample_t &audio_cb', 'retro_audio_sample_batch_t &audio_cb')
    sub('main.cpp', 'generateSignal(audio_cb);', 'generateSignal(audio_batch_cb);')
    section('audio.cpp', 'void VE_VMS_AUDIO::generateSignal(', 'void VE_VMS_AUDIO::setAudioFrequency(',
            'void VE_VMS_AUDIO::generateSignal(retro_audio_sample_batch_t &audio_cb)\n{\n' + _AUDIO)
    section('main.cpp', 'RETRO_API bool retro_load_game(',
            'RETRO_API bool retro_load_game_special(', _LOAD)
    section('main.cpp', 'if(vmu->ram->readByte_RAW(MCR)', '//Audio',
            '''if (!(vmu->ram->readByte_RAW(MCR) & 8))
        memset(frameBuffer, 0xff, SCREEN_WIDTH * SCREEN_HEIGHT * sizeof(uint16_t));
    video_cb(frameBuffer, SCREEN_WIDTH, SCREEN_HEIGHT, SCREEN_WIDTH * 2);
    ''')
    # The machine halting or an unexpected queue depth must not generate
    # a successful frame with a stale viewport.
    sub('main.cpp', 'vmu->video->drawFrame(frameBuffer);',
        'if (!vmu->cpu->state) return;\n    vmu->video->drawFrame(frameBuffer);')
    methods = ['#include "rv_state.h"']
    for unit, code in _METHODS.items():
        klass = re.search(r'^class (\w+)\s*\{', (directory/(unit+'.h')).read_text(), re.M)[1]
        sub(unit + '.h', 'public:', 'public:\n    bool checkpoint(struct cursor *s);')
        body = code + ('' if unit == 'vmu' else '    return true;\n')
        methods.append('bool ' + klass + '::checkpoint(struct cursor *s) {\n' + body + '}\n')
    section('main.cpp', 'RETRO_API size_t retro_serialize_size(',
            'RETRO_API void retro_cheat_reset(', '\n'.join(methods) + _API)
    return header
