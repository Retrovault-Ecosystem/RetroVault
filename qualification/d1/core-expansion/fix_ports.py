# SPDX-License-Identifier: GPL-2.0-only
"""Frame-boundary serialization adapters for the pinned FIX94 cores.

The index tables are part of an individual build. They only refer to the
core's own lookup tables, including the current micro-operation inside a
partially executed instruction. Never persist a host address, VFS handle,
sample queue or callback. The frontend also binds each state to the exact
runtime, executable and cartridge.
"""

import re


def fields(names, flags=''):
    return ''.join(f'    {macro}({name});\n' for macro, group in
                   [('FIELD', names), ('FLAG', flags)] for name in group.split())


def machine_api(names, magic):
    return (''.join(f'bool rv_{x}(struct cursor *s);\n' for x in names)
            + 'static bool rv_checkpoint(struct cursor *s) {\n'
            + f'    const uint8_t tag[] = "{magic}";\n'
            + '''    uint8_t header[sizeof(tag)];
    memcpy(header, tag, sizeof(tag));
    if (s->in && memcmp(s->in, tag, sizeof(tag))) return false;
    FIELD(header);
'''
            + ''.join(f'    if (!rv_{x}(s)) return false;\n' for x in names)
            + '''    if (s->in) {
        for (size_t i = 0; i < s->left; ++i)
            if (s->in[i]) return false;
    } else {
        memset(s->out, 0, s->left);
    }
    return true;
}
size_t retro_serialize_size(void) { return RV_SPACE; }
bool retro_serialize(void *data, size_t size) {
    if (!data || size != RV_SPACE) return false;
    struct cursor s = {data, NULL, size, false};
    return rv_checkpoint(&s);
}
bool retro_unserialize(const void *data, size_t size) {
    if (!data || size != RV_SPACE) return false;
    struct cursor verify = {NULL, data, size, false};
    struct cursor restore = {NULL, data, size, true};
    return rv_checkpoint(&verify) && rv_checkpoint(&restore);
}
''')


