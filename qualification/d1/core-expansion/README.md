# Tested direct play in regular RetroVault

Open **Settings → Core Manager** and select a system. You can set up a player
on first Play without installing all the other cores. See the
[setup guide](../../../docs/managed_libretro.md#first-play) for local files
and optional downloads.

The checked inventory covers **126 builds, 61 systems and 186 combinations**.
Each row lists the file types in the managed profile. **Bold** marks that
system’s initial Managed Libretro choice. Your saved selection still takes
precedence and new profiles start with RetroArch.

* **Save and state** means a game save survived a restart and a save state
  restored the expected game state in the diagnostic.
* **State only** means save states were demonstrated. In-game save support
  remains unverified for that combination. Games without a built-in save
  feature still need save states.
* The test is specific to the checked build and cartridge. Check Core Manager
  for format limits, input requirements and exceptions before switching.
  A downloaded RetroArch core has separate compatibility and saves.

| System | Save and state · 129 | State only · 57 |
| --- | --- | --- |
| Amstrad CPC | — | **CrocoDS** `.sna` |
| Amstrad GX4000 | — | **Caprice32** `.cpr` |
| Arduboy | **Arduous** `.hex`<br>Ardens `.hex` | — |
| Atari 2600 | — | **Stella 2014** `.a26`<br>Stella `.a26`<br>Stella 2023 `.a26`<br>Tia `.a26` |
| Atari 5200 | — | **a5200** `.a52`<br>Atari800 `.a52` |
| Atari 7800 | — | **ProSystem** `.a78` |
| Atari 8-bit Computers | — | **Atari800** `.car` |
| Atari Jaguar | **Virtual Jaguar** `.j64` `.jag` | — |
| Atari Lynx | — | **Handy** `.lnx`<br>Beetle Lynx `.lnx`<br>Gearlynx `.lnx`<br>Holani `.lnx` |
| Atari ST | — | **hatarib** `.st`<br>hatari `.st`<br>Hatari2014 `.st` |
| CBM-5x0 | — | **VICE xcbm5x0** `.prg` |
| CBM-II | — | **VICE xcbm2** `.prg` |
| CHIP-8 | **JAXE** `.ch8` `.sc8` `.xo8` | Emux CHIP-8 `.ch8` |
| Commodore 64 | — | **VICE x64** `.prg`<br>VICE x128 `.prg`<br>VICE x64dtv `.prg`<br>VICE x64sc `.prg`<br>VICE xscpu64 `.prg` |
| Commodore Amiga | — | **PUAE** `.adf`<br>PUAE 2021 `.adf` |
| Commodore PET | — | **VICE xpet** `.prg` |
| Commodore Plus/4 | — | **VICE xplus4** `.prg` |
| Commodore VIC-20 | — | **VICE xvic** `.prg` |
| DOS | — | **DOSBox-pure** `.com`<br>DOSBox-X `.com` |
| Dreamcast VMU | — | **VeMUlator** `.vms` |
| Game Boy | **Gambatte** `.gb`<br>Boytacean `.gb`<br>DoubleCherryGB `.gb`<br>Emux GB `.gb`<br>fixGB `.gb`<br>Gearboy `.gb`<br>IroGB `.gb`<br>jgenesis `.gb`<br>Mesen-S `.gb`<br>MesenCE `.gb`<br>mGBA `.gb`<br>SameBoy `.gb`<br>SkyEmu `.gb`<br>TGB Dual `.gb`<br>VBA-M `.gb` | — |
| Game Boy Advance | **mGBA** `.gba`<br>Beetle GBA `.gba`<br>gpSP `.gba`<br>MesenCE `.gba`<br>Meteor `.gba`<br>SkyEmu `.gba`<br>VBA Next `.gba`<br>VBA-M `.gba` | — |
| Game Boy Color | **Gambatte** `.gbc`<br>Boytacean `.gbc`<br>DoubleCherryGB `.gbc`<br>fixGB `.gbc`<br>Gearboy `.gbc`<br>IroGB `.gbc`<br>jgenesis `.gbc`<br>Mesen-S `.gbc`<br>MesenCE `.gbc`<br>mGBA `.gbc`<br>SameBoy `.gbc`<br>SkyEmu `.gbc`<br>TGB Dual `.gbc`<br>VBA-M `.gbc` | — |
| GameTank | **GameTank** `.gtr` | — |
| GCE Vectrex | — | **vecx** `.vec` |
| LowRes NX | **lowresnx** `.nx` | — |
| Lutro | — | **Lutro** `.lutro` |
| Mega Duck | — | **SameDuck** `.bin` |
| MicroW8 | — | **MicroW8** `.uw8` |
| MSX | — | **blueMSX** `.mx1`<br>fMSX `.mx1` |
| MSX2 | — | **blueMSX** `.mx2` |
| My Vision | — | **JollyCV** `.myv` |
| Neo Geo Pocket | **Beetle NeoPop** `.ngp`<br>RACE `.ngp` | — |
| Neo Geo Pocket Color | **Beetle NeoPop** `.ngc` `.ngpc` `.npc`<br>RACE `.ngc` `.ngpc` `.npc` | — |
| NES | **FCEUmm** `.nes` `.unf` `.unif`<br>bnes `.nes`<br>Emux NES `.nes`<br>fixNES `.nes`<br>jgenesis `.nes`<br>Mesen `.nes`<br>MesenCE `.nes`<br>Nestopia `.nes`<br>QuickNES `.nes`<br>RustyNES `.nes` | — |
| Nintendo 64 | **ParaLLEl N64** `.n64` `.v64` `.z64`<br>Mupen64Plus-Next `.n64` `.v64` `.z64` | — |
| Nintendo DS | **melonDS** `.nds`<br>DeSmuME `.nds`<br>DeSmuME 2015 `.nds`<br>NooDS `.nds` | — |
| PC Engine · TurboGrafx-16 | **Beetle PCE Fast** `.pce`<br>Beetle PCE `.pce`<br>Beetle SuperGrafx `.pce`<br>Geargrafx `.pce`<br>MesenCE `.pce` | — |
| Philips P2000T | — | **M2000** `.cas` |
| PICO-8 | **FAKE-08** `.p8` | — |
| PlayStation · PS-X homebrew | **PCSX ReARMed [Interpreter]** `.exe` | — |
| Pokémon Mini | **PokeMini** `.min` | — |
| PuzzleScript | — | **PuzzleScript** `.pz` `.pzp` |
| Sega 32X | **PicoDrive** `.32x` | — |
| Sega Game Gear | **Genesis Plus GX** `.gg`<br>BlastEm `.gg`<br>Gearsystem `.gg`<br>Genesis Plus GX Wide `.gg`<br>jgenesis `.gg`<br>MesenCE `.gg`<br>PicoDrive `.gg`<br>SMS Plus GX `.gg` | — |
| Sega Genesis | **Genesis Plus GX** `.bin` `.gen` `.md` `.smd`<br>BlastEm `.bin` `.gen` `.md` `.smd`<br>ClownMDEmu `.bin` `.gen` `.md`<br>Genesis Plus GX Wide `.bin` `.gen` `.md` `.smd`<br>jgenesis `.bin` `.gen` `.md`<br>PicoDrive `.bin` `.gen` `.md` `.smd` | — |
| Sega Master System | **Genesis Plus GX** `.sms`<br>BlastEm `.sms`<br>Emux SMS `.sms`<br>Gearsystem `.sms`<br>Genesis Plus GX Wide `.sms`<br>jgenesis `.sms`<br>MesenCE `.sms`<br>PicoDrive `.sms`<br>SMS Plus GX `.sms` | — |
| Sega SC-3000 | — | **blueMSX** `.sc`<br>PicoDrive `.sc` |
| Sega SG-1000 | — | **Gearsystem** `.sg`<br>BlastEm `.sg`<br>blueMSX `.sg`<br>Genesis Plus GX `.sg`<br>Genesis Plus GX Wide `.sg`<br>jgenesis `.sg`<br>PicoDrive `.sg` |
| SNES | **Snes9x** `.sfc` `.smc`<br>Beetle bsnes `.sfc` `.smc`<br>Beetle Supafaust `.sfc` `.smc`<br>bsnes `.sfc` `.smc`<br>bsnes 2014 Accuracy `.sfc` `.smc`<br>bsnes 2014 Balanced `.sfc` `.smc`<br>bsnes 2014 Performance `.sfc` `.smc`<br>bsnes C++98 (v085) `.sfc` `.smc`<br>bsnes-hd beta `.sfc` `.smc`<br>bsnes-jg `.sfc` `.smc`<br>bsnes-mercury Accuracy `.sfc` `.smc`<br>bsnes-mercury Balanced `.sfc` `.smc`<br>bsnes-mercury Performance `.sfc` `.smc`<br>ChimeraSNES `.sfc` `.smc`<br>jgenesis `.sfc`<br>Mesen-S `.sfc` `.smc`<br>MesenCE `.sfc`<br>nSide (Super Famicom Accuracy) `.sfc` `.smc`<br>nSide (Super Famicom Balanced) `.sfc` `.smc`<br>Snes9x 2002 `.sfc` `.smc`<br>Snes9x 2005 `.sfc` `.smc`<br>Snes9x 2005 Plus `.sfc` `.smc`<br>Snes9x 2010 `.sfc` `.smc` | — |
| SuperGrafx | **Beetle SuperGrafx** `.sgx`<br>Beetle PCE `.sgx`<br>Geargrafx `.sgx`<br>MesenCE `.sgx` | — |
| Thomson MO5 | — | **theodore** `.m5` |
| Uzebox | **uzem** `.uze` | — |
| Videoton TV-Computer | — | **ep128emu-core** `.crt` |
| Virtual Boy | **Beetle VB** `.vb` `.vboy` | — |
| WASM-4 | **WASM-4** `.wasm` | — |
| Watara Supervision | — | **Potator** `.sv` |
| WonderSwan | **Beetle WonderSwan** `.ws`<br>MesenCE `.ws` | — |
| WonderSwan Color | **Beetle WonderSwan** `.wsc`<br>MesenCE `.wsc` | — |
| ZX Spectrum | — | **Fuse** `.sna` |
| ZX81 | — | **81** `.p` |

## Evidence

The [inventory](VERIFIED.json) retains the original NES and SNES results.
The additional checks used 233 individual cartridge cases, each tested loose
and in a 7z archive, with two sessions per case and form. Those 932 sessions
are separate from installer and catalog checks.

To compare the inventory to the current profiles and build recipes, run
`.venv/bin/python -B qualification/d1/core-expansion/check.py` at the
repository root. This offline check inspects receipt references, build
identities, compatibility and save coverage. It neither runs a game nor
provides independent authentication of the build host.
