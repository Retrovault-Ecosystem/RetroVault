# USQE Milestone #12 — Reproducible Linux distribution and acceptance

**Historical milestone complete within the approved Ubuntu user-local distribution scope.**
The [version 2 release candidate](linux_release_provenance.md) adds publisher
verification. Production signing, deployment and release remain on hold.
Approved target: **Ubuntu 26.04 x86-64, Python 3.14**, versioned user-local release.
This qualifies an isolated fresh application installation on the current host;
it is not evidence from a separately provisioned OS image or another distribution.
RetroArch, cores, ROMs and optional native Snes9x remain external prerequisites.

## Release contract

`scripts/linux_release.py` provides explicit build, signature verification,
install/upgrade, verify, rollback and remove commands. A deterministic archive
carries application sources and resources, locked offline wheels, a portable
copy of the pinned RVDB bundle, payload hashes and source provenance. The
builder records the Git commit and working tree status. A dirty candidate is
ineligible for signed installation. No ROMs, personal configuration, saves, development
virtual environment or build-cache files are packaged. Python itself and system
GUI libraries are host prerequisites, not bundled wheels.

Installation verifies the independently approved archive SHA-256 and detached
signature before parsing a version 2 archive. It checks the inventory, rejects
traversal and links, creates a version-specific environment from offline
wheels, compares installed dependencies to their original wheel records, and
performs isolated startup and offscreen window checks before changing
one atomic state file. Upgrade uses the same command with a new release ID. Previous
versions are retained. A small root launcher resolves the current version. Existing
XDG configuration/data paths retain their established application meaning.

Rollback verifies the prior version before selecting it. It clears the previous
pointer, rather than automatically toggling forward again. Removal verifies managed
release payloads, deletes managed versions/launcher/state, and retains the ownership
marker and lock for safe retry. It never visits user XDG roots, ROM folders or external
emulator installations. Unknown or modified payloads block removal rather than
being silently deleted. Do not store personal files inside the dedicated release root.
Close RetroVault and its emulator before upgrade, rollback or removal; these commands
do not claim detection/control of independently started application processes.

