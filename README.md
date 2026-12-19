# RetroVault

**Application status · 19 December 2026.** [Managed Libretro](docs/managed_libretro.md)
is available for NES and SNES in regular RetroVault. Existing console preferences
are retained. New profiles default to RetroArch. Core acquisition requires an
explicit user action. See [application safeguards and verification](docs/project_audit_2026_11_02.md#concurrent-changes)
for the current audit, including the remaining distribution decisions.

In **Game Library**, switch between Games, Systems and Playlists. When a game
has several versions, **Play** lets you choose the file from one card.
Open **Media** for packs, artwork, themes, bezels, overlays, filters,
videos, sounds and creators. Open **Settings**
for configuration and the RetroArch core guide. Use the centered **How do I…?**
button or the [RetroVault desktop guide](docs/gui.md) for help.

Current roadmap: **USQE — Usability, Scale and Qualified Expansion**.
**Milestones #1–#9 complete; #10 complete; #11 complete; #12 complete.** See [USQE roadmap](docs/usability_scale_qualified_expansion_roadmap.md) and [decision baseline](docs/usqe_milestone1_decisions.md).
See the [Milestone #10 qualification record](docs/usqe_milestone10_sustained_sessions.md): five ten-minute sessions and fresh recovery checks accepted; **2,489 RetroVault / 407 RVDB tests passed**.
All twelve USQE milestones are complete within their approved scopes. See the [final audit and explicit deferrals](docs/usqe_final_roadmap_audit.md).
See the [Milestone #12 Linux distribution record](docs/usqe_milestone12_linux_distribution.md): **2,516 RetroVault / 407 RVDB tests passed**; bounded Ubuntu user-local installation accepted.
See the [Milestone #11 delivery report](docs/usqe_milestone11_delivery.md): **2,509 RetroVault / 407 RVDB tests passed**; closure approved.
See the [Milestone #9 expansion record](docs/usqe_milestone9_platform_expansion.md): Master System qualified within its recorded scope; **2,473 RetroVault / 407 RVDB tests passed**.
See the [Milestone #2 implementation record](docs/usqe_milestone2_customization.md) for reversible Library browsing preferences and verification.
See the [Milestone #8 presentation-family record](docs/usqe_milestone8_presentation_families.md). The bounded NES/SNES/Genesis live batch is accepted; final suite: **2,448 passed**.
See the [Milestone #7 save/recovery closure record](docs/usqe_milestone7_saves.md). The user authorized publication with the tested Milestone #6–#8 checkpoint.
See the [Milestone #6 controller record](docs/usqe_milestone6_controllers.md).
See the [Milestone #5 implementation record](docs/usqe_milestone5_compatibility.md).
See the [Milestone #4 implementation report](docs/usqe_milestone4_library_scale.md) for rendering measurements and review status.
See the [Milestone #3 review record](docs/usqe_milestone3_responsive_discovery.md) for background Library discovery, cancellation and verification.
The original roadmap stays closed and protected; this is not Milestone #15.

Original roadmap status: **Milestone #14 and the approved 14-milestone roadmap COMPLETE**.
See [current milestone](docs/current_milestone.md), the [M14 integration record](docs/milestone14_final_integration.md)
and [setup instructions](docs/configuration_startup.md) for verified support and limits.
The overview below includes project direction; it is not a claim that every future feature
or external integration is currently qualified. No new roadmap is started by M14.

## The Ultimate Retro Gaming Management Ecosystem

RetroVault is a Linux-first desktop application designed to manage, organize, customize, and enhance retro gaming collections.

Built around RetroArch, ES-DE, and the Linux gaming ecosystem, RetroVault provides a unified interface for:

- ROM library management
- RetroArch core detection
- Game metadata
- Artwork management
- Overlays and bezels
- Shader management
- Theme customization
- Launch profiles
- Collection organization

---

# Features

## Library Management

- Automatic ROM scanning
- Platform detection
- Core association
- Game filtering
- Favorites
- Artwork support
- [Save backups and recovery](docs/configuration_startup.md#saves-and-recovery) for individual cartridge editions

## RetroArch Integration

- Core management
- Launch configuration
- System profiles
- Shader support
- Overlay support

For direct NES and SNES play, open [Settings → Managed Libretro](docs/managed_libretro.md)
in RetroVault. RetroArch remains the default. The optional backend uses a
separate worker per game and shares compatible cores and saves with the Desktop Trial.

## Customization

Select a game and choose **Media…** to open [Media Studio](docs/gui.md#media-studio).
Choose pictures, clips, bezels, overlays and filters for your games and systems.
Menu themes and sounds apply across RetroVault. **Show before play** is optional.
Press **F1** in the main window for step-by-step help.

Open **Game Library → Artwork…** to [find missing images, turn a 3D box
or refresh one game](docs/gui.md#library-artwork). Local pictures work
offline. Automatic downloads and update checks start off.

Use **Media → Media Packs** for [optional themes, game and system
bezels, overlays, 3D box sets, video previews and menu sounds](docs/gui.md#get-media).
With [EmuMovies](docs/gui.md#choose-files-from-emumovies), review a collection
and select the pictures or videos to keep. You can also use local files.
Managed NES and SNES games can start full screen or in a window. Set a console
default or give a single game its own look. Try the full-screen preview before
saving. [Choose a frame](docs/gui.md#full-screen-play-and-bezels).

RetroArch keeps its own overlays, CRT shaders and controller profiles.
The [Managed Libretro controls](docs/managed_libretro.md#playing) apply during direct play.

---

# Project Status

RetroVault is currently under active development.

Historical original-roadmap checkpoint (superseded by the USQE status above):

**Milestone #13 — Standalone emulators — COMPLETE AND CLOSED.**

See [standalone emulator contracts](docs/milestone13_standalone_emulators.md) for the opt-in native Linux Snes9x backend, settings and qualification.
Milestone #12 remains closed; see [advanced visual contracts](docs/milestone12_advanced_visuals.md) for existing RetroArch CRT controls.
See [configuration and startup](docs/configuration_startup.md) for reproducible setup,
explicit RVDB bundle installation, first-run behavior, configuration precedence and
setting activation. [Current milestone](docs/current_milestone.md) records acceptance
and [architecture contracts](docs/architecture_contracts.md) preserves ownership.

The RVDB consumer bundle remains Git-ignored runtime data installed explicitly from
a validated producer artifact. Application startup does not download, rebuild or
silently locate a sibling RVDB checkout.

---

# Technology

Built with:

- Python
- PyQt6
- RetroArch
- Linux

---

# Development

Clone:

```bash
git clone git@github.com:Retrovault-Ecosystem/Retrovault.git

```

## Architecture contracts

The current ownership, identity, persistence, presentation, and execution contracts
are documented in [Architecture contracts](docs/architecture_contracts.md).
Historical milestone records remain available in `docs/current_milestone.md`.


## Run from a checkout

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m scripts.install_rvdb_bundle /absolute/path/to/rvdb.bundle.json \
  --expected-sha256 APPROVED_SHA256 --producer-commit APPROVED_FULL_COMMIT
.venv/bin/python -B -m scripts.check_startup
.venv/bin/python app.py
```

Install `requirements-dev.txt` for tests and artwork tooling. Fresh defaults do not
scan personal ROM directories. Configure sources, cores and RetroArch in Settings.
An absolute path to `app.py` can be launched from another working directory.

For an offline application regression run using the existing development environment
and the approved RVDB bundle:

```sh
python3 -B scripts/audit_regression.py /absolute/path/to/retrovault --suite application
```

The runner retains a receipt, test results, logs and disposable profiles. It uses
Qt offscreen and an environment allowlist. Review the tests before running them.
The [manual regression workflow](.github/workflows/regression.yml) also checks
the pinned RVDB producer. [Scope and limits](docs/project_audit_2026_11_02.md#regression-enforcement)
include the separately qualified Linux and VM fixtures.