_GB = {
    'main': fields('mainClock memClock') + '''
    RANGE(uint8_t, cpuTimer, x == 1 || x == 3);
''',
    'input': fields('inValReads') + '''
    RANGE(uint8_t, modeSelect, x <= 3);
''',
    'mbc': fields('', 'RamIOAllowed bankUsed extMemEnabled extSelect') + '''
    if (extTotalSize != 8192 || rtcUsed || extMask) return false;
    RANGE(uint16_t, cBank, x <= bankMask);
    RANGE(uint16_t, extBank, x == 0);
    if (!item(s, Ext_Mem, 8192)) return false;
''',
    'mem': fields('''Main_Mem High_Mem memLastVal irReq serialReg serialCtrlReg
        irqEnableReg irqFlagsReg genericReg divRegVal timerReg timerRegVal timerResetVal
        timerRegBit sioTimerRegClock sioTimerRegTimer sioBitsTransfered
        cgbDmaSrc cgbDmaDst cgbDmaLen memDmaClock''',
        'timerPrevTicked cgbDmaActive cgbDmaHBlankMode timerRegEnable sioTimerRegEnable') + '''
    RANGE(uint8_t, cgbMainBank, x >= 1 && x <= 7);
''',
    'ppu': fields('''PPU_Reg PPU_OAM PPU_OAM2 PPU_VRAM PPU_CGB_BGPAL PPU_CGB_OBJPAL
        ppuLineMatch ppuCgbBgPalPos ppuCgbObjPalPos''',
        'ppuFrameDone ppuVBlank ppuVBlankTriggered ppuHBlank ppuHBlankTriggered ppuHadIRQs') + '''
    RANGE(uint32_t, ppuClock, x < 456);
    RANGE(uint8_t, ppuMode, x <= 3);
    RANGE(uint8_t, ppuDots, x <= 160);
    RANGE(uint8_t, ppuLines, x < 154);
    RANGE(uint8_t, ppuOAMpos, x <= 40);
    RANGE(uint8_t, ppuOAM2pos, x <= 10);
    RANGE(uint8_t, ppuCgbBank, x <= 1);
''',
    'apu': fields('''APU_IO_Reg freq1 freq2 wavFreq noiseFreq noiseShiftReg p1LengthCtr
        p2LengthCtr noiseLengthCtr wavLinearCtr wavLengthCtr modeCurCtr p1freqCtr
        p2freqCtr wavFreqCtr noiseFreqCtr lastHPOutLeft lastHPOutRight lastLPOutLeft
        lastLPOutRight curP1Out curP2Out curWavOut curNoiseOut p1Sweep.pfreq''',
        '''p1haltloop p2haltloop wavhaltloop noisehaltloop p1dacenable p2dacenable
        wavdacenable noisedacenable p1enable p2enable wavenable noiseenable soundEnabled
        noiseMode1 wavEqual p1Sweep.enabled p1Sweep.negative p1Sweep.inNegative''') + '''
    RANGE(uint8_t, wavCycle, x < 32);
    RANGE(uint8_t, modePos, x < 8);
    RANGE(uint8_t, p1Cycle, x < 8);
    RANGE(uint8_t, p2Cycle, x < 8);
    RANGE(uint8_t, wavVolShift, x <= 4);
    RANGE(uint8_t, p1Sweep.period, x <= 8);
    RANGE(uint8_t, p1Sweep.divider, x <= 8);
    RANGE(uint8_t, p1Sweep.shift, x < 8);
    envelope_t *envs[] = {&p1Env, &p2Env, &noiseEnv};
    for (int i = 0; i < 3; i++) {
        envelope_t *env = envs[i];
        FLAG(env->modeadd);
        RANGE(uint8_t, env->vol, x <= 15);
        RANGE(uint8_t, env->curVol, x <= 15);
        RANGE(uint8_t, env->period, x <= 8);
        RANGE(uint8_t, env->divider, x <= 8);
    }
    const uint8_t **seq[] = {&p1seq, &p2seq};
    for (int i = 0; i < 2; ++i) {
        uint8_t id = 0;
        while (id < 4 && *seq[i] != pulseSeqs[id]) ++id;
        RANGE(uint8_t, id, x < 4);
        if (s->apply) *seq[i] = pulseSeqs[id];
    }
''',
    'cpu': fields('sp pc cpuTmp16 a b c d e f h l cpuTmp sub_in_val curInstr cpu_oam_dma_addr',
        '''cpuCgbSpeed cpuDoStopSwitch cpu_oam_dma cpu_oam_dma_running cpu_oam_dma_started
        cpuDmaHalt irqEnable cpuHaltLoop cpuStopLoop cpuHaltBug cpuPrevInAny''') + '''
    RANGE(uint8_t, cpuAddSpeed, x == 1 || x == 2);
    RANGE(uint8_t, cpu_oam_dma_pos, x <= 0xa0);
    static const struct { const uint8_t *p; uint8_t length; } ops[] = {
        @ACTIONS@
    };
    static const cpu_action_t extended[] = {
        cpuRLC, cpuRRC, cpuRL, cpuRR, cpuSLA, cpuSRA, cpuSWAP, cpuSRL,
        cpuBIT, cpuRES, cpuSET
    };
    const size_t count = sizeof(ops)/sizeof(ops[0]);
    const size_t funcs = 256 + sizeof(extended)/sizeof(extended[0]);
    uint16_t op = 0, index = 0;
    if (s->in) {
        if (s->left < sizeof(op) + sizeof(index)) return false;
        memcpy(&op, s->in, sizeof(op));
        memcpy(&index, s->in + sizeof(op), sizeof(index));
    } else {
        while (op < count && cpu_action_arr != ops[op].p) ++op;
        while (index < funcs && cpu_action_func !=
               (index < 256 ? cpu_actions_arr[index] : extended[index-256])) ++index;
    }
    if (op >= count || index >= funcs) return false;
    cpu_action_t next = index < 256 ? cpu_actions_arr[index] : extended[index-256];
    if (!next) return false;
    FIELD(op);
    FIELD(index);
    RANGE(uint8_t, cpu_arr_pos, x < ops[op].length);
    if (s->apply) {
        cpu_action_arr = ops[op].p;
        cpu_action_func = next;
    }
''',
}


def prepare(directory, substitute, name, scalar):
    def replace(file, old, new):
        substitute(file, old.encode(), new.encode())

    header = directory/'rv_state.h'
    if header.exists() or scalar.count('RV_SPACE 65536') != 1:
        raise ValueError('Unexpected state cursor')
    header.write_text(scalar.replace('RV_SPACE 65536', 'RV_SPACE 131072'))
    if name == 'fixgb':
        devices = prepare_gb(directory, replace)
    elif name == 'fixnes':
        devices = prepare_nes(directory, replace)
    else:
        raise ValueError(name)

    front = 'libretro/libretro.c'
    replace(front, 'environ_cb = cb;', '''environ_cb = cb;
   static const struct retro_variable empty[] = {{NULL, NULL}};
   cb(RETRO_ENVIRONMENT_SET_VARIABLES, (void *)empty);''')
    for device, code in devices.items():
        file = device + '.c'
        source = (directory/file).read_bytes()
        suffix = ('\n#include "rv_state.h"\n'
                  + 'bool rv_' + device + '(struct cursor *s) {\n'
                  + code + '    return true;\n}\n')
        substitute(file, source, source + suffix.encode())
    source = (directory/front).read_text()
    start = source.index('size_t retro_serialize_size(void)')
    end = source.index('void retro_cheat_reset(void)', start)
    replace(front, source[start:end],
            '#include "rv_state.h"\n' + machine_api(devices, f'RV-{name}-1') + '\n')
    return header


