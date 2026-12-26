# SPDX-License-Identifier: GPL-2.0-only
"""Build-time port for the pinned Emux cartridge machines.

The upstream port has no states or battery RAM. Exchange only emulated data.
A restore parses the complete record before changing the first register.
The outer worker separately checks the build, cartridge, slot and digest.
"""


_SCALAR = r'''
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <math.h>
#define RV_SPACE 65536
struct cursor {
    uint8_t *out;
    const uint8_t *in;
    size_t left;
    bool apply;
};

static inline bool item(struct cursor *s, void *p, size_t n) {
    if (!p || n > s->left) return false;
    if (s->in) {
        if (s->apply) memcpy(p, s->in, n);
        s->in += n;
    } else {
        memcpy(s->out, p, n);
        s->out += n;
    }
    s->left -= n;
    return true;
}
#define FIELD(v) do { if (!item(s, &(v), sizeof(v))) return false; } while (0)
#define RANGE(ty, field, ok) do { \
    ty x = (field); \
    if (sizeof(x) > s->left) return false; \
    if (s->in) memcpy(&x, s->in, sizeof(x)); \
    if (!(ok)) return false; \
    if (!item(s, &x, sizeof(x))) return false; \
    if (s->apply) (field) = x; \
} while (0)
#define FLAG(field) RANGE(uint8_t, field, x <= 1)
'''

_COMMON = {
    'main/clock.c': ('clock', r'''
    RANGE(float, current_cycle, isfinite(x) && x >= 0 && x < machine_clock_rate);
    RANGE(float, num_remaining_cycles, isfinite(x) && x >= 0 && x < machine_clock_rate);
    for (int i = 0; i < num_clocks; ++i) {
        RANGE(float, clocks[i]->num_remaining_cycles, isfinite(x) && x >= 0 && x < machine_clock_rate);
        FLAG(clocks[i]->enabled);
    }
'''),
    'main/audio.c': ('audio', r'''
    RANGE(float, resample_data.step, isfinite(x) && x >= 0 && x < 1);
    RANGE(int, resample_data.count, x >= 0 && x < 1024);
    RANGE(int, resample_data.left, x > -33554432 && x < 33554432);
    RANGE(int, resample_data.right, x > -33554432 && x < 33554432);
'''),
    'frontends/input/retro_input.c': ('pad', r'''
    struct list_link *link = retro_data.input_states;
    struct input_data *data;
    while ((data = list_get_next(&link))) {
        for (int i = 0; i < data->config->num_descs; ++i)
            RANGE(int16_t, data->states[i], x == 0 || x == 1);
    }
'''),
}

_Z80 = '''
    FIELD(p->AF); FIELD(p->A2F2);
    FIELD(p->BC); FIELD(p->B2C2);
    FIELD(p->DE); FIELD(p->D2E2);
    FIELD(p->HL); FIELD(p->H2L2);
    FIELD(p->IX); FIELD(p->IY);
    FIELD(p->PC); FIELD(p->SP);
    FIELD(p->I); FIELD(p->R);
    FLAG(p->IFF1); FLAG(p->IFF2);
    FLAG(p->irq_delay);
    RANGE(uint8_t, p->interrupt_mode, x <= 2);
    FLAG(p->irq_pending); FLAG(p->nmi_pending); FLAG(p->halted);
'''

_SMS = {
    'cpu/z80.c': ('z80', 'instance->priv_data = cpu;', _Z80),
    'controllers/audio/sn76489.c': ('sn76489', 'sn76489 = instance->priv_data;', '''
    FIELD(p->vol_regs); FIELD(p->tone_regs); FIELD(p->noise_reg);
    for (int i = 0; i < NUM_CHANNELS; ++i) {
        RANGE(uint16_t, p->channels[i].counter, x <= 1023);
        FLAG(p->channels[i].bit);
        FLAG(p->channels[i].output);
    }
    FIELD(p->lfsr);
    FLAG(p->current_reg_type);
    RANGE(uint8_t, p->current_channel, x < NUM_CHANNELS);
'''),
    'controllers/video/vdp.c': ('vdp', 'vdp = instance->priv_data;', '''
    FIELD(p->regs.raw); FIELD(p->status.raw);
    RANGE(uint8_t, p->code, x < 4);
    RANGE(uint16_t, p->address, x < VRAM_SIZE);
    FIELD(p->read_buffer); FIELD(p->cmd_byte);
    FLAG(p->cmd_first_write);
    RANGE(int, p->v_counter, x >= 0 && x < NUM_ROWS);
    FIELD(p->bg_x_scroll); FIELD(p->bg_y_scroll);
    FIELD(p->line_counter);
    FIELD(p->vram); FIELD(p->cram);
    // priority and collision are rebuilt for each scan line.
'''),
    'controllers/input/sms_controller.c': ('sms_ctrl', 'sms_ctrl = instance->priv_data;', '''
    FIELD(p->ctl_port.raw);
    FIELD(p->ab_port.raw);
'''),
    'controllers/mapper/sega_mapper.c': ('sega_mapper', 'sega_mapper = instance->priv_data;', '''
    FIELD(p->rom_banks);
    FIELD(p->control);
    FIELD(retrovault_save);
'''),
    'controllers/mapper/sms_mapper.c': ('sms_mapper', 'sms_mapper = instance->priv_data;', '''
    uint8_t slot = p->slot_control.raw;
    FIELD(slot);
    if (s->apply) ctrl_writeb(p, slot);
'''),
}

