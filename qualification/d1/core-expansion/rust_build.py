"""Offline inputs for pinned Rust cores. Never call rustup or a tool installer."""

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
import tomllib


HOST = 'x86_64-unknown-linux-gnu'
CHANNEL = '1.99.1'
MANIFEST = 'fb152be80975c194aa5fc684b2aec3a6e14e2b855efe2faa4e5f8ae6e590f463'
ENGINE = '0a00c47ba7a16bd6e77ef7e0b6c8fab2fc603cba'
ENGINE_SHA = '4f8aa949d8d5e396e8b51679f25e594b80d03db17d73e096c31683b5376b751f'
UPSTREAM = 'https://github.com/jsgroth/jgenesis'
CRATES = 'registry+https://github.com/rust-lang/crates.io-index'


def require(condition, why):
    if not condition:
        raise ValueError(why)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def unpack(source, expected, dest, *, component='', strip='', skip_readme=False):
    """Only extract regular files, with a fresh destination for every byte."""
    require(source.is_file() and digest(source) == expected, 'Input differs ' + source.name)
    with tarfile.open(source) as tf:
        for member in tf:
            if member.isdir():
                continue
            path = PurePosixPath(member.name)
            require(not path.is_absolute() and '..' not in path.parts, 'Invalid path')
            if strip:
                path = path.relative_to(strip)
            if (skip_readme and path == PurePosixPath('libretro-rs/README.md')
                    and member.issym() and member.linkname == '../README.md'):
                continue
            if component:
                if path.parts[:1] != (component,) or path.parts[1:2] not in (('bin',), ('lib',)):
                    continue
                path = PurePosixPath(*path.parts[1:])
            require(member.isfile() and path.parts, 'Unexpected entry in ' + source.name)
            file = dest / path
            file.parent.mkdir(parents=True, exist_ok=True)
            with tf.extractfile(member) as inp, file.open('xb') as out:
                while block := inp.read(1024 * 1024):
                    out.write(block)
            if member.mode & 0o111:
                file.chmod(0o700)
    require(digest(source) == expected, 'Input changed ' + source.name)


def prepare_tools(dist, root, release=CHANNEL, manifest=MANIFEST):
    # The manifest is pinned after detached signature verification with
    # Rust release key 108F66205EAEB0AAA8DD5E1C85AB96E6FA1BE5FE.
    channel = dist / f'channel-rust-{release}.toml'
    require(digest(channel) == manifest, 'Unexpected release manifest')
    packages = tomllib.loads(channel.read_text())['pkg']
    pins = {channel.name: manifest}
    for name in ('rustc', 'rust-std', 'cargo'):
        item = packages[name]['target'][HOST]
        version = f'{name}-{release}-{HOST}'
        archive = dist / f'{version}.tar.xz'
        require(item['xz_url'].endswith('/' + archive.name), 'Wrong component')
        component = 'rust-std-' + HOST if name == 'rust-std' else name
        unpack(archive, item['xz_hash'], root / 'tool', component=component, strip=version)
        pins[archive.name] = item['xz_hash']
    return pins


def vendor(dist, root, *, gitref=None, project=None, selected=None, folder='vendor'):
    pins = {}
    packages = selected if selected is not None else tomllib.loads((root/'Cargo.lock').read_text())['package']
    for item in packages:
        if item.get('source') != CRATES:
            require(selected is None and (item.get('source') == gitref or (
                'source' not in item and item['name'] == project)), 'Unpinned source')
            continue
        version = item['name'] + '-' + item['version']
        require(re.fullmatch('[A-Za-z0-9._+-]+', version), 'Unsafe crate name')
        package = dist / (version + '.crate')
        target = root/folder/version
        unpack(package, item['checksum'], target, strip=version)
        pins[package.name] = item['checksum']
        files = {str(p.relative_to(target)): digest(p) for p in target.rglob('*') if p.is_file()}
        with (target/'.cargo-checksum.json').open('x') as out:
            json.dump({'package': item['checksum'], 'files': files}, out, sort_keys=True)
    (root/'.cargo').mkdir(exist_ok=True)
    with (root/'.cargo/config.toml').open('x') as out:
        out.write('[source.crates-io]\nreplace-with="pinned"\n[source.pinned]\n'
                  f'directory="{folder}"\n')
    return pins


