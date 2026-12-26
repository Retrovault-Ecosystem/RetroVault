"""Inspect the pinned option headers in the build sandbox, without loading a core."""
import argparse
import json
from pathlib import Path
import re
import tarfile

from build import GITLINKS, SOURCES, blastem_options, cherry_options, dependency_key, digest, isolated, require
from build import DOS_V0, HATARI_V0, MESEN_V0, legacy_screen_gap, vice_hotkeys

HEADERS = {
    'fmsx': ('.', 'libretro-common/include', ''),
    'gearlynx': ('platforms/libretro', 'platforms/libretro', 'RV_CATEGORIES'),
    'mesen2': ('Libretro', 'Libretro', ''),
    'hatari': ('src/retro', 'src/retro/libretro-common/include', 'RV_CATEGORIES'),
    'dosbox': ('libretro', '', ''),
    'hatari2014': ('libretro', 'libretro/libretro-common/include', 'RV_CATEGORIES'),
    'dosbox_pure': ('.', 'libretro-common/include', ''),
    'hatarib': ('.', 'libretro', ''),
    'desmume2015': ('.', 'desmume/src/libretro-common/include', 'RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION=52'),
    'puae': ('.', 'libretro-common/include', ''),
    'puae2021': ('.', 'libretro-common/include', ''),
    'puzzlescript': ('src', 'src/libretro/include', 'RV_CATEGORIES'),
    'mupen64plus_next': ('libretro', 'libretro-common/include', 'RV_CATEGORIES HAVE_THR_AL HAVE_LLE'),
    'desmume': ('desmume/src/frontend/libretro', 'desmume/src/libretro-common/include', 'RV_CATEGORIES'),
    **{'vice_' + model: ('.', 'libretro-common/include', '__' + model.upper() + '__')
       for model in ('x64', 'x64sc', 'xscpu64', 'x128', 'x64dtv', 'xvic', 'xplus4',
                     'xpet', 'xcbm2')},
    'vice_xcbm5x0': ('.', 'libretro-common/include', '__XCBM5x0__'),
    'ep128emu_core': ('core', 'core', 'RV_CATEGORIES'),
    'bluemsx': ('.', 'libretro-common/include', ''),
    'fuse': ('.', 'src', ''),
    '81': ('.', 'src', ''),
    'crocods': ('.', 'libretro-common/include', ''),
    'vecx': ('.', 'libretro-common/include', ''),
    'theodore': ('.', '.', ''),
    'fake08': ('platform/libretro', 'platform/libretro', ''),
    'lutro': ('.', 'libretro-common/include', ''),
    'pcsx_rearmed_interpreter': ('frontend', 'deps/libretro-common/include', 'RV_CATEGORIES DRC_DISABLE GPU_PEOPS'),
    'bsnes-jg': ('libretro', 'libretro', ''),
    'jgenesis': ('src', '', ''),
    'parallel_n64': ('libretro', 'libretro-common/include', 'RV_CATEGORIES HAVE_THR_AL HAVE_LLE'),
    'noods': ('.', 'src/libretro', ''),
    'doublecherrygb': ('libretro', 'libretro', 'DISABLE_SOCKETS RV_DCGB'),
    'tia': ('.', 'src', ''),
    'jollycv': ('libretro', 'libretro', ''),
    'gpsp': ('libretro', 'libretro/libretro-common/include', ''),
    'snes9x2005_plus': ('.', 'libretro-common/include', 'RV_CATEGORIES USE_BLARGG_APU=1'),
    'clownmdemu': ('.', '.', ''),
    'blastem': ('.', '.', ''),
    'gametank': ('.', 'libretro-common/include', ''),
    'melonds': ('src/libretro', 'src/libretro/libretro-common/include', 'RV_CATEGORIES'),
    'race': ('libretro', 'libretro-common/include', ''),
    'sameboy': ('libretro', 'libretro/libretro-common/include', 'RV_CATEGORIES'),
    'sameduck': ('.', 'libretro', ''),
    'snes9x2002': ('libretro', 'libretro/libretro-common/include', 'RV_CATEGORIES'),
    'vba_next': ('libretro', 'libretro-common/include', 'THREADED_RENDERER DEFAULT_THREADED_RENDERER_ENABLED=0'),
    'vbam': ('src/libretro', 'src/libretro/libretro-common/include', 'RV_CATEGORIES'),
    'mesen': ('Libretro', 'Libretro', 'RV_CATEGORIES'),
    'mesen-s': ('.', 'Libretro', ''),
    'chimerasnes': ('.', 'libretro-common/include', 'RV_CATEGORIES'),
    'stella': ('.', 'src/os/libretro', ''),
    'stella2023': ('.', 'src/os/libretro', ''),
    'bsnes': ('bsnes/target-libretro', 'bsnes/target-libretro', 'RV_CATEGORIES'),
    'bsnes_hd_beta': ('bsnes/target-libretro', 'bsnes/target-libretro', ''),
    'smsplus': ('source/ports/libretro', 'source/ports/libretro/libretro-common/include', 'HAVE_NTSC'),
    'genesis_plus_gx_wide': ('libretro', 'libretro/libretro-common/include',
                             'RV_CATEGORIES CORE_NAME="genesis_plus_gx_wide" FRONTEND_SUPPORTS_RGB565 '
                             'M68K_OVERCLOCK_SHIFT=20 Z80_OVERCLOCK_SHIFT=20 HAVE_OPLL_CORE HAVE_YM3438_CORE '
                             'USE_PER_SOUND_CHANNELS_CONFIG USE_16BPP_RENDERING'),
    'nestopia': ('libretro', 'libretro/libretro-common/include', 'RV_CATEGORIES'),
    'quicknes': ('libretro', 'libretro/libretro-common/include', 'RV_CATEGORIES'),
    'snes9x2010': ('libretro', 'libretro/libretro-common/include', 'RV_CATEGORIES'),
    'snes9x2005': ('.', 'libretro-common/include', 'RV_CATEGORIES'),
    'mednafen_supafaust': ('.', '.', ''),
    'mednafen_gba': ('.', 'libretro-common/include', ''),
    'mednafen_lynx': ('.', 'libretro-common/include', 'RV_CATEGORIES'),
    'mednafen_pce': ('.', 'libretro-common/include', 'RV_CATEGORIES'),
    'gearboy': ('platforms/libretro', 'platforms/libretro', 'RV_CATEGORIES'),
    'geargrafx': ('platforms/libretro', 'platforms/libretro', 'RV_CATEGORIES'),
    'virtualjaguar': ('.', 'libretro-common/include', 'RV_CATEGORIES'),
    'cap32': ('.', 'libretro-common/include', ''),
    'atari800': ('libretro', 'libretro/libretro-common/include', 'RV_CATEGORIES'),
    'pokemini': ('libretro', 'libretro/libretro-common/include', ''),
    'mednafen_ngp': ('.', 'libretro-common/include', ''),
    'gearsystem': ('platforms/libretro', 'platforms/libretro', 'RV_CATEGORIES'),
    'a5200': ('libretro', 'libretro/libretro-common/include', 'RV_CATEGORIES'),
    'handy': ('libretro', 'libretro-common/include',
              'RV_CATEGORIES FRONTEND_SUPPORTS_XRGB8888 FRONTEND_SUPPORTS_RGB565'),
    'gambatte': ('libgambatte/libretro', 'libgambatte/libretro-common/include', 'VIDEO_RGB565'),
    'mgba': ('src/platform/libretro', 'src/platform/libretro', 'M_CORE_GB M_CORE_GBA COLOR_16_BIT COLOR_5_6_5'),
    'stella2014': ('.', 'libretro-common/include', ''),
    'prosystem': ('core', 'libretro-common/include', ''),
    'mednafen_pce_fast': ('.', 'libretro-common/include', ''),
    'mednafen_supergrafx': ('.', 'libretro-common/include', ''),
    'mednafen_vb': ('.', 'libretro-common/include', 'VB_VR_ENABLED=0'),
    'mednafen_wswan': ('.', 'libretro-common/include', ''),
    'potator': ('platform/libretro', 'platform/libretro/libretro-common/include', ''),
    'picodrive': ('platform/libretro', 'platform/libretro/libretro-common/include', ''),
}