_INTERFACE = '''
#include <rv_state.h>
extern uint8_t retrovault_save[32768];
@DECLARATIONS@

static bool transfer(struct cursor *s) {
    if (!machine_initialized || !g_ram_data || g_ram_size != 8192) return false;
    const char header[12] = "RVSMS1";
    if (s->in && memcmp(header, s->in, sizeof header)) return false;
    char magic[sizeof header];
    memcpy(magic, header, sizeof magic);
    FIELD(magic);
    if (!item(s, g_ram_data, g_ram_size)) return false;
    @TRANSACTIONS@
    if (s->in) {
        for (size_t i = 0; i < s->left; ++i)
            if (s->in[i]) return false;
    } else memset(s->out, 0, s->left);
    return true;
}
size_t retro_serialize_size(void) { return RV_SPACE; }
bool retro_serialize(void *buffer, size_t size) {
    if (!buffer || size != RV_SPACE) return false;
    struct cursor s = {.out = buffer, .left = size};
    return transfer(&s);
}
bool retro_unserialize(const void *buffer, size_t size) {
    if (!buffer || size != RV_SPACE) return false;
    struct cursor check = {.in = buffer, .left = size};
    struct cursor load = {.in = buffer, .left = size, .apply = true};
    return transfer(&check) && transfer(&load);
}
void *retro_get_memory_data(unsigned id) {
    if (id == RETRO_MEMORY_SAVE_RAM) return retrovault_save;
    return id == RETRO_MEMORY_SYSTEM_RAM ? g_ram_data : NULL;
}
size_t retro_get_memory_size(unsigned id) {
    if (id == RETRO_MEMORY_SAVE_RAM) return sizeof retrovault_save;
    return id == RETRO_MEMORY_SYSTEM_RAM ? g_ram_size : 0;
}
'''


_SMS_BANKS = r'''
uint8_t retrovault_save[32768];
static size_t rv_ram_index(struct sega_mapper *m, address_t address)
{
    return ((m->control & 4) ? 16384 : 0) | (address & 16383);
}

static uint8_t sega_rom_readb(struct sega_mapper *m, address_t address)
{
    unsigned slot = address >> 14;
    if (slot >= NUM_BANKS || !m->rom || m->rom_size <= 0) return 0xff;
    if (slot == 2 && (m->control & 8))
        return retrovault_save[rv_ram_index(m, address)];
    if (address < PAGE_OFFSET) return m->rom[address];
    unsigned offset = m->rom_banks[slot] * BANK_SIZE + (address & 16383);
    return m->rom[offset % (unsigned)m->rom_size];
}

static void rv_ram_write(struct sega_mapper *m, uint8_t b, address_t address)
{
    if (address >= 0x8000 && (m->control & 8))
        retrovault_save[rv_ram_index(m, address)] = b;
}

static void rom_sel_writeb(struct sega_mapper *m, uint8_t b, address_t address)
{
    if (!address) m->control = b;
    else if (address <= NUM_BANKS) m->rom_banks[address-1] = b;
}

static struct mops sega_rom_mops = {
    .readb = (readb_t)sega_rom_readb,
    .writeb = (writeb_t)rv_ram_write
};
static struct mops rom_sel_mops = {
    .writeb = (writeb_t)rom_sel_writeb
};
'''