def prepare_gb(directory, replace):
    devices = dict(_GB)
    cpu = (directory/'cpu.c').read_text()
    actions = re.findall(r'static const uint8_t (cpu_\w+_arr)\[', cpu)
    devices['cpu'] = devices['cpu'].replace(
        '@ACTIONS@', ',\n        '.join('{' + p + ', sizeof(' + p + ')}' for p in actions))
    # The only admitted MBC1 RAM size is exactly one bank. The upstream
    # mask selects an extra 8 KiB that would never reach the .srm export.
    replace('mem.c', 'extTotalSize = 0x2000;\n\t\t\textMask = 1;\n\t\t\tbreak;\n\t\tcase 3:',
            'extTotalSize = 0x2000;\n\t\t\textMask = 0;\n\t\t\tbreak;\n\t\tcase 3:')
    main = (directory/'main.c').read_text()
    clean, n = re.subn(r'getc\(stdin\);\s*return EXIT_SUCCESS;', 'return EXIT_FAILURE;', main)
    if n != 4:
        raise ValueError('Unexpected init failure branches')
    replace('main.c', main, clean.replace('gbCgbBootrom = memInitCGBBootrom();',
                                         'gbCgbBootrom = false;'))
    front = 'libretro/libretro.c'
    replace(front, 'int audioInit(void) { }', 'int audioInit(void) { return 1; }')
    return devices


def _members(unit, raw, flags):
    return fields(' '.join(unit + '.' + x for x in raw.split()),
                  ' '.join(unit + '.' + x for x in flags.split()))