DRIVER = r"""
#include <stdio.h>
#include <stdbool.h>
#include <libretro_core_options.h>
static bool emit(unsigned cmd, void *data) {
    if (cmd == RETRO_ENVIRONMENT_GET_CORE_OPTIONS_VERSION) {
        *(unsigned *)data = 0;
        return true;
    }
    if (cmd != RETRO_ENVIRONMENT_SET_VARIABLES) return false;
    const struct retro_variable *v = data;
    for (size_t i = 0; i <= 256; ++i) {
        if (!v[i].key) return true;
        printf("%s\t%s\n", v[i].key, v[i].value);
    }
    return false;
}
int main(void) {
#ifdef RV_DCGB
    for (size_t i = 0; i < 257; ++i) {
        struct retro_core_option_v2_definition *d = core_options_us + i;
        if (!d->key) return 0;
        if (!d->values[0].value) return 1;
        printf("%s\tv; %s", d->key, d->values[0].value);
        for (size_t j = 1; j < RETRO_NUM_CORE_OPTION_VALUES_MAX && d->values[j].value; ++j)
            printf("|%s", d->values[j].value);
        puts("");
    }
    return 1;
#elif defined(RV_CATEGORIES)
    bool categories = false;
    libretro_set_core_options(emit, &categories);
#else
    libretro_set_core_options(emit);
#endif
    return 0;
}
"""