def prepare(directory, substitute, machine):
    def edit(path, before, after):
        substitute(path, before.encode(), after.encode())

    def block(path, begin, end, text):
        src = (directory / path).read_text()
        at = src.index(begin)
        edit(path, src[at:src.index(end, at)], text)

    def append(path, extra):
        src = (directory / path).read_bytes()
        substitute(path, src, src + extra.encode())

    # Detach entries while their identity is still valid.
    edit('frontends/input/retro_input.c',
         '\tfree(data->states);\n\tfree(data);\n\tlist_remove(&retro_data.input_states, data);',
         '\tif (!data) return;\n\tlist_remove(&retro_data.input_states, data);\n\tfree(data->states);\n\tfree(data);')
    edit('main/event.c',
         '\tfree(listener);\n\tlist_remove(&event->listeners, listener);',
         '\tlist_remove(&event->listeners, listener);\n\tfree(listener);')

    edit('libretro/libretro.c', '\tretro_environment_cb = cb;',
         '\tstatic const struct retro_variable none[] = {{NULL, NULL}};\n'
         '\tretro_environment_cb = cb;\n\tcb(RETRO_ENVIRONMENT_SET_VARIABLES, (void *)none);')
    block('frontends/audio/retro_audio.c', 'void retro_set_audio_sample_batch(',
          'void retro_audio_fill_timing(struct retro_system_timing *timing)\n{', r'''
static retro_audio_sample_batch_t batch;
static int16_t pcm[2048 * 2];
static size_t frames;
void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) { batch = cb; }
void rv_drain(void) {
    if (frames && batch) batch(pcm, frames);
    frames = 0;
}
''')
    edit('frontends/audio/retro_audio.c', '\tretro_data.audio_cb(left, right);',
         '\tif (frames == 2048) rv_drain();\n'
         '\tpcm[2 * frames] = left;\n\tpcm[2 * frames + 1] = right;\n\t++frames;')
    edit('libretro/libretro.c', '\t\tmachine_step();',
         '\t\tmachine_step();\n\textern void rv_drain(void);\n\trv_drain();')

    common = dict(_COMMON)
    if machine == 'chip8':
        devices, api = prepare_chip8(common, edit, block)
    elif machine == 'nes':
        devices, api = prepare_nes(edit)
    elif machine == 'gb':
        devices, api = prepare_gb(directory, common, edit, block)
    elif machine == 'sms':
        prepare_sms(edit, block)
        devices, api = _SMS, _INTERFACE
    else:
        raise ValueError('Unsupported Emux machine')
    return add_states(directory, common, devices, api, append, edit, block)


def prepare_sms(edit, block):
    # Silence in an unsigned 8-bit stream is midscale. The upstream mixer
    # produces zero instead. Mix bipolar samples in signed 16-bit space.
    psg = 'controllers/audio/sn76489.c'
    edit(psg, 'audio_specs.format = AUDIO_FORMAT_U8;', 'audio_specs.format = AUDIO_FORMAT_S16;')
    block(psg, 'void mix(struct sn76489 *sn76489)\n{', '\nvoid sn76489_tick(', r'''
void mix(struct sn76489 *chip)
{
    /* Four channels at 2 dB per step, last step mutes. */
    static const int16_t volume[16] = {
        8191, 6506, 5168, 4105, 3261, 2590, 2057, 1634,
        1298, 1031, 819, 651, 517, 411, 326, 0
    };
    int16_t sample = 0;
    for (int ch = 0; ch < NUM_CHANNELS; ++ch) {
        int gain = volume[chip->vol_regs[ch].attenuation];
        sample += chip->channels[ch].output ? gain : -gain;
    }
    audio_enqueue(&sample, 1);
}
''')

    # Run in cartridge mode like a machine with no BIOS ROM installed.
    # Keep slot control active. The memory driver exposes an unpopulated
    # region when the game disables its own slot.
    board = 'controllers/mapper/sms_mapper.c'
    block(board, '\t/* Add/remove BIOS region */', '\t/* Add/remove cart region */',
          '\tsms_mapper->slot_control.bios_disable = 1;\n')
    block(board, '\tprint_header(cart_path);', '\t/* Add control port region */', '')
    block(board, '\t/* Remove BIOS region if needed */', '\n}', '\tctrl_writeb(sms_mapper, 0xab);')
    block(board, '\t/* Unmap BIOS */', '\t/* Free private data */', '')
    block(board, 'void print_header(char *cart_path)\n{', 'void add_mapper(', '')
    edit(board, 'static void print_header(char *cart_path);', '')
    edit(board, 'static void add_mapper(', 'static bool add_mapper(')
    edit(board, '\nvoid add_mapper(', '\nbool add_mapper(')
    edit(board, '\tcontroller_add(mapper);', '\treturn controller_add(mapper);')
    edit(board, '\tadd_mapper(instance, cart_path);\n\n\treturn true;',
         '\treturn add_mapper(instance, cart_path);')

    cart = 'controllers/mapper/sega_mapper.c'
    edit(cart, '#define ROM_SEL_START\t0xFFFD', '#define ROM_SEL_START\t0xFFFC')
    edit(cart, 'uint8_t rom_banks[NUM_BANKS];', 'uint8_t rom_banks[NUM_BANKS], control;')
    block(cart, 'static uint8_t sega_rom_readb(', '\nbool sega_mapper_init(', _SMS_BANKS)
    edit(cart, '\t/* Map ROM contents */',
         '\tif (sega_mapper->rom_size < 8192 || sega_mapper->rom_size > 4194304) return false;\n')
    edit(cart, '\t/* Fill cart region */', '\tif (!sega_mapper->rom) return false;')
    edit(cart, '\t/* Initialize ROM bank numbers */', '\tsega_mapper->control = 0;')
    # Physical button 1 maps to RetroPad B as on Genesis Plus GX.
    pad = 'controllers/input/sms_controller.c'
    edit(pad, 'PRT(0) | RETRO_DEVICE_ID_JOYPAD_A },\n\t{ NULL, RETRO_DEVICE_JOYPAD, PRT(0) | RETRO_DEVICE_ID_JOYPAD_B },',
         'PRT(0) | RETRO_DEVICE_ID_JOYPAD_B },\n\t{ NULL, RETRO_DEVICE_JOYPAD, PRT(0) | RETRO_DEVICE_ID_JOYPAD_A },')
    edit(pad, 'p_b_tr_dir = 1;\n\tsms_ctrl->ctl_port.p_b_tr_dir = 1;',
         'p_b_tr_dir = 1;\n\tsms_ctrl->ctl_port.p_b_th_dir = 1;')


