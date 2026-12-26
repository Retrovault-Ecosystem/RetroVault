# Managed Libretro in RetroVault

**Managed Libretro is preferred for supported systems.** In regular RetroVault,
open **Settings → Core Manager** to choose a player for one system at a time.
Installed RetroArch users can also select a preferred player in Settings.
Removing RetroArch hides its controls and keeps the saved choices for later.
Reopen the application after installing or removing a player. The Desktop Trial keeps its own player
choices but shares compatible NES and SNES cores and saves.

## Core Manager

A **core** is the part that runs a game. You can look around without installing
anything. For a first Sega game, try **Genesis Plus GX**. A single installation
covers Sega Genesis (Mega Drive), Master System, Game Gear and SG-1000. Each
system has its own switch.

1. Open **Settings → Core Manager**. Search for **Genesis** or **Master System**.
   Select **Genesis Plus GX**. Check the **system** shown in the right-hand panel.
   You can change it without changing the player.
2. To wait until your first game, click **Set up Genesis Plus GX on first Play**.
   This selects the player just for this system. No file is installed yet.
   Otherwise, choose **Install local build** or **Import local core…**.
   **Show build details** identifies the exact file that RetroVault accepts.
3. If already installed, click **Use Managed Libretro**. If switching from
   another direct core, the button names the new core. Select a second system
   separately if you want to change its player too.
4. In **Game Library**, select a game and press **Play**. Use a Genesis
   `.md`, `.gen`, `.smd` or Genesis-headered `.bin` cartridge with Genesis
   Plus GX. Use `.sms` for Master System. The same files can be inside `.7z`.
   Mega Drive is another name for Genesis. A Sega CD game needs a different player.
5. If you have RetroArch installed, find the active core and system in **Core Manager** and click
   **Use RetroArch**. For SNES the button can show **Use Snes9x standalone**
   instead, depending on your saved choice. The change takes effect on the
   next launch. Your installed cores, saves and other systems stay in place.

| What you see | What it tells you |
| --- | --- |
| Systems listed for this core | Broad compatibility from the catalog. A listed system might still need RetroArch. |
| Direct play in RetroVault | The systems and specific game types supported by this build in the regular application. |
| Local build available | A candidate file is on this computer. RetroVault checks its size and fingerprint before installing. |
| Download on first Play | Play fetches the missing core, checks it, then opens your game. Use the **Managed downloads** filter to find these cores. |
| Installed | The local build was checked. The current player line tells you whether it is selected. |
| Play tested | A real test game ran through the Library. Look for separate results for in-game saves and save states. Other games can have different requirements. |

### First Play

**Check again**, browsing and searching use local information only. Choose your
game and edition, then press **Play**. An installed core launches normally.
If there is no RetroArch Library route for the system, Play can offer a tested
Managed Libretro player. The dialog names the system before saving your choice.
Cancelling keeps your previous player. If the selected player needs a core,
pressing **Play** starts setup without a second confirmation.

| Available source | What happens |
| --- | --- |
| Prepared local copy | RetroVault checks and installs it without a download. |
| Verified download | RetroVault fetches just the recommended core for your selected player and game. Games, firmware and artwork are never part of this download. |
| **Choose the verified core** | Select a local file if this computer has no approved copy or download source. |
| **Cancel** | Stops setup and launch. You can decide next time. |

The installed copy stays in your own data folder across restarts. For example,
after downloading Genesis Plus GX for Genesis, you can choose it for Master
System too. Both systems can use the same file offline. Each system keeps its
own player choice and saves. If you remove the core, Play sets it up
again. An unreadable, changed or conflicting file stops setup so you can
inspect it. A failed launch never switches players.

The system list includes reference entries. A system with no matching core is
marked as such. **RetroArch downloads** lists available Linux candidates.
**Manual in RetroArch** means you can use **Show downloaded cores** and
RetroArch’s **Load Core**. It does not promise a RetroVault Library launch.

### Where the files come from

* **Managed Libretro** checks an exact build for each tested game format.
  The app checks its prepared copy under
  `$XDG_CACHE_HOME/retrovault-core-builds/<sha256>/<filename>` before starting
  a network transfer. Verified installations live in
  `$XDG_DATA_HOME/retrovault/libretro/cores`. If neither copy exists, Play can
  use a [private source on this computer](managed_core_source.md) or an HTTPS
  server you chose. You can also import an exact file. RetroVault checks the
  file size and fingerprint before it lets a game use any of these copies.
  There is no public server configured for these custom builds.