def blastem_header(archive):
    """Read model names from the same bundled configuration as the core."""
    source = blastem_options(archive.extractfile('libblastem.c').read())
    models = archive.extractfile('systems.cfg').read()
    entries = re.findall(rb'^(\w+) \{(.*?)^\}', models, re.M | re.S)
    rows = []
    for name, data in sorted(entries):
        if re.search(rb'^\s*show\s+no\s*$', data, re.M):
            continue
        vdp = re.search(rb'^\s*vdp\s+(\w+)', data, re.M)
        genesis = vdp is None or vdp[1] == b'genesis'
        rows.append((b'' if genesis else b'if (!genesis_only) ') +
                    b'values[state.num++].value = "' + name + b'";')
    require(0 < len(rows) <= 32, 'Unexpected model table')
    # Use the pinned implementation of the core's legacy option emitter.
    # Replace only the full emulator's config-tree walk with its static data.
    fields = source[source.index(b'static const struct {'):source.index(b'static void model_iter')]
    functions = source[source.index(b'static void collect_models'):source.index(b'static void publish_core_options(')]
    walk = b'tern_foreach(get_systems_config(), model_iter, &state);'
    require(functions.count(walk) == 1, 'Model enumeration changed')
    return (b'#include <stdlib.h>\n#include <string.h>\n#include "libretro.h"\n#include "system.h"\n'
            + fields + functions.replace(walk, b'\n'.join(rows))
            + b'\nstatic void libretro_set_core_options(retro_environment_t cb) {'
              b' build_dynamic_values(); publish_core_options_v0(cb); }\n')


def jgenesis_options(source):
    """Read the pinned Rust legacy table. The first value is the default."""
    pairs = r'\(c"([^"]*)",\s*c"[^"]*"\)'
    constants = dict(re.findall(r'const (\w+): &\[\(&CStr, &CStr\)\]\s*=\s*&\[(.*?)\];',
                                source, re.S))
    table = source.split('pub static OPTIONS: &[CoreOption] = &[', 1)[1].split('\n];', 1)[0]
    items = {}
    for row in table.split('CoreOption {')[1:]:
        key = re.search(r'key:\s*c"(jgenesis_\w+)"', row)[1]
        value = row.split('values:', 1)[1].strip()
        raw = value[2:value.index(']')] if value.startswith('&[') else constants[value.split(',')[0]]
        choices = re.findall(pairs, raw)
        require(key not in items and choices and all(choices)
                and len(set(choices)) == len(choices) == raw.count('(c"'), 'Invalid ' + key)
        items[key] = choices
    require(len(items) == 41, 'Missing jgenesis options')
    return items