def add_states(directory, common, devices, api, append, edit, block):
    units = []
    for path, (name, body) in common.items():
        units.append(name)
        append(path, f'\n#include <rv_state.h>\nbool rv_{name}(struct cursor *s) {{\n{body}return true;\n}}\n')
    for path, (name, assignment, body) in devices.items():
        units.append(name)
        edit(path, '\n\t'+assignment, f'\n\t{assignment}\n\trv_{name}_device = instance->priv_data;')
        edit(path, '#include <stdlib.h>', f'#include <stdlib.h>\nstatic struct {name} *rv_{name}_device;')
        append(path, f'''
#include <rv_state.h>
bool rv_{name}(struct cursor *s) {{
    struct {name} *p = rv_{name}_device;
    if (!p) return false;
    {body}
    return true;
}}
''')
    header = directory / 'include/rv_state.h'
    with header.open('x') as f:
        f.write(_SCALAR)
    api = api.replace('@DECLARATIONS@', '\n'.join(
        f'extern bool rv_{u}(struct cursor *);' for u in units))
    api = api.replace('@TRANSACTIONS@', '\n    '.join(
        f'if (!rv_{u}(s)) return false;' for u in units))
    block('libretro/libretro.c', 'size_t retro_serialize_size(void)', 'void retro_cheat_reset(', api)
    return header



def prepare_chip8(common, edit, block):
    cpu = 'cpu/chip8_cpu.c'
    # CPU_START registers the unit using the full symbol name.
    edit('mach/chip8.c', '.cpu_name = "chip8"', '.cpu_name = "chip8_cpu"')
    # JAXE's sixteen-key layout keeps controls stable when changing cores.
    labels = 'B START Y SELECT L UP A LEFT DOWN RIGHT R L2 X R2 L3 R3'.split()
    # As on SMS, let RetroVault label the controls. Host keyboard names
    # would decode the pad bits as unrelated ASCII control characters.
    pad = ',\n'.join(
        f'\t{{ NULL, RETRO_DEVICE_JOYPAD, RETRO_DEVICE_ID_JOYPAD_{button} }}'
        for button in labels
    )
    block(cpu, '\t{ "Key 0", RETRO_DEVICE_KEYBOARD', '\n#endif', pad)
    edit(cpu, 'chip8->PC = chip8->stack[--chip8->SP];',
         'if (chip8->SP) chip8->PC = chip8->stack[--chip8->SP];')
    edit(cpu, 'chip8->stack[chip8->SP++] = chip8->PC;',
         'if (chip8->SP >= STACK_SIZE) return;\n\tchip8->stack[chip8->SP++] = chip8->PC;')
    for prefix in ('if (', 'if (!'):
        edit(cpu, prefix + 'chip8->keys[chip8->V[chip8->opcode.x]]',
             prefix + 'chip8->keys[chip8->V[chip8->opcode.x] & 15]')
    # The pseudo-random instruction must resume the sequence on F8.
    edit(cpu, 'uint16_t stack[STACK_SIZE];', 'uint16_t stack[STACK_SIZE];\n\tuint32_t seed;')
    edit(cpu, 'chip8->SP = 0;', 'chip8->seed = 1;\n\tchip8->SP = 0;')
    edit(cpu, 'chip8->V[chip8->opcode.x] = (rand() % 256) & chip8->opcode.kk;',
         'chip8->seed = 1664525u * chip8->seed + 1013904223u;\n'
         '\tchip8->V[chip8->opcode.x] = (chip8->seed >> 24) & chip8->opcode.kk;')
    edit(cpu, 'if (BEEP_FREQ * chip8->audio_time > 1.0f / BEEP_FREQ)',
         'if (chip8->audio_time >= 1.0f / BEEP_FREQ)')
    # Classic CHIP-8 XORs sprites directly into the framebuffer.
    common['frontends/video/retro_video.c'] = ('display', '''
    if (retro_data.width != 64 || retro_data.height != 32) return false;
    if (!item(s, retro_data.pixels, 64 * 32 * sizeof(uint32_t))) return false;
''')
    devices = {cpu: ('chip8', 'instance->priv_data = chip8;', '''
    FIELD(p->V); FIELD(p->I); FIELD(p->PC);
    RANGE(uint8_t, p->SP, x <= STACK_SIZE);
    FIELD(p->DT); FIELD(p->ST);
    FIELD(p->opcode.raw); FIELD(p->stack); FIELD(p->seed);
    RANGE(float, p->audio_time, isfinite(x) && x >= 0 && x < 1.0f / BEEP_FREQ);
    for (int i = 0; i < NUM_KEYS; ++i) FLAG(p->keys[i]);
''')}
    api = _INTERFACE.replace('RVSMS1', 'RVCH81').replace('!= 8192', '!= 4096')
    return devices, '\n'.join(line for line in api.splitlines() if 'retrovault_save' not in line) + '\n'