* **RetroArch** keeps using your chosen folder first. For missing cores, the
  Linux x86-64 client can request the exact filename and signature from
  [Libretro’s build server](https://buildbot.libretro.com/nightly/linux/x86_64/latest/).
  Verification uses OpenSSL and the pinned [public key](https://github.com/libretro/RetroArch/blob/a40a687bc55499350f06a20e74924d8336d085dd/core_signing_keys.h)
  with the [Libretro signature format](https://github.com/libretro/RetroArch/blob/a40a687bc55499350f06a20e74924d8336d085dd/tools/core_sign.py).
  A missing signature, redirect, damaged archive or changed binary stops
  installation. Files are kept in `$XDG_DATA_HOME/retrovault/retroarch-cores`.
  The application never writes into your RetroArch folder or uses a nightly
  download as a substitute for a tested Managed build.

The normal Linux defaults are `~/.cache` and `~/.local/share`. The catalog
ships without emulator binaries. Core availability can change on the server.

In **Core Manager**, open **Show build details → Managed core server…** to
change the source. On a paired computer, **My private source on this computer**
is the initial choice unless you previously saved a preference. **Another
HTTPS server** accepts an address without a password. **Local files only**
turns downloads off for Managed cores. On an unpaired computer, leave the
address blank for the same local-only behavior. Changing the source never
starts a download or changes your installed games, cores or player choices.

See the [verified systems and limits](../qualification/d1/core-expansion/README.md)
for tested combinations. A system can have several tested players. To resume an
existing save, choose the same core, game and edition you used to create it.

## Start RetroVault

Use your regular graphical login, with the systemd user manager, cgroup v2,
Bubblewrap, user namespaces and Python 3.14 available. The application requires
the project environment with PyQt6, Qt Multimedia and PyYAML. From a configured
checkout, run `.venv/bin/python -B app.py` as your own user.

### Optional separate Desktop Trial

For a separate, versioned launcher with its own console choices, run these
commands from the repository root. Regular RetroVault can run independently.

```bash
.venv/bin/python -I -B scripts/install_desktop_trial.py install --python "$PWD/.venv/bin/python"
.venv/bin/python -I -B scripts/install_desktop_trial.py verify
```

The installer creates a versioned copy under `$XDG_DATA_HOME/retrovault/desktop-trial`,
an application menu entry and `~/.local/bin/retrovault-trial`. Keep the selected
Python environment in place. The launcher checks the application inventory and
interpreter before startup. Installation does not download or bundle cores or games.

## Import a local core

Run the status command to see the required filenames, SHA-256 hashes and installed
state. For each console you want to try, replace the example path with the actual
path to its approved local build. Skip imports for cores already installed.

```bash
.venv/bin/python -I -B scripts/desktop_trial.py status
.venv/bin/python -I -B scripts/desktop_trial.py import-core nes /path/to/fceumm_libretro.so
.venv/bin/python -I -B scripts/desktop_trial.py import-core snes /path/to/snes9x_libretro.so
.venv/bin/python -I -B scripts/desktop_trial.py status
```

Both launchers use the [pinned build catalog](../services/libretro_runtime/desktop_catalog.json).
The importer checks the binary's size and digest and refuses to overwrite an existing
core. No download starts on app launch, availability checks or selection.
Play starts the required core download automatically. You can cancel while it transfers.

## Choosing a console

For the regular application, use [Core Manager](#core-manager) to install a
build or choose between cores. The **Managed Libretro** section of Settings
also lets you enable or disable systems. The instructions below illustrate
the original NES and SNES choices.

1. Start **RetroVault**. Use the window titled **RetroVault · Desktop Trial**
   only if you want to change the trial's separate preferences.
2. Open **Settings → Managed Libretro** and click **Check availability**.
   If a console shows **Unavailable**, check the status and local core import above.
3. Check **NES · FCEUmm**, **SNES · Snes9x**, or both. Click **Save Managed Libretro
   Selection**. The next launch uses the selected backend.
4. Choose a game in **Library** or **Playlists** and select **Launch with Managed
   Libretro**. You can open a cartridge directly or choose a version inside a
   local `.7z` archive. If prompted, use **Recommended** or select the version
   you played previously. Each archived version has its own saves. To resume
   a save from a loose file, open that original file.
5. To switch back, uncheck the console and save. SNES uses your saved SNES backend,
   which can be RetroArch or standalone Snes9x. The change applies to the next launch.
   If direct play is unavailable, the app reports the error and keeps your selection.
   You can still uncheck the console.

Supported cartridges are `.nes`, `.unf` and `.unif` for NES and `.sfc` and
`.smc` for SNES, up to 16 MiB each. The Linux archive reader uses
`/usr/lib/7zip/7z` and `/usr/bin/prlimit` inside Bubblewrap. It reads the
selected cartridge into memory and verifies it again at launch. Archives must
be at most 128 MiB and the selected cartridge must be unencrypted.

The trial starts with no direct consoles selected. It saves just this selection in
`$XDG_CONFIG_HOME/retrovault/desktop-trial-consoles.json`. The ordinary launcher
uses its own selection in `runtime.json`. Other settings and the Library are shared.
The default XDG configuration and data directories are `~/.config` and
`~/.local/share`.

## Playing

Open **Media → Bezels** for a system, or **Game info → Full screen and
bezels…** for one game file. **Start in full screen** saves that preference
immediately. **Preview full screen** shows a sample without launching a core.
Choose **Use this frame** separately to save the artwork. See the
[display guide](gui.md#full-screen-play-and-bezels) for supported overlays and reset options.

The player follows the desktop's default audio output. If a Bluetooth speaker
disconnects and no usable output remains, the game continues silently. Input,
save states and normal cartridge saves still work. The player checks once a
second for a compatible 48 kHz stereo PCM16 output. Reconnect your speaker
and select it in the desktop sound settings if needed. Audio resumes at the
current game position. You can also start a game without speakers.

Keep the game window focused for input. Switching focus releases keys.

| Action | Key |
| --- | --- |
| Move | Arrow keys |
| Start and Select | Enter and Shift |
| NES and SNES B and A | Z and X |
| Sega Genesis A, B and C | A, Z and X |
| Master System 1, 2 and Pause | Z, X and Enter |
| SNES Y and X | A and S |
| SNES L and R | Q and W |
| Show or hide controls | F1 |
| Connect or disconnect the first supported SDL2 gamepad | F2 |
| Save state in the selected slot | F5 |
| Select the previous slot | F6 |
| Select the next slot | F7 |
| Load the selected state | F8 |
| Hide or show the selected bezel for this session | F10 |
| Toggle full screen | F11 |
| Show exit choices | Escape or close the game window |

**Keep playing** is selected by default. Escape dismisses the controls or an
open exit dialog. The game continues while you choose. **Exit game** ends
the session and returns to the Library. Closing the Library or requesting
application quit requires **Exit game and quit** during play. The Library's
**Stop Game** button also asks you to confirm.

Local play supports one player and one game at a time. SDL2 is optional for
gamepads. Managed desktop play has no elapsed-time limit. Use **Exit game**
to finish and save cartridge progress. Save regularly in case of interruption.
Startup, frame, communication, save and shutdown deadlines still apply.
RetroArch shaders, overlay controls and controller profiles stay in RetroArch.
The managed player can display a verified still picture around the game.

## Saves

Check the save results for your system and core first. Some games have no
battery save and some direct players were verified only with save states.
For games with persistent saves, use the game's save feature and **Stop Game**. Wait for
the session to finish. Reopen the same edition to check progress before loading
a state.

Each managed session starts on slot **0**. Press **F6** or **F7** to
cycle through slots 0–99. From 0, press F6 once for 99 or twice for 98.
Selection alone leaves the game and saves unchanged. **F5 replaces the state
in the selected slot**. Choose an unused slot to keep an earlier state.
**F8** returns to the point you saved. If no state is available, play continues.

The game briefly shows the slot and result, including in full screen.
Press **F1** to check the current slot. The Library's **Save and load states…**
dialog shares that selection. Hold no modifier keys when using these shortcuts.

Managed saves are separate from RetroArch saves. Both launchers share imported cores,
saves, ownership records and session evidence in `cores`, `saves`, `leases` and
`sessions` under `$XDG_DATA_HOME/retrovault/libretro`.
The edition, cartridge, core build and runtime settings identify compatible saves.
Changing any of those can select a different save set.
This playtime update can read the preceding desktop build's saves for the
same edition, cartridge, core and options. It stores new progress separately.
Rolling back to the older build shows its original progress.

## Recovery

After an interruption, retain all four directories. On the next explicit launch
of the same edition, the local runtime checks the earlier ticket, ownership records and
worker inactivity. A live owner, conflicting records or uncertain cleanup block
recovery. Leave the records in place for diagnosis. An interrupted session stays
incomplete and progress since the last successful save may be lost.

The desktop manager checks the version of cartridge progress opened for the
session and the selected slot observed before saving. A change to that file,
the earlier compatible record or the containing folder can block publication.
If a save conflicts, leave the files in place. Keep the game open where possible
and use an unused slot for a separate state. Never replace a lease or delete
session records to bypass recovery.

### Regular RetroVault

If you launch from the project checkout, keep using that shortcut. The
versioned installer has its own directory and never replaces the shortcut.
The trial's rollback command only changes the trial.

For a [versioned Ubuntu installation](usqe_milestone12_linux_distribution.md),
close the game and RetroVault first. From a trusted copy of the project, use
the installation directory you originally selected. The following command
checks the active version without running it.

```bash
root="$HOME/.local/opt/retrovault"
python3.14 -IB scripts/linux_release.py verify --root "$root"
```

To undo an upgrade, use the following commands. Rollback checks the previous
version before selecting it. It leaves your imported cores, console choices
and saves in place. It cannot recover game progress that was never saved.

```bash
python3.14 -IB scripts/linux_release.py rollback --root "$root"
python3.14 -IB scripts/linux_release.py verify --root "$root"
```

If the launcher, installation record or previous version fails verification,
keep the directory and error message. Avoid deleting files or editing the
record to make the check pass. For an older installation without an environment
record, follow the [preservation procedure](legacy_compatibility_qualification_2026_11_02.md).

### Desktop Trial

To revert a trial update, close the trial first. From the repository root, use
the following commands if a previous installed version exists.

```bash
.venv/bin/python -I -B scripts/install_desktop_trial.py rollback
.venv/bin/python -I -B scripts/install_desktop_trial.py verify
```

Rollback selects the previous application version. It leaves core imports,
saves, session evidence and console preferences in place.

## Desktop service boundary

The [shared desktop runtime](../services/emulators/trial_runtime.py) uses a one-use
[sandboxed user service](../services/libretro_runtime/desktop_sandbox.py).
Qt handles the screen, sound and input in the desktop process. The worker
receives a read-only core and cartridge and exchanges media, controls and save
data through private pipes. Neither launcher needs a system-wide socket.

An embedding can still pass a separate manager explicitly to
`app.main(managed_libretro=...)`. The [system client](../services/emulators/managed_desktop.py)
requires a trusted, system-owned socket at `/run/retrovault/library.sock`.
If that manager offers **Download**, only clicking the button requests that build.
There is no automatic switch to another manager after a failure.
Only the manager can approve a build, admit a cartridge and supervise the worker.
The client sends the selected cartridge bytes and digests. Host file paths stay local.
An admission ticket binds the approved build, cartridge and runtime to a single session.
The manager must release any held installation on a pre-reservation disconnect and
reconcile uncertain reservations after dispatch.

The [desktop protocol](../services/libretro_runtime/desktop_link.py) handles an accepted
connection. The installed manager must supply peer authorization, a verified core
catalog, explicit download handling and an isolated worker with desktop video, audio,
input and owned shutdown. The VM diagnostic scripts use a scripted workload and
fixed test data. They cannot serve as a desktop manager.

The [regular launcher checks](../tests/test_regular_managed_app.py) cover the local
runtime, opt-in preferences and explicit manager selection. The
[socket tests](../tests/test_desktop_libretro.py) use the normal window,
two local socket endpoints, a simulated manager and disposable saves. Live gameplay,
physical audio and controller operation need separate observation.