def vice_header(archive):
    """Inspect only the VICE definitions with the worker's empty system directory."""
    def text(name):
        return archive.extractfile('libretro/libretro-' + name).read().decode().replace('\r\n', '\n')

    mapper, header, code = text('mapper.h'), text('core.h'), text('core.c')
    keys = mapper[mapper.index('#define TOGGLE_VKBD'):mapper.index('#define JOYPAD_N')]
    keys += mapper[mapper.rindex('typedef struct', 0, mapper.index('} retro_keymap;')):
                   mapper.index('\n};', mapper.index('static retro_keymap retro_keys')) + 3]
    options = header[header.index('#define MANUAL_CROP_OPTIONS'):header.index('/* Statusbar */')]
    body = code[code.index('static void retro_set_core_options()\n{'):
                code.index('static const struct retro_controller_description joyport_controllers')]
    body = body.replace('static void retro_set_core_options()',
                        'static void libretro_set_core_options(retro_environment_t environ_cb)')
    body = body.replace('free_vice_core_options();', '')
    body = (body[:body.index('char machine_directory')] +
            body[body.index('option_defs_us[i].values[j].value = NULL;', body.index('retro_closedir(cart_dir);')):])
    body = body[:body.index('/* Info sublabel */')] + body[body.index('      }\n      ++i;', body.index('/* Info sublabel */')):]
    return (b'#include <libretro.h>\n#include <string.h>\n#include <stdlib.h>\n'
            b'#define ARCHDEP_PRINTER_DEFAULT_DEV1 "vice_printer.txt"\n'
            b'static bool libretro_supports_option_categories;\n' +
            (keys + '\n' + options + '\n').encode() + vice_hotkeys(body.encode()))


def st_header(archive):
    header = archive.extractfile('core/core_internal.h').read()
    mapper = header[header.index(b'#define OPTION_PAD_STICK()'):header.index(b'/* end of OPTION_PAD define */')]
    conf = archive.extractfile('core/core_config.c').read()
    data = conf[conf.index(b'const char* const NUMBERS'):conf.index(b'static const struct retro_core_options_v2')]
    # No system folder extras. The twelve RetroPad button tables are
    # populated at registration time with sequential strings.
    return (b'#include <libretro.h>\n#include <string.h>\n#include <stdlib.h>\n'
            + mapper + b'\n\n' + data + b'''
#define CORE_OPTIONS_COUNT (sizeof CORE_OPTION_DEF / sizeof CORE_OPTION_DEF[0])
''' + HATARI_V0 + b'''
static void libretro_set_core_options(retro_environment_t cb) {
    int pads = 0;
    for (struct retro_core_option_v2_definition *d = CORE_OPTION_DEF; d->key; ++d) {
        if (!strncmp(d->key, "hatarib_pad", 11) && d->values[1].label &&
                !strcmp(d->values[1].label, "Fire")) {
            ++pads;
            for (int i = 0; i < 128 && d->values[i].label; ++i) d->values[i].value = NUMBERS[i];
        }
    }
    if (pads != 48 || !rv_options(cb)) exit(1);
}
''')


def amiga_header(archive):
    """Reproduce the secondary input table and empty private ROM folders."""
    code = archive.extractfile('libretro/libretro-core.c').read().decode()
    mapper = archive.extractfile('libretro/libretro-mapper.h').read().decode()
    k = mapper.index('} retro_keymap;')
    keys = mapper[mapper.rindex('typedef struct', 0, k):mapper.index('};', k) + 2]
    defines = '\n'.join(x for x in mapper.splitlines() if x.startswith('#define ') and ' ' in x[8:])
    macro = code[code.index('#define CORE_OPTION_VALUE_RANGE'):code.index('bool libretro_runloop_active')]
    header = archive.extractfile('libretro/libretro-core.h').read().decode()
    start = header.index('#define ANALOG_STICK_SPEED_OPTIONS')
    macro += header[start:header.index('\n\n', start)] + '\n'
    body = code[code.index('static void retro_set_core_options()\n{'):
                code.index('static const struct retro_controller_description joyport_controllers')]
    body = body.replace('static void retro_set_core_options()',
                        'static void libretro_set_core_options(retro_environment_t environ_cb)')
    body = body.replace('free_puae_core_options();', '')
    for which in ('system directory for Kickstarts', 'system data directory for cartridges'):
        begin = body.index('/* Scan ' + which)
        end = body.index('option_defs_us[i].values[j].value = NULL;', begin)
        body = body[:begin] + body[end:]
    return ('#include <libretro.h>\n#include <stdlib.h>\n#include <string.h>\n'
            'static bool libretro_supports_option_categories;\n'
            + '\n'.join((defines, keys, macro, vice_hotkeys(body.encode()).decode()))).encode()