_NES = {
    'cpu/rp2a03.c': ('rp2a03', 'instance->priv_data = rp2a03;', '''
    FIELD(p->A); FIELD(p->X); FIELD(p->Y); FIELD(p->PC);
    FIELD(p->S); FIELD(p->P); FLAG(p->interrupted);
    RANGE(int, p->interrupt, x == 0 || x == 1);
'''),
    'controllers/video/ppu.c': ('ppu', 'ppu = instance->priv_data;', '''
    FIELD(p->ctrl.value); FIELD(p->mask.value); FIELD(p->status.value);
    FIELD(p->oam_addr);
    RANGE(uint16_t, p->vram_addr.value, x < 32768);
    RANGE(uint16_t, p->temp_vram_addr.value, x < 32768);
    RANGE(uint8_t, p->fine_x_scroll, x < 8);
    FLAG(p->write_toggle); FIELD(p->vram_buffer); FLAG(p->odd_frame);
    RANGE(int, p->h, x >= 0 && x < NUM_DOTS);
    RANGE(int, p->v, x >= 0 && x < NUM_SCANLINES);
    RANGE(int, p->sprite_counter, x >= 0 && x < NUM_SPRITES_PER_LINE);
    FLAG(p->spr_0_evaluated); FLAG(p->spr_0_fetched);
    struct ppu_render_data *r = &p->render_data;
    FIELD(r->nt); RANGE(uint8_t, r->at, x <= 3);
    FIELD(r->bg_low); FIELD(r->bg_high);
    FIELD(r->shift_bg_low); FIELD(r->shift_bg_high);
    RANGE(uint8_t, r->attr_latch, x <= 3);
    FIELD(r->shift_at_low); FIELD(r->shift_at_high);
    FIELD(r->shift_spr_low); FIELD(r->shift_spr_high);
    FIELD(r->spr_attr_latches); FIELD(r->x_counters);
    FIELD(p->oam); FIELD(p->sec_oam); FIELD(p->palette);
'''),
    'controllers/audio/apu.c': ('apu', 'apu = instance->priv_data;', '''
    FIELD(p->r.raw); FIELD(p->r.ctrl.raw);
    FIELD(p->r.stat.raw); FIELD(p->r.seq.raw);
    for (int i=0; i<2; i++) {
        struct pulse *a = i ? &p->pulse2 : &p->pulse1;
        FLAG(a->len_counter_silenced); FLAG(a->sweep_silenced);
        FIELD(a->value); RANGE(uint8_t, a->step, x < NUM_PULSE_STEPS);
        FIELD(a->volume); FIELD(a->counter); FIELD(a->len_counter);
        FLAG(a->env_start); FIELD(a->env_counter); FIELD(a->env_period);
        FLAG(a->sweep_reload); FIELD(a->sweep_counter);
    }
    struct triangle *t = &p->triangle;
    FLAG(t->len_counter_silenced); FLAG(t->linear_counter_silenced);
    FIELD(t->value); RANGE(uint8_t, t->step, x < NUM_TRIANGLE_STEPS);
    FIELD(t->volume); FIELD(t->counter); FIELD(t->len_counter);
    FLAG(t->linear_counter_reload); FIELD(t->linear_counter);
    struct noise *n = &p->noise;
    FLAG(n->len_counter_silenced);
    FIELD(n->value); FIELD(n->volume); FIELD(n->counter);
    FIELD(n->shift_reg); FIELD(n->len_counter);
    FLAG(n->env_start); FIELD(n->env_counter); FIELD(n->env_period);
    struct dmc *d = &p->dmc;
    FLAG(d->silenced); FIELD(d->current_addr); FIELD(d->byte_count);
    FLAG(d->sample_buffer_full); FIELD(d->sample_buffer); FIELD(d->shift_reg);
    RANGE(uint8_t, d->bits_remaining, x <= 8);
    FIELD(d->counter);
    RANGE(int, p->seq_step, x >= 0 && x < 5);
    RANGE(int, p->cycle, x == 0 || x == 1);
    RANGE(float, p->rv_dc, isfinite(x) && x >= 0 && x <= 2);
'''),
    'controllers/input/nes_controller.c': ('nes_ctrl', 'nes_ctrl = instance->priv_data;', '''
    FIELD(p->input_reg.value); FIELD(p->shift_regs);
    for (int i=0; i<NUM_PLAYERS; ++i)
        for (int j=0; j<NUM_KEYS; ++j) FLAG(p->keys[i][j]);
'''),
    'controllers/mapper/nrom.c': ('nrom', 'nrom = instance->priv_data;', '''
    if (!item(s, p->vram, 4096)) return false;
    FIELD(retrovault_save);
'''),
}