_NES = {
    'main': '''
    if (!emuPrgRAM || emuPrgRAMsize != 8192 || nesPAL || nesEmuNSFPlayback)
        return false;
    if (!item(s, emuPrgRAM, emuPrgRAMsize)) return false;
''',
    'input': fields('inValReads inPollMode') + '''
    RANGE(uint8_t, inPos, x <= 8);
''',
    'mem': fields('Main_Mem memLastVal'),
    'cpu': fields('interrupt', 'cpu_odd_cycle cpuWriteTMP') + _members(
        'cpu', '''pc absAddr indVal p a x y s tmp p_irq_req instr irq irqMask dma
        oam_dma_addr dmc_dma_addr oam_dma_ptr oam_dma_val''',
        '''boot reset needsIndFix allow_update_irq currently_dma oam_ready dmc_dma_dummyread
        dmc_halted oam_halted dmc_halt_attempt oam_dma_pause''') + '''
    static const struct { const uint8_t *p; uint8_t n; } moves[] = {
        @ACTIONS@
    };
    const size_t count = sizeof(moves)/sizeof(moves[0]);
    uint16_t idx = 0;
    if (s->in) {
        if (s->left < sizeof(idx)) return false;
        memcpy(&idx, s->in, sizeof(idx));
    } else {
        while (idx < count && cpu.action_arr != moves[idx].p) ++idx;
    }
    if (idx >= count) return false;
    FIELD(idx);
    RANGE(uint8_t, cpu.arr_pos, x < moves[idx].n);
    if (s->apply) cpu.action_arr = moves[idx].p;
''',
    'apu': _members('apu',
        '''reg freq1 freq2 triFreq noiseFreq noiseShiftReg dmcFreq dmcAddr dmcLen
        dmcCurAddr dmcCurLen p1LengthCtr p2LengthCtr noiseLengthCtr triLengthCtr
        triLinearCtr triCurLinearCtr dmcCurVol dmcSampleBuf dmcCpuBuf irq modeCurCtr
        p1freqCtr p2freqCtr triFreqCtr noiseFreqCtr dmcFreqCtr lastHPOut lastLPOut
        vrc7Clock apuClock''',
        '''mode5 p1haltloop p2haltloop trihaltloop noisehaltloop dmchaltloop dmcenabled
        dmcready dmcirqenable trireload noiseMode1 enable_irq mode_change new_mode5''') + '''
    RANGE(uint8_t, apu.dmcVol, x <= 127);
    RANGE(uint8_t, apu.dmcSampleRemain, x < 8);
    RANGE(uint8_t, apu.p1Cycle, x < 8);
    RANGE(uint8_t, apu.p2Cycle, x < 8);
    RANGE(uint8_t, apu.triCycle, x < 32);
    RANGE(uint8_t, apu.modePos, x <= 5);
    RANGE(uint8_t, apu.p1Out, x < 16);
    RANGE(uint8_t, apu.p2Out, x < 16);
    RANGE(uint8_t, apu.noiseOut, x < 16);
    RANGE(uint8_t, apu.triOut, x < 16);
    envelope_t *envs[] = {&apu.p1Env, &apu.p2Env, &apu.noiseEnv};
    for (int i = 0; i < 3; ++i) {
        FLAG(envs[i]->start);
        FLAG(envs[i]->constant);
        FLAG(envs[i]->loop);
        RANGE(uint8_t, envs[i]->vol, x < 16);
        FIELD(envs[i]->divider);
        RANGE(uint8_t, envs[i]->decay, x < 16);
    }
    sweep_t *sweeps[] = {&apu.p1Sweep, &apu.p2Sweep};
    const uint8_t **seq[] = {&apu.p1seq, &apu.p2seq};
    for (int i = 0; i < 2; ++i) {
        FLAG(sweeps[i]->enabled);
        FLAG(sweeps[i]->start);
        FLAG(sweeps[i]->negative);
        FLAG(sweeps[i]->mute);
        RANGE(uint8_t, sweeps[i]->period, x < 8);
        FIELD(sweeps[i]->divider);
        RANGE(uint8_t, sweeps[i]->shift, x < 8);
        FIELD(sweeps[i]->targetFreq);
        uint8_t id = 0;
        while (id < 4 && *seq[i] != pulseSeqs[id]) ++id;
        RANGE(uint8_t, id, x < 4);
        if (s->apply) *seq[i] = pulseSeqs[id];
    }
''',
    'ppu': fields('', 'ppu816Sprite ppuInFrame') + _members(
        'ppu', '''SprLUT VRAM OAM OAM2 PALRAM BGTiles Reg VramAddr TmpVramAddr NextAddr
        NextTile NextByte VramReadBuf OAMpos OAMcpPos OAMzSpritePos SpriteOAM2Pos
        BGRegA BGRegB BGAttribReg lastVal CurSpriteLn CurSpriteIndex CurSpriteByte2
        CurSpriteByte3 TmpOAMVal''',
        '''NextHasZSprite FrameDone TmpWrite NMIallowed NMITriggered VBlankFlagCleared
        VBlankClearCycle CurNMIStat OddFrame ReadReg2 DoOverscan BGEnable SprEnable
        DoOAMBug reqReset''') + '''
    /* NROM uses static mirroring and CHR-ROM. Only vertical blank is a
       valid frame boundary. Don't allow the cursor to point into a draw. */
    RANGE(uint16_t, ppu.curLine, x == 241);
    RANGE(uint16_t, ppu.curDot, x >= PPU_L241 && x <= PPU_L241 + 2);
    RANGE(uint16_t, ppu.RunCycles, x == 0x36db);
    RANGE(uint8_t, ppu.OddNum, x <= 1);
    RANGE(uint8_t, ppu.OAM2pos, x == 0);
    RANGE(uint8_t, ppu.FineXScroll, x < 8);
    RANGE(uint8_t, ppu.BGIndex, x == 0 || x == 8);
    RANGE(uint8_t, ppu.sprEvalNumLines, x == 8 || x == 16);
    RANGE(uint8_t, ppu.sprEvalLineAnd, x == 7 || x == 15);
    for (int i = 0; i < 32; ++i)
        RANGE(uint16_t, ppu.PALRAM2[i], x < 512);
    const spriteEvalBFunc evaluate[] = {
        spriteEvalB_P1, spriteEvalB_P2, spriteEvalB_P3, spriteEvalB_P4, spriteEvalB_P5,
        spriteEvalB_P6, spriteEvalB_P7, spriteEvalB_P8, spriteEvalB_P9
    };
    uint8_t idx = 0;
    while (idx < 9 && ppu.spriteEvalB != evaluate[idx]) ++idx;
    RANGE(uint8_t, idx, x < 9);
    uint8_t offset = 0;
    while (offset <= 32 && ppu.OAM2Ptr != ppu.OAM2 + offset) offset += 4;
    RANGE(uint8_t, offset, x <= 32 && (x & 3) == 0);
    if (s->apply) {
        ppu.spriteEvalB = evaluate[idx];
        ppu.OAM2Ptr = ppu.OAM2 + offset;
    }
''',
}


def prepare_nes(directory, replace):
    devices = dict(_NES)
    source = (directory/'cpu.c').read_text()
    actions = re.findall(r'static const uint8_t (cpu_\w+_arr)\[', source)
    devices['cpu'] = devices['cpu'].replace(
        '@ACTIONS@', ',\n        '.join('{' + p + ', sizeof(' + p + ')}' for p in actions))
    main = (directory/'main.c').read_text()
    clean = main.replace('getc(stdin);', '/* no console interaction */')
    replace('main.c', main, clean)
    return devices