def inspect(name, source, directory):
    directory.mkdir()
    repo, commit, pin = SOURCES[name]
    archive = source / repo / 'tree.tar'
    require(digest(archive) == pin, 'Option source differs')
    folder, headers, defines = HEADERS[name]
    with tarfile.open(archive, 'r:') as handle:
        if name == 'dosbox':
            # The adapter concatenates two static lists into one V0
            # variable table. Keep the upstream order in both lists.
            code = handle.extractfile('libretro/libretro.cpp').read().decode()
            start = code.index('static const CoreOption core_options[]')
            end = code.index('};', code.index('static const retro_variable pad_options[]'))
            tables = code[start:end]
            entries = re.findall(r'\{\s*"(dosbox_x_\w+)",\s*(?:"[^"]+",\s*)?"[^"]*?; ([^"]+)"\s*\}', tables)
            items = {k: s.split('|') for k, s in entries}
            require(len(items) == len(entries) == tables.count('"dosbox_x_') == 14
                    and all(all(v) and len(v) == len(set(v)) for v in items.values()),
                    'DOSBox-X option tables changed')
            data = dict(commit=commit, choices=items)
            with (directory.parent/(name+'.json')).open('x') as out:
                out.write(json.dumps(data, ensure_ascii=True, indent=2)+'\n')
            return
        if name == 'jgenesis':
            source_rs = handle.extractfile('src/options.rs').read()
            (directory/'options.rs').write_bytes(source_rs)
            items = jgenesis_options(source_rs.decode())
            data = dict(commit=commit, choices=items)
            with (directory.parent/(name+'.json')).open('x') as out:
                out.write(json.dumps(data, ensure_ascii=True, indent=2, sort_keys=True)+'\n')
            return
        handle.extractall(directory, members=[m for m in handle if m.isfile() and m.name.endswith('.h')],
                          filter='data')
        if name == 'puzzlescript':
            upstream, rev, sha, headers_used = GITLINKS[name]['src/libretro']
            common = source / dependency_key(name, upstream, rev) / 'tree.tar'
            require(digest(common) == sha, 'PuzzleScript header pin mismatch')
            with tarfile.open(common, 'r:') as libretro:
                for header in headers_used:
                    (directory / folder / Path(header).name).write_bytes(libretro.extractfile(header).read())
        if name == 'fmsx':
            body = handle.extractfile('libretro.c').read()
            mapping = body[body.index(b'typedef struct\n{\n   int retro;'):body.index(b'keymap_t keybemu2_map[]')]
            select = body[body.index(b'static char *custom_keyboard_fmsx_to_name'):
                          body.index(b'\n}', body.index(b'static char *custom_keyboard_fmsx_to_name'))+2]
            listing = body[body.index(b'static char *custom_keyboard_values'):
                           body.index(b'\n}', body.index(b'static char *custom_keyboard_values'))+2]
            options = body[body.index(b'char* up_value = custom_keyboard_values'):
                           body.index(b'environ_cb = cb;', body.index(b'char* up_value = custom_keyboard_values'))]
            msx = handle.extractfile('fMSX/MSX.h').read()
            constants = b'\n'.join(re.findall(rb'^#define (?:KBD|JST)_\w+\s+0x[0-9A-Fa-f]+', msx, re.M))
            (directory/'libretro_core_options.h').write_bytes(
                b'#include "libretro.h"\n#include <string.h>\n' + constants + b'\n' + mapping + select + b'\n' +
                listing + b'\nstatic void libretro_set_core_options(retro_environment_t cb) {\n' +
                options + b'cb(RETRO_ENVIRONMENT_SET_VARIABLES, (void*)vars); }\n')
        if name == 'mesen2':
            body = handle.extractfile('Libretro/libretro.cpp').read()
            keys = body[body.index(b'static constexpr const char* MesenNtscFilter'):body.index(b'uint32_t defaultPalette')]
            options = body[body.index(b'static const retro_core_option_v2_definition option_defs'):
                           body.index(b'static retro_core_options_v2 core_opt_info')]
            (directory/folder/'libretro_core_options.h').write_bytes(
                b'#include <libretro.h>\n#include <string>\n#include <cstring>\n' + keys + options +
                b'static void libretro_set_core_options(retro_environment_t env_cb) {' + MESEN_V0 + b'}\n')
        if name == 'hatari':
            body = handle.extractfile('src/retro/options.c').read()
            start = body.index(b'static struct retro_core_option_v2_category option_cats_us')
            end = body.index(b'static bool Core_GetVariable', start)
            (directory/folder/'libretro_core_options.h').write_bytes(
                b'#include <string.h>\n#include <stdlib.h>\n#include <libretro.h>\n' + body[start:end])
        if name.startswith('vice_'):
            (directory/'libretro_core_options.h').write_bytes(vice_header(handle))
        if name in ('puae', 'puae2021'):
            (directory/'libretro_core_options.h').write_bytes(amiga_header(handle))
        if name == 'hatarib':
            (directory/'libretro_core_options.h').write_bytes(st_header(handle))
        if name == 'dosbox_pure':
            header = handle.extractfile('core_options.h').read()
            header = header.replace(b'// dynamically filled in retro_init', b'{ "disabled", "Disabled" }')
            (directory/'libretro_core_options.h').write_bytes(
                b'#include <libretro.h>\n#include <cstring>\n#include <cstdlib>\nclass Section;\n'
                b'#define DBP_DEFAULT_SAMPLERATE_STRING "48000"\n' + header + b'\n' + DOS_V0 +
                b'static void libretro_set_core_options(retro_environment_t cb) { if (!rv_options(cb)) exit(1); }\n')
        tables = {
            'desmume2015': ('desmume/src/libretro/libretro.cpp', b'static const retro_variable values[]', b'values'),
            'fuse': ('src/libretro.c', b'static const struct retro_variable core_vars[]', b'core_vars'),
            '81': ('src/libretro.cpp', b'static const struct retro_variable core_vars[]', b'core_vars'),
            'crocods': ('libretro.c', b'static const struct retro_variable vars[]', b'vars'),
            'theodore': ('src/libretro.c', b'static const struct retro_variable prefs[]', b'prefs'),
            'noods': ('src/libretro/libretro.cpp', b'static const retro_variable values[]', b'values'),
            'tia': ('src/libretro.c', b'static const struct retro_variable core_options_v0[]', b'core_options_v0'),
            'gametank': ('src/libretro.cpp', b'static const retro_variable vars[]', b'vars'),
            'sameduck': ('libretro/libretro.c', b'static const struct retro_variable vars_single[]', b'vars_single'),
            'stella': ('src/os/libretro/libretro.cxx', b'static struct retro_variable variables[]', b'variables'),
            'stella2023': ('src/os/libretro/libretro.cxx', b'static struct retro_variable variables[]', b'variables'),
            'mesen-s': ('Libretro/libretro.cpp', b'static constexpr struct retro_variable vars[]', b'vars'),
            'cap32': ('libretro/libretro-core.c', b'static struct retro_variable variables[]', b'variables'),
            'mednafen_supafaust': ('libretro.cpp', b'static const struct retro_variable options[]', b'options'),
            'mednafen_gba': ('libretro.cpp', b'static const struct retro_variable vars[]', b'vars'),
        }
        if name == 'clownmdemu':
            upstream, rev, sha, _ = GITLINKS[name]['libretro-common']
            common = source / dependency_key(name, upstream, rev) / 'tree.tar'
            require(digest(common) == sha, 'ClownMDEmu header pin mismatch')
            with tarfile.open(common, 'r:') as libretro:
                (directory/'libretro.h').write_bytes(libretro.extractfile('include/libretro.h').read())
            (directory/'libretro_core_options.h').write_bytes(handle.extractfile('source/options.h').read())
        elif name == 'blastem':
            (directory/'libretro_core_options.h').write_bytes(blastem_header(handle))
        elif name in tables:
            # No options header on this revision. Extract the same V0
            # table used by the core without invoking an emulator.
            path, signature, variable = tables[name]
            src = handle.extractfile(path).read().replace(b'\r', b'')
            start = src.index(signature)
            table = src[start:src.index(b'};', start)+2]
            if name == 'desmume2015':
                table = legacy_screen_gap(table).replace(b'const retro_variable', b'const struct retro_variable')
            if name in ('fuse', '81'):
                macros = re.findall(rb'^#define (?:SPECTRUMKEYS|VOLUME_LEVELS|ZX81KEYS) "[^"\n]+"$',
                                    src[:start], re.MULTILINE)
                require(len(macros) == (2 if name == 'fuse' else 1), 'Unexpected key list')
                table = b'\n'.join(macros + [table])
            if name == 'theodore':
                table = b'#define PACKAGE_NAME "theodore"\n' + table
                upstream, rev, sha, _ = GITLINKS[name]['src/libretro-common']
                common = source / dependency_key(name, upstream, rev) / 'tree.tar'
                require(digest(common) == sha, 'Theodore header pin mismatch')
                with tarfile.open(common, 'r:') as libretro:
                    (directory/'libretro.h').write_bytes(libretro.extractfile('include/libretro.h').read())
            if name in ('gametank', 'noods'):
                table = table.replace(b'const retro_variable', b'const struct retro_variable')
                table = table.replace(b'nullptr', b'NULL')
            if name == 'mesen-s':
                table = table.replace(b'static constexpr', b'static const')
                for key, value in re.findall(
                        rb'static constexpr const char\* (\w+) = ("[^"]+");', src[:start]):
                    table = re.sub(rb'\b' + key + rb'\b', value, table)
            (directory/'libretro_core_options.h').write_bytes(
                b'#include <libretro.h>\n'+table+b'\nstatic void libretro_set_core_options('
                b'retro_environment_t cb) { cb(RETRO_ENVIRONMENT_SET_VARIABLES, (void*)'+variable+b'); }\n')
    if name == 'doublecherrygb':
        header = directory/folder/'libretro_core_options.h'
        header.write_bytes(cherry_options(header.read_bytes()))
    compiler = '/usr/bin/g++' if name in ('dosbox_pure', 'mesen2') else '/usr/bin/gcc'
    driver = DRIVER.replace('*v = data;', '*v = (const struct retro_variable *)data;')
    if name == 'hatari2014':
        with tarfile.open(archive, 'r:') as handle:
            source_c = handle.extractfile('libretro/libretro.c').read().decode().replace('\r', '')
        start = source_c.index('/* Fill in the values for all the retro mappers */')
        end = source_c.index('void retro_set_environment(', start)
        driver = driver.replace('static bool emit(', '#include "libretro/hatari-mapper.h"\n'
                                'static void populate(void) {\n' + source_c[start:end] + 'static bool emit(')
        driver = driver.replace('int main(void) {', 'int main(void) { populate();')
    (directory/'rv.c').write_text(driver)
    flags = ['-D'+key for key in defines.split()]
    if name == 'mupen64plus_next':
        flags.extend(('-Icustom', '-Imupen64plus-core/src'))
    if name in ('gambatte', 'mgba', 'mednafen_pce_fast', 'mednafen_supergrafx', 'mednafen_wswan', 'picodrive'):
        flags.append('-DRV_CATEGORIES')
    if name not in ('snes9x2005', 'snes9x2005_plus', 'snes9x2010', 'chimerasnes'):
        flags.append('-DHAVE_NO_LANGEXTRA')
    if name == 'genesis_plus_gx_wide':
        flags.append('-fgnu89-inline')  # External inline definition in this header.
    with (directory.parent/(name+'.log')).open('xb') as out:
        isolated(directory, [compiler, '-I'+folder, '-I'+headers, *flags,
                             '-D__LIBRETRO__', '-o', 'rv', 'rv.c'], out)
    text = directory.parent/(name+'.txt')
    with text.open('xb') as out:
        isolated(directory, ['/src/rv'], out)
    items = {}
    for line in text.read_text().splitlines()[1:-2]:
        key, string = line.split('\t', 1)
        _, choices = string.split('; ', 1)
        values = choices.split('|')
        require(key and key not in items and all(values) and len(values) == len(set(values)),
                'Invalid key or choice ' + key)
        items[key] = values
    require(not items if name == 'crocods' else 0 < len(items) <= 256, 'Option inventory differs')
    data = dict(commit=commit, choices=items)
    (directory.parent/(name+'.json')).write_text(json.dumps(data, ensure_ascii=True, indent=2) + '\n')
    print(name, len(items), {k:v[0] for k,v in items.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("names", nargs='+', choices=HEADERS)
    args = parser.parse_args()
    args.output.mkdir()
    for name in args.names:
        inspect(name, args.source, args.output/name)