def prepare_jgenesis(source, root):
    dist = source.parent/'rust-199'
    rust = prepare_tools(dist, root)
    gitref = f'git+{UPSTREAM}?rev={ENGINE}#{ENGINE}'
    crates = vendor(dist, root, gitref=gitref, project='jgenesis-libretro')
    engine = source / ('jsgroth--jgenesis@' + ENGINE[:10]) / 'tree.tar'
    unpack(engine, ENGINE_SHA, root/'engine')
    packages = {}
    for path in sorted((root/'engine').rglob('Cargo.toml')):
        package = tomllib.loads(path.read_text()).get('package')
        if package:
            require(package['name'] not in packages, 'Ambiguous engine package')
            packages[package['name']] = path.parent.relative_to(root).as_posix()
    manifest = root/'Cargo.toml'
    deps = tomllib.loads(manifest.read_text())['dependencies']
    text = manifest.read_text()
    for name, entry in deps.items():
        if isinstance(entry, dict) and 'git' in entry:
            require(entry == {'git': UPSTREAM, 'rev': ENGINE}, 'Unpinned engine dependency')
            old = f'\n{name} = {{ git = "{UPSTREAM}", rev = "{ENGINE}" }}'
            require(text.count(old) == 1, 'Dependency changed')
            text = text.replace(old, f'\n{name} = {{ path = "{packages[name]}" }}')
    manifest.write_text(text)
    lock = root/'Cargo.lock'
    lock.write_text(lock.read_text().replace(f'source = "{gitref}"\n', ''))
    inputs = {'engine': [UPSTREAM, ENGINE, ENGINE_SHA], 'tools': rust, 'dependencies': crates,
              'driver': digest(Path(__file__)), 'Cargo.toml': digest(manifest), 'Cargo.lock': digest(lock)}
    inputs.update(memory_adapter(root))
    return inputs