def prepare_nes(edit):
    # Reading PPUSTATUS acknowledges this vblank. Otherwise a polling
    # cartridge executes the next frame's VRAM writes during rendering.
    edit('controllers/video/ppu.c', '\t\treturn ppu->status.value;',
         '\t\tb = ppu->status.value;\n\t\tppu->status.vblank_flag = 0;\n\t\treturn b;')
    # Read-only NROM 128/256 with an 8 KiB character ROM. A separate 8 KiB
    # battery window goes to the managed save channel, never a host filename.
    edit('controllers/mapper/nes_mapper.c',
         '\tcontroller_add(mapper_instance);\n\n\treturn true;',
         '\tif (number || !controller_add(mapper_instance)) {\n'
         '\t\tfree(mapper_instance);\n\t\treturn false;\n\t}\n\treturn true;')
    nrom = 'controllers/mapper/nrom.c'
    edit(nrom, 'struct nrom {', '''uint8_t retrovault_save[8192];
struct nrom {
    struct region save_area;''')
    edit(nrom, '\t/* Add VRAM region */', '''
    if (cart_header->flags6 & 2) {
        nrom->save_area.area = resource_get("sram", RESOURCE_MEM,
            instance->resources, instance->num_resources);
        if (!nrom->save_area.area) return false;
        nrom->save_area.mops = &ram_mops;
        nrom->save_area.data = retrovault_save;
        memory_region_add(&nrom->save_area);
    }
''')
    edit(nrom, 'return (*(mem + 1) << 8) | *mem;',
         'return (prg_rom_readb(nrom, address+1) << 8) | *mem;')
    edit(nrom, 'nrom->vertical_mirroring = (cart_header->flags6 & 0x09);',
         '''if (!cart_header || cart_header->prg_rom_size < 1 || cart_header->prg_rom_size > 2
        || cart_header->chr_rom_size != 1 || (cart_header->flags6 & 0xfc) || cart_header->flags7)
        return false;
    nrom->vertical_mirroring = cart_header->flags6 & 1;''')
    for part in ('prg', 'chr'):
        edit(nrom, f'\tnrom->{part}_rom_region.area = area;',
             f'\tif (!nrom->{part}_rom) return false;\n\tnrom->{part}_rom_region.area = area;')
    apu = 'controllers/audio/apu.c'
    edit(apu, '#include <limits.h>', '#include <limits.h>\n#include <stdlib.h>')
    # Both dividers count the zero tick. The upstream loop decrements
    # immediately after reloading, so put that tick in the reload value.
    for channel in ('pulse->', 'apu->triangle.'):
        edit(apu, channel+'counter = period;', channel+'counter = period + 1;')
    # The APU outputs a unipolar signal. Remove the DC component before
    # converting to signed samples and keep the filter state across F8.
    edit(apu, 'struct apu {', 'struct apu {\n\tfloat rv_dc;')
    edit(apu, 'audio_specs.format = AUDIO_FORMAT_U8;', 'audio_specs.format = AUDIO_FORMAT_S16;')
    edit(apu, 'uint8_t buffer;', 'int16_t buffer;')
    edit(apu, 'buffer = output * UCHAR_MAX;', '''apu->rv_dc += 0.00008f * (output - apu->rv_dc);
    float pcm = (output - apu->rv_dc) * 30000.0f;
    buffer = pcm > 32767 ? 32767 : pcm < -32768 ? -32768 : (int16_t)pcm;''')
    api = _INTERFACE.replace('RVSMS1', 'RVNES1').replace('!= 8192', '!= 2048')
    return _NES, api.replace('retrovault_save[32768]', 'retrovault_save[8192]')