New installations hold shared locks while the application runs. The installer
requires exclusive access for changes. Existing shortcuts and older launchers
stay in place. A busy installer, changed inventory, unsupported filesystem or
uncertain cleanup stops the operation. Keep the indicated files and use
`verify` before any further changes. See the [concurrent change checks](project_audit_2026_11_02.md#concurrent-changes).

## Build and use

Use the [version 2 build and verification procedure](linux_release_provenance.md#build-and-review).
It separates wheel acquisition, offline reconstruction from the two approved
commits, external signing and installation. Keep the original archive, approved
digest, trusted public key and detached signature for later comparisons.

Close the application first. Choose only the operation you need.

| Operation | Command from the trusted project checkout |
| --- | --- |
| Check local integrity without launching | `python3.14 -IB scripts/linux_release.py verify --root "$HOME/.local/opt/retrovault"` |
| Undo the latest upgrade | `python3.14 -IB scripts/linux_release.py rollback --root "$HOME/.local/opt/retrovault"` |
| Remove verified versions from this installation | `python3.14 -IB scripts/linux_release.py remove --root "$HOME/.local/opt/retrovault"` |

Python's venv support is required. Version 2 archive authentication also uses
the host's `/usr/bin/ssh-keygen`. Local verification, rollback and removal use
Python's standard library. The installer does not use sudo, install OS packages,
download emulators or modify desktop menus. For an upgrade, install a signed
archive with a new release ID into the same root.

Use the existing Settings to configure emulator/core/source locations. Bundled
presentation assets remain available to existing deployment services; no production
asset deployment or geometry calibration is performed by installation. A clean
Library is expected until sources are configured. No personal paths are defaults.

## Evidence and limitations

Regression-first archive tests initially failed because the manager did not exist.
Focused tests cover deterministic bytes, checksum rejection, unsafe archive paths,
failed preparation preserving the prior state, rollback/removal with user data
preserved, and rejection of nonempty unowned installation roots.

Fresh offline installation `usqe12-a` and upgrade `usqe12-b` succeeded in
`build/usqe12/installed`, each using newly created virtual environments and isolated
startup profiles. Identical-input archive rebuilds were byte-identical. These are
candidate artifacts with honest dirty-tree provenance. Final source publication and
an artifact rebuilt from the published checkpoint are separate steps.

The first visible-acceptance wrapper incorrectly passed an argument to Qt's static
exec method. It failed in test orchestration, not application initialization; the
corrected wrapper's result is recorded separately. No production code was altered.

No claim of byte-identical generated virtual environments, universal host support,
OS-image reproducibility, power-loss durability, signing, automatic updates or
system package-manager integration is made. A killed installer may leave an inactive
version directory; it does not select it. A duplicate release ID is refused rather
than overwritten. Modified bundle files from later explicit RVDB updates cause
release verification to refuse rollback/removal until reviewed; no automatic repair
or destructive overwrite is provided. Existing app persistence formats are unchanged;
future incompatible versions would need their own migration/rollback qualification.


## Final qualification and closure

The user accepted the visible packaged application: “Yes, the packaged application
looks and works correctly”. Corrected desktop acceptance exited 0. Actual isolated
installation, offline upgrade, verified rollback and removal passed; all seven
files in the isolated acceptance user profile were preserved. Real user data was
not modified. Logs and checksums remain under `build/usqe12/`.

Full RetroVault suite: **2,516 passed**; full RVDB suite: **407 passed**. Focused
release checks: **7 passed**. Source validation: **59 valid entities**, zero schema
and relationship errors. Canonical/installed RVDB parity and all 39 protected
asset/core/bundle checksums are unchanged. Compilation and whitespace checks pass.
Bundle SHA-256: `4d99f2b1bff694f26ca1b1ff68b7d4d1816236abb1e64d10a62e14bf20e3eb43`.

The user authorized committing/pushing Milestone #12, followed by an audit of all
12 milestones. The closure commit contains the manager, tests and instructions;
archive payloads and downloaded wheels are local build artifacts, not Git source.
The final archive is to be rebuilt from the clean published source checkpoint and
its exact SHA-256 retained in the local release receipt. No hosted binary-release
upload or claim of new platform/controller qualification is implied.

## Subsequent project-audit hardening (not a renewed live release qualification)

The release manager now records generated virtual-environment file hashes, modes,
directories and stored symlink text after startup checks. Verification rejects
unlisted entries and environment changes; rollback also requires an environment
receipt and an available executable interpreter. The generated launcher uses `-B`
to avoid creating new application bytecode during ordinary launches.

Older installed releases without an environment receipt are not silently adopted
or migrated: rollback is refused, and unrecorded environment contents can block
removal. A separately tested, reversible preservation/recovery candidate is
documented in [the legacy qualification report](legacy_compatibility_qualification_2026_11_02.md).
It retains the entire installation and does not qualify destructive removal or
legacy environment execution. Release remains on hold pending review. No existing
installation was changed by this audit.

These checks detect differences against a local receipt; they do not authenticate
the receipt, hash external interpreter targets, prove runtime library selection,
or guarantee behavior against concurrent filesystem modification. At the time of
that audit, installer subprocess deadlines, descendant cleanup and new environment
receipt and launcher checks on a real installation were still outstanding.

## Managed Libretro installer check, 16 December 2026

The builder checks the original RVDB input digest before removing machine-local
`metadata.rom_path` fields in the packaged copy. The manifest records both
digests and the number of omissions. The tested copy matched the portable
Desktop Trial graph. The source bundle remained unchanged.

The installer uses a fresh private home, temporary files and XDG directories
for each candidate. It gives environment creation 90 seconds, offline wheel
installation 180 seconds, startup checks 30 seconds and the Qt window and
worker checks 45 seconds. It polls a monotonic clock and gives the step's
process group two seconds to terminate, then three seconds after a forced stop.
An unconfirmed cleanup leaves the inactive candidate on disk for inspection.
Keep the original error and all cleanup notes. A child leaving the original
process group and a blocked filesystem operation are outside these time limits.

Upgrades require a verified active version and a recognized launcher. If an
upgrade fails, run `verify` to identify the selected version. Keep an unrecognized
installation intact and use a different empty directory for a new installation.
The [legacy procedure](legacy_compatibility_qualification_2026_11_02.md)
covers reversible preservation. Do not run a legacy environment to inspect it.

Two local candidate IDs with the same application payload exercised a clean
install, failed upgrade, successful upgrade, rollback and removal in a disposable
Ubuntu environment with no external network. The regular launcher opened and
closed on a private virtual display after install, upgrade and rollback, and
with the RetroArch executable masked. A changed previous worker blocked
rollback. An unlisted file blocked removal. The seven profile fixtures and
all 39 profile files present immediately before removal survived it unchanged.

The installer and recovery suite passed 83 checks. With the checkout and
RetroArch unavailable, the archive passed 293 application and SDK tests
plus 38 subtests. All 207 loaded application modules matched the archive.
The synthetic worker fixture was supplied separately for tests. No game or
core ran in these checks.

These checks cover the user-local installer on the tested host. They do not
authorize deployment or qualify a published build, older unrecorded installations,
or compatibility between different core builds. The ordinary development
shortcut and the separate Desktop Trial installation remain independent.