def memory_adapter(root):
    """Expose the engine's own mutable cartridge memory through libretro.

    The sandbox never hands the engine a writable save directory. The SDK
    copies the region synchronously between calls and re-queries it after
    loading a state. No mutating shared references or retained pointers.
    """
    receipts = {}

    def replace(file, old, new, until=None):
        path = root/file
        text = path.read_text()
        require(text.count(old) == 1, 'Overlay input differs ' + file + ' ' + old[:40])
        if until:
            start = text.index(old)
            old = text[start:text.index(until, start)]
        path.write_text(text.replace(old, new))
        receipts[file] = digest(path)

    def methods(file, ty, code):
        begin = 'impl ' + ty + ' {'
        replace('engine/backend/' + file + '.rs', begin, begin + '\n' + code + '\n')

    methods('genesis-components/src/cartridge/external', 'ExternalMemory', """
    pub fn rv_data(&mut self) -> &mut [u8] {
        if !self.is_persistent() { return &mut []; }
        match self {
            Self::Ram(ram) => &mut ram.ram,
            Self::Eeprom { chip, .. } => chip.get_memory_mut(),
            Self::None => &mut [],
        }
    }""")
    methods('genesis-components/src/cartridge', 'Cartridge', """
    pub fn rv_data(&mut self) -> &mut [u8] { self.external.rv_data() }""")
    methods('smsgg-core/src/memory', 'Memory', """
    pub fn rv_data(&mut self) -> &mut [u8] { &mut self.cartridge.ram }""")
    methods('gb-core/src/cartridge/mappers', 'Mbc2', """
    pub fn rv_data(&mut self) -> &mut [u8] { self.ram.as_mut() }""")
    methods('gb-core/src/cartridge', 'Cartridge', """
    pub fn rv_data(&mut self) -> &mut [u8] {
        if !self.has_battery() { return &mut []; }
        match &mut self.mapper {
            Mapper::Mbc2(mbc2) => mbc2.rv_data(),
            _ => &mut self.sram,
        }
    }""")
    methods('nes-core/src/bus/cartridge', 'Mapper', """
    pub(crate) fn rv_data(&mut self) -> Option<&mut [u8]> {
        match self {
            Mapper::BandaiFcg(m) if m.eeprom().is_some() => return None,
            Mapper::Namco163(m) if m.has_battery_backed_internal_ram() => return None,
            Mapper::Unrom512(m) if m.is_flashable() => return None,
            _ => {}
        }
        let cart = match_each_variant!(self, m => &mut m.cartridge);
        if !cart.has_ram_battery { return Some(&mut []); }
        Some(&mut cart.prg_ram)
    }""")
    methods('pce-core/src/cartridge', 'HuCard', """
    pub fn rv_data(&mut self) -> &mut [u8] {
        match &mut self.mapper {
            Mapper::Populous { sram, .. } => sram.as_mut_slice(),
            _ => &mut [],
        }
    }""")
    methods('snes-core/src/memory/cartridge', 'Cartridge', """
    pub fn rv_data(&mut self) -> Option<&mut [u8]> {
        if !self.has_battery() { return Some(&mut []); }
        match self {
            Self::LoRom { sram, .. } | Self::HiRom { sram, .. }
            | Self::ExHiRom { sram, .. } | Self::DspLoRom { sram, .. }
            | Self::DspHiRom { sram, .. } => Some(sram),
            _ => None,
        }
    }""")
    methods('snes-core/src/memory', 'Memory', """
    pub fn rv_data(&mut self) -> Option<&mut [u8]> { self.cartridge.rv_data() }""")
    for engine, ty, body in (
        ('genesis', 'Genesis', 'self.bus.cartridge_mut().map(|c| c.rv_data())'),
        ('smsgg', 'SmsGg', 'Some(self.memory.rv_data())'),
        ('gb', 'GameBoy', 'Some(self.cartridge.rv_data())'),
        ('nes', 'Nes', 'self.bus.mapper_mut().rv_data()'),
        ('pce', 'PcEngine', 'Some(self.cartridge.rv_data())'),
        ('snes', 'Snes', 'self.memory.rv_data()'),
    ):
        name = ty + 'Emulator'
        methods(engine + '-core/src/api', name, """
    pub fn rv_data(&mut self) -> Option<&mut [u8]> {
        """ + body + """
    }""")
        begin = 'impl System for ' + name + ' {'
        replace('src/systems.rs', begin, begin + """
    fn rv_save(&mut self) -> Option<&mut [u8]> { self.rv_data() }
""")

    replace('src/session.rs', '    const HAS_SOFT_RESET: bool = true;', """
    const HAS_SOFT_RESET: bool = true;
    fn rv_save(&mut self) -> Option<&mut [u8]> { None }
""")
    replace('src/session.rs', 'pub trait CoreSession {', """pub trait CoreSession {
    fn rv_sram(&mut self) -> Option<&mut [u8]>;""")
    begin = 'impl<E: System> CoreSession for Session<E> {'
    replace('src/session.rs', begin, begin + """
    fn rv_sram(&mut self) -> Option<&mut [u8]> { self.emulator.rv_save() }
""")
    begin = 'let mut emulator = create(config.clone(), &mut saves)?;'
    replace('src/session.rs', begin, begin + """
        if emulator.rv_save().is_none() {
            return Err("Unsupported cartridge storage or hardware".into());
        }""")
    replace('src/lib.rs', '/// Save RAM is written directly', """
#[unsafe(no_mangle)]
pub extern "C" fn retro_get_memory_data(id: c_uint) -> *mut c_void {
    if id != 0 { return ptr::null_mut(); }
    guard("retro_get_memory_data", ptr::null_mut(), || {
        core().game.as_mut().and_then(|g| g.loaded.session.rv_sram())
            .filter(|ram| !ram.is_empty())
            .map_or(ptr::null_mut(), |ram| ram.as_mut_ptr().cast())
    })
}

#[unsafe(no_mangle)]
pub extern "C" fn retro_get_memory_size(id: c_uint) -> usize {
    if id != 0 { return 0; }
    guard("retro_get_memory_size", 0, || {
        core().game.as_mut().and_then(|g| g.loaded.session.rv_sram())
            .map_or(0, |ram| ram.len())
    })
}

""", '// Disc control')
    replace('src/frontend.rs', 'use crate::vfs;\n', '')
    replace('src/frontend.rs', '/// Save files are written to', """/// Volatile cache for in-session resets. Persistent data uses SAVE_RAM.
pub struct SaveFiles { current: HashMap<String, Vec<u8>> }

impl SaveFiles {
    pub fn new(_: PathBuf, _: String) -> Self { Self { current: HashMap::new() } }
    fn queue(&mut self, extension: &str, bytes: &[u8]) {
        self.current.insert(extension.into(), bytes.to_vec());
    }
    pub fn has_pending_writes(&self) -> bool { false }
    pub fn flush(&mut self) {}
}

impl SaveWriter for SaveFiles {
    type Err = SaveError;
    fn load_bytes(&mut self, extension: &str) -> Result<Vec<u8>, Self::Err> {
        self.current.get(extension).cloned().ok_or_else(|| SaveError("No current save".into()))
    }

""", '    fn persist_bytes')
    return receipts