_GB = {
    'cpu/lr35902.c': ('lr35902', 'instance->priv_data = cpu;', '''
    FIELD(p->AF); FIELD(p->BC); FIELD(p->DE); FIELD(p->HL);
    FIELD(p->PC); FIELD(p->SP); FIELD(p->IME);
    FIELD(p->IF); FIELD(p->IE); FLAG(p->halted);
'''),
    'controllers/timer/gb_timer.c': ('timer', 'timer = instance->priv_data;', 'FIELD(p->regs);'),
    'controllers/serial/gb_serial.c': ('serial', 'serial = instance->priv_data;', 'FIELD(p->regs);'),
    'controllers/input/gb_joypad.c': ('joypad', 'joypad = instance->priv_data;', '''
    FIELD(p->reg.value);
    for (int i = 0; i < NUM_KEYS; ++i) FLAG(p->keys[i]);
'''),
    'controllers/mapper/gb_mapper.c': ('gb_mapper', 'gb_mapper = instance->priv_data;', '''
    bool old = p->bootrom_locked;
    FLAG(p->bootrom_locked);
    if (s->apply && old != p->bootrom_locked) {
        if (p->bootrom_locked) memory_region_remove(&p->bootrom_region);
        else memory_region_add(&p->bootrom_region);
    }
'''),
    'controllers/mapper/mbc1.c': ('mbc1', 'mbc1 = instance->priv_data;', '''
    RANGE(uint8_t, p->rom_num_low, x > 0 && x <= 31);
    RANGE(uint8_t, p->rom_num_high, x <= 3);
    FLAG(p->ram_enabled); RANGE(int, p->mode_sel, x == 0 || x == 1);
    FIELD(retrovault_save);
'''),
    'controllers/video/lcdc.c': ('lcdc', 'lcdc = instance->priv_data;', '''
    FIELD(p->regs);
    RANGE(int, p->h, x >= 0 && x < NUM_CYCLES_PER_LINE);
    RANGE(int, p->v, x >= 0 && x < NUM_LINES);
    for (int i = 0; i < LCD_WIDTH; ++i) FLAG(p->line_mask[i]);
'''),
    'controllers/audio/papu.c': ('papu', 'papu = instance->priv_data;', '''
    FIELD(p->regs.raw); FIELD(p->wave_ram);
    RANGE(uint8_t, p->seq_step, x < NUM_FRAME_SEQ_STEPS);
    for (int i = 0; i < 2; ++i)
        RANGE(float, p->rv_dc[i], isfinite(x) && x >= 0 && x <= 1);
    FLAG(p->channel1.enabled); FLAG(p->channel1.sweep_enabled);
    RANGE(uint8_t, p->channel1.value, x <= 1);
    RANGE(uint8_t, p->channel1.volume, x <= MAX_VOLUME);
    RANGE(uint8_t, p->channel1.step, x < NUM_SQUARE_STEPS);
    FIELD(p->channel1.counter); FIELD(p->channel1.len_counter);
    FIELD(p->channel1.env_counter); FIELD(p->channel1.sweep_freq);
    FIELD(p->channel1.sweep_counter); FIELD(p->channel1.lfsr);
    FLAG(p->channel2.enabled);
    RANGE(uint8_t, p->channel2.value, x <= 1);
    RANGE(uint8_t, p->channel2.volume, x <= MAX_VOLUME);
    RANGE(uint8_t, p->channel2.step, x < NUM_SQUARE_STEPS);
    FIELD(p->channel2.counter); FIELD(p->channel2.len_counter); FIELD(p->channel2.env_counter);
    FLAG(p->channel3.enabled);
    RANGE(uint8_t, p->channel3.pos, x < WAVE_RAM_SIZE * 2);
    RANGE(uint8_t, p->channel3.sample, x <= MAX_VOLUME);
    FIELD(p->channel3.counter); FIELD(p->channel3.len_counter);
    FLAG(p->channel4.enabled);
    RANGE(uint8_t, p->channel4.value, x <= 1);
    RANGE(uint8_t, p->channel4.volume, x <= MAX_VOLUME);
    FIELD(p->channel4.counter); FIELD(p->channel4.len_counter);
    FIELD(p->channel4.env_counter); FIELD(p->channel4.lfsr);
'''),
}