RUST_1100 = '5b7037aed7436905b9c8ebc5af92554df9e045408a294a8f08f216ff7687d273'
RETRO = {'rustynes': 'rustynes-libretro', 'boytacean': 'boytacean-libretro',
         'holani': 'holani-retro'}
DEV = ('proptest', 'criterion', 'pretty_assertions', 'realfft')


def packages_for(lock, package):
    entries = {}
    for item in lock:
        for key in (item['name'], item['name'] + ' ' + item['version']):
            entries[key] = None if key in entries else item
    pending, seen = [package], set()
    while pending:
        dependency = pending.pop()
        item = entries.get(dependency)
        require(item, 'Missing or ambiguous dependency ' + dependency)
        key = item['name'], item['version']
        if key in seen:
            continue
        seen.add(key)
        for child in item.get('dependencies', []):
            if 'source' not in item and child.split()[0] in DEV:
                continue
            pending.append(child)
        if item.get('source') == CRATES:
            yield item


def check_lock(lock, pinned):
    # Pruning workspace-only (SDL, GUI, tools, benchmarks) dependencies can
    # change the lock's graph. Never let it select another source or version.
    for package in tomllib.loads(lock.read_text())['package']:
        origin = package.get('source')
        name = package['name'] + '-' + package['version']
        if origin:
            require(origin == CRATES and pinned['crates'].get(name+'.crate') == package['checksum'],
                    'Foreign dependency ' + name)
        else:
            require(name in pinned['local'], 'Unknown local dependency ' + name)
    return digest(lock)