def prepare_gb(directory, common, edit, block):
    # Keep the DMG bootstrap independent of both the game directory and
    # external firmware. Include SameBoy's MIT notice in the resulting ELF.
    boot = (directory / 'sameboy/BootROMs/prebuilt/dmg_boot.bin').read_bytes()
    if len(boot) != 256:
        raise ValueError('DMG bootstrap size')
    notice = (directory / 'sameboy/LICENSE').read_bytes() + b'\0'
    mapper = 'controllers/mapper/gb_mapper.c'
    block(mapper, 'static char *bootrom_path', 'static char *mbcs[]',
          'static uint8_t rv_boot[] = {' + ','.join(map(str, boot)) + '};\n'
          'static const char rv_license[] __attribute__((used)) = {'
          + ','.join(map(str, notice)) + '};\n')
    block(mapper, '\tgb_mapper->bootrom = file_map', '\t/* Add mapper controller */',
          '\tgb_mapper->bootrom = rv_boot;\n')
    edit(mapper, 'file_unmap(gb_mapper->bootrom, BOOTROM_SIZE);', 'gb_mapper->bootrom = NULL;')
    edit(mapper, 'if (b == 0)', 'if (b == 0 || gb_mapper->bootrom_locked)')
    edit(mapper, '*number = cart_header->cartridge_type;',
         '''*number = cart_header->cartridge_type;
    if (*number != 3 || cart_header->rom_size > 4 || cart_header->ram_size != 2
        || (cart_header->cgb_flag & 0xc0) == 0xc0) *number = 255;''')
    # For up to 32 ROM banks and one SRAM bank, excess bank selection
    # bits are disconnected. Keep bank zero in the mapping for mirrors.
    chip = 'controllers/mapper/mbc1.c'
    edit(chip, 'struct mbc1 {', 'uint8_t retrovault_save[8192];\nstruct mbc1 {')
    block(chip, '\t/* Get ROM size to map', '\t/* Add ROM area */',
          '''    if (!cart_header) return false;
    mbc1->rom_size = gb_mapper_get_rom_size(cart_header);
    mbc1->rom = file_map(PATH_DATA, cart_path, 0, mbc1->rom_size);
    if (!mbc1->rom) return false;
''')
    edit(chip, 'offset = address + (rom_num - 1) * ROM_BANK_SIZE;',
         'offset = (address + rom_num * ROM_BANK_SIZE) % mbc1->rom_size;')
    edit(chip, 'mbc1->ram = calloc(mbc1->ram_size, sizeof(uint8_t));',
         'mbc1->ram = retrovault_save;')
    edit(chip, 'if (mbc1->ram_size != 0)\n\t\tfree(mbc1->ram);', 'mbc1->ram = NULL;')
    edit(chip, 'return mbc1->ram[offset];', 'return mbc1->ram[offset % sizeof retrovault_save];')
    edit(chip, 'mbc1->ram[offset] = b;', 'mbc1->ram[offset % sizeof retrovault_save] = b;')
    audio = 'controllers/audio/papu.c'
    edit(audio, 'struct papu {', 'struct papu {\n\tfloat rv_dc[2];')
    edit(audio, 'audio_specs.format = AUDIO_FORMAT_U8;', 'audio_specs.format = AUDIO_FORMAT_S16;')
    edit(audio, 'uint8_t buffer[2];', 'int16_t buffer[2];')
    edit(audio, 'buffer[0] = left * UCHAR_MAX;\n\tbuffer[1] = right * UCHAR_MAX;', '''
    const float mix[2] = {left, right};
    for (int i = 0; i < 2; ++i) {
        papu->rv_dc[i] += 0.00003f * (mix[i] - papu->rv_dc[i]);
        buffer[i] = (int16_t)((mix[i] - papu->rv_dc[i]) * 32000);
    }''')
    edit('mach/gb.c', 'struct gb_data {', 'static struct gb_data *rv_gb;\nstruct gb_data {')
    edit('mach/gb.c', 'machine->priv_data = gb_data;', 'rv_gb = gb_data;\n\tmachine->priv_data = gb_data;')
    common['mach/gb.c'] = ('gb_memory', '''
    if (!rv_gb) return false;
    FIELD(rv_gb->vram); FIELD(rv_gb->hram); FIELD(rv_gb->oam); FIELD(rv_gb->wave);
''')
    return _GB, _INTERFACE.replace('RVSMS1', 'RVGB1').replace('[32768]', '[8192]')