def prepare_libretro(source, root, name):
    dist = source.parent / 'rust-1100'
    lock = root/'Cargo.lock'
    original = tomllib.loads(lock.read_text())['package']
    pins = {'tools': prepare_tools(dist, root, '1.100.1', RUST_1100),
            'inputs': {}, 'patches': {}, 'local': []}

    def edit(path, before, after):
        file = root / path
        text = file.read_text()
        require(text.count(before) == 1, f'Expected one match in {path}')
        file.write_text(text.replace(before, after))
        pins['patches'][path] = digest(file)

    if (root/'.cargo/config.toml').exists():
        # Do not inherit the upstream development workspace's tool aliases,
        # linker selection, or target-CPU flags.
        (root/'.cargo/config.toml').rename(root/'.cargo/upstream.toml')
    if name == 'holani':
        for dep, rev, sha, dest in (
            ('holani', '7871f5cc6a26cf458f1adaaf54c4ccbd3ab3e338',
             '6c6fbf05b63d145710e9fd4ea03ade09852d4f56e33b9d6c80310dfed4d2c9f3', 'engine'),
            ('libretro-rs', 'c3a60b3b69b52b29a463e9895cb2d7fdc5cfc1a6',
             '02afd10ff96524b87e9bdfcabf21b6b39db0fa8ca25b569cfc868bf3d15b55bb', 'bindings'),
        ):
            path = 'LLeny--' + dep + ('@'+rev[:10] if dep == 'libretro-rs' else '')
            archive = source/path/'tree.tar'
            unpack(archive, sha, root/dest, skip_readme=dep == 'libretro-rs')
            pins['inputs'][path] = [rev, sha]
            target = 'bindings/libretro-rs' if dep == 'libretro-rs' else 'engine'
            line = next(s for s in (root/'Cargo.toml').read_text().splitlines() if s.startswith(dep+' = { git'))
            edit('Cargo.toml', line, dep + ' = { path = "'+target+'" }')
            ref = next(item['source'] for item in original if item['name'] == dep)
            require(ref.startswith('git+https://github.com/LLeny/'+dep+'.git?') and
                    ref.endswith('#'+rev), 'Dependency revision differs')
            for item in original:
                if item.get('source') == ref:
                    item.pop('source')
                    edit_line = 'source = "' + ref + '"\n'
                    if edit_line in lock.read_text():
                        lock.write_text(lock.read_text().replace(edit_line, ''))
        # Keep the hardware's 16 MHz timebase independent of LCD redraws.
        # A game can change the display timer or disable it. Use fixed
        # 1/75-second slices, exact audio phase and the last completed LCD.
        lib = 'src/lib.rs'
        # BS93 consists of a directly loadable RAM program. The built-in
        # free boot ROM initializes the chip registers before branching
        # to its cartridge loader at FE2E. Keep that initialization but
        # enter the checked RAM image instead of clocking a fake cartridge.
        lynx = 'engine/src/lynx.rs'
        load = "    pub fn load_cart_from_slice(&mut self, data: &[u8]) -> Result<(), &'static str> {"
        edit(lynx, load, load + """
        if data.get(6..10) != Some(b"BS93") || data.len() <= 10
            || data.len() != u16::from_be_bytes([data[4], data[5]]) as usize
            || u16::from_be_bytes([data[2], data[3]]) < 10
            || self.rom.as_slice()[14..16] != [0x80, 0x1e] {
            return Err("Invalid RAM image");
        }
        let base = u16::from_be_bytes([data[2], data[3]]) - 10;
        if base as usize + data.len() > 0xfc00 || data.starts_with(b"LYNX") {
            return Err("Invalid RAM range");
        }
        self.ram.fill(0);
        self.ram.copy(base, data);
        self.rom.set(0xfe2e, 0x4c);
        self.rom.set(0xfe2f, base as u8);
        self.rom.set(0xfe30, (base >> 8) as u8);""")
        edit(lib, '    lynx: Lynx,', '    lynx: Lynx,\n    program: Vec<u8>,')
        edit(lib, '        Ok(Self {\n            lynx,', '        Ok(Self {\n            lynx,\n            program: data,')
        edit(lib, '        self.lynx.reset();', """        self.lynx.reset();
        self.lynx.load_cart_from_slice(&self.program).expect("previously validated image");
        self.audio_ticks = 0;""")
        raw = (root/lib).read_text()
        edit(lib, raw[raw.index('        match env.get_system_directory() {'):
                      raw.index('        if lynx.load_cart_from_slice')], '')
        edit(lib, 'const SAMPLE_RATE: f64 = 22_050.;', 'const SAMPLE_RATE: f64 = 44_100.;')
        edit(lib, 'const TICKS_PER_AUDIO_SAMPLE: usize = CRYSTAL_FREQUENCY as usize / SAMPLE_RATE as usize;',
             'const STATE_BYTES: usize = 2 * 1024 * 1024;')
        source_text = (root/lib).read_text()
        begin = source_text.index('        let mut input_polling: usize = 0;')
        end = source_text.index('        inputs_polled\n', begin)
        edit(lib, source_text[begin:end], """        let inputs_polled = callbacks.poll_inputs();
        self.buttons(callbacks);
        let mut pcm = [0i16; 588 * 2];
        for pair in pcm.chunks_exact_mut(2) {
            self.audio_ticks += CRYSTAL_FREQUENCY as usize;
            while self.audio_ticks >= SAMPLE_RATE as usize {
                self.lynx.tick();
                self.audio_ticks -= SAMPLE_RATE as usize;
            }
            let sample = self.lynx.audio_sample();
            pair[0] = sample.0;
            pair[1] = sample.1;
        }
        callbacks.upload_audio_frame(&pcm);
        let _ = self.lynx.redraw_requested();
        self.blit_screen(callbacks);
""")
        edit(lib, '        let _ = callbacks.poll_inputs();\n', '')
        # No unverified sideways display or writable EEPROM route.
        edit(lib, 'env.set_rotation(rotation).unwrap();', """if !matches!(rotation, ScreenRotation::ZeroDegrees)
            || (data.starts_with(b"LYNX") && data.get(60) != Some(&0)) {
            return Err(CoreError::new());
        }""")
        # postcard's integer lengths vary. Keep a stable outer size and
        # validate the actual payload length and sample remainder on load.
        edit(lib, 'let size = self.lynx.serialize_size();', 'let size = STATE_BYTES;')
        edit(lib, 'match holani::serialize(&self.lynx, data) {', """let n = self.lynx.serialize_size();
        if data.len() != STATE_BYTES || n == 0 || n > STATE_BYTES-8 { return Err(CoreError::new()); }
        data.fill(0);
        data[..4].copy_from_slice(&(n as u32).to_le_bytes());
        data[4..8].copy_from_slice(&(self.audio_ticks as u32).to_le_bytes());
        match holani::serialize(&self.lynx, &mut data[8..8+n]) {""")
        edit(lib, 'match holani::deserialize(data, &self.lynx) {', """if data.len() != STATE_BYTES { return Err(CoreError::new()); }
        let n = u32::from_le_bytes(data[..4].try_into().unwrap()) as usize;
        let phase = u32::from_le_bytes(data[4..8].try_into().unwrap()) as usize;
        if n == 0 || n > STATE_BYTES-8 || phase >= SAMPLE_RATE as usize
            || data[8+n..].iter().any(|&v| v != 0) { return Err(CoreError::new()); }
        match holani::deserialize(&data[8..8+n], &self.lynx) {""")
        edit(lib, 'self.lynx = lynx;', 'self.audio_ticks = phase;\n                self.lynx = lynx;')
    if name in ('boytacean', 'rustynes'):
        manifest = (root/'Cargo.toml').read_text()
        members = tomllib.loads(manifest)['workspace']['members']
        if name == 'rustynes':
            keep = ['crates/rustynes-' + module for module in
                    ('core', 'cpu', 'ppu', 'apu', 'mappers', 'gamedb', 'libretro')]
            # This Rust wrapper constructs the instance only in get_system_info.
            # Libretro also permits setting up callbacks first. Reuse that
            # idempotent constructor before initial environment registration.
            # Carry the adaptation as a separate path dependency so the
            # registry archive and its checksum file remain unchanged.
            crate = 'rust-libretro-0.3.2'
            checksum = next(item['checksum'] for item in original
                            if item['name'] == 'rust-libretro' and item['version'] == '0.3.2')
            unpack(dist/(crate+'.crate'), checksum, root/'rv-wrapper', strip=crate)
            sig = 'pub unsafe extern "C" fn retro_set_environment(environment: retro_environment_t) {'
            edit('rv-wrapper/src/lib.rs', sig, sig + """
    if RETRO_INSTANCE.is_none() {
        let mut info = std::mem::MaybeUninit::uninit();
        retro_get_system_info(info.as_mut_ptr());
    }""")
            edit('Cargo.toml', '[patch.crates-io]\nrust-libretro-sys =',
                 '[patch.crates-io]\nrust-libretro = { path = "rv-wrapper" }\nrust-libretro-sys =')
        else:
            keep = [item for item in members if item not in ('frontends/console', 'frontends/sdl')]
            edit('build.rs', 'let now_utc = Utc::now();',
                 'let now_utc = chrono::DateTime::<Utc>::from_timestamp(1704067200, 0).unwrap();')
            # LCD-off time is valid on GB, including the very first frame.
            # Submit the current framebuffer once per emulated interval on
            # both handhelds, even if the game toggled the LCD mid-interval.
            path = 'frontends/libretro/src/core.rs'
            text = (root/path).read_text()
            start = text.index('    // obtains the extended information of the game')
            end = text.index('    let mut instance = System::from_rom(data_buffer).unwrap();', start)
            edit(path, text[start:end] + '    let mut instance = System::from_rom(data_buffer).unwrap();',
                 """    if game.is_null() || (*game).path.is_null() || (*game).data.is_null()
        || (*game).size < 0xc0 { return false; }
    let data_buffer = from_raw_parts((*game).data as *const u8, (*game).size);
    let path = CStr::from_ptr((*game).path).to_bytes();
    // Use the verified cartridge suffix. Homebrew need not embed a
    // manufacturer's logo. Keep the fixed marker and header checksum.
    let mut instance = if path.ends_with(b".gba") {
        let sum = data_buffer[0xa0..0xbd].iter()
            .fold(0u8, |sum, &b| sum.wrapping_sub(b)).wrapping_sub(0x19);
        if data_buffer[0xb2] != 0x96 || data_buffer[0xbd] != sum { return false; }
        let mut gba = GameBoyAdvance::new();
        if gba.load_rom(data_buffer).is_err() { return false; }
        System::Gba(gba)
    } else {
        if !(path.ends_with(b".gb") || path.ends_with(b".gbc")) { return false; }
        match System::from_rom(data_buffer) {
            Ok(instance @ System::Gb(_)) => instance,
            _ => return false,
        }
    };""")
            for system, indent, end in [('gb', '            ', '        }\n        System::Gba'),
                                        ('gba', '    ', '}\n\n/// Reads the values')]:
                edit(path, f'let mut last_frame = {system}.ppu_frame();', '')
                text = (root/path).read_text()
                start = text.index(indent+'    // in case a new frame is available')
                stop = text.index('\n'+end, start)
                block = text[start:stop]
                body = block.split('if '+system+'.ppu_frame() != last_frame {\n')[1]
                body = body.split('// obtains the index of the current PPU frame')[0].rstrip()
                edit(path, block, indent+'}\n'+ '\n'.join(line[8:] for line in body.splitlines()))
        require(set(keep) <= set(members), 'Unexpected workspace members')
        block = re.search(r'^members = \[.*?\]', manifest, re.M | re.S).group()
        edit('Cargo.toml', block, 'members = ' + json.dumps(keep))
        for path in keep:
            member = str(Path(path)/'Cargo.toml')
            text = (root/member).read_text()
            for line in text.splitlines():
                if any(line.startswith(key+suffix) for key in DEV for suffix in ('.workspace =', ' =')):
                    edit(member, line+'\n', '')
    pins['crates'] = vendor(dist, root, selected=packages_for(original, RETRO[name]), folder='rv-vendor')
    pins['local'] = sorted(item['name']+'-'+item['version'] for item in original if not item.get('source'))
    if name == 'rustynes':
        pins['local'].append(crate)
    return pins


