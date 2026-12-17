# Project audit — 2026-11-02

## Disposition

**Automated regression and static checks pass within the recorded scope. Overall
product certification is incomplete.** This is an engineering audit, not third-party
certification, proof of exhaustive correctness, or renewed gameplay acceptance.
The SDK provenance inquiry and independence trial remain separate, blocked gates.

Baseline revisions: RetroVault `6439f7a753d456302d0776a0345ac6976c898865`;
RVDB `8b071679440bfd34c2e4fda0078643e10cbb1472`.
Changes are local, uncommitted review candidates; no publication was performed.

## Scope and evidence

Reviewed project instructions/status, release installation/removal/rollback,
RVDB bundle delivery/publication, save recovery, startup, discovery, process cleanup,
and relevant tests. Parsed all tracked/new Python files and checked local Markdown
file targets. Ran both complete `tests/` suites under disposable profiles, using
existing development environments. Reviewed test execution paths before running:
Qt offscreen libraries, host Python and synthetic subprocess/archive fixtures execute;
this is not a no-native-code or sandbox-isolation qualification.

Persistent evidence directory:

`$LOCAL_EVIDENCE/project-audit-20261102`

| Check | Evidence | Result |
| --- | --- | --- |
| RetroVault regression | `retrovault-regression-g2qwowmx/suite.log`, `receipt.json` | 2,529 passed; exit 0 |
| RVDB regression | `rvdb-regression-n1fly4aw/suite.log`, `receipt.json` | 407 passed; exit 0 |
| Python syntax | `static-checks.json` | 374 RetroVault + 84 RVDB files parsed; no errors |
| Local Markdown links | `static-checks.json` | No missing local file targets; anchors/external URLs not checked |
| Installed development dependencies | `static-checks.json` | Both `pip check` runs exit 0; not a vulnerability/provenance audit |
| RVDB source validation | `static-checks.json` | 59 valid entities; zero schema/relationship errors |
| Producer/consumer bundle parity | `static-checks.json` | Both SHA-256 `4d99f2b1bff694f26ca1b1ff68b7d4d1816236abb1e64d10a62e14bf20e3eb43` |
| Release defects before repair | `baseline-reproductions.json` | Both reproduced against baseline source with disposable fixtures |
| Whitespace | `git diff --check` in both repositories | Passed |

The suite exercises library identity/discovery, configuration, UI contracts,
presentation policy, controller mappings, saves/recovery, runtime abstractions,
archive handling, RVDB integration, and release tooling. Passing these tests is
evidence only for their assertions. No line/branch coverage metric or independent
mutation analysis was collected. Not every source file received manual semantic review.

## Findings and corrections

| ID | Finding | Correction / evidence | Disposition |
| --- | --- | --- | --- |
| A01 | Removal verified listed hashes then deleted unknown release content | Compare installed inventory, reject unexpected files/directories and incomplete enumeration; regression cases preserve unknown data | Fixed within synthetic tests |
| A02 | Rollback could select a release with no interpreter/environment | Record generated environment hashes, file modes, directory entries and stored link text; compare before rollback and require executable interpreter | Fixed within synthetic tests; real-install requalification pending |
| A03 | Tests depended on personal deployed assets and incidental primary configuration | Explicit checkout/synthetic assets and primary-config test doubles for composition-only tests; readiness-specific validators retain separate tests | Corrected; full suite passes |
| A04 | Settings width test assumed restored path shorter than fixed text and below UI width cap | Fixture scales relative to its actual temporary path and raises only its instance cap for the shrink test; existing production-cap test retained | Corrected |
| A05 | Current README sections contained stale milestone claims | Mark RetroVault original milestone and RVDB 57-entity/#3-unstarted statements as historical | Corrected |
| A06 | Audit logs under temporary storage disappeared across sessions | Persistent evidence-root option with unique run directories; success/failure/timeout runner tests | Corrected within tested scenarios |

Release environment receipts are local integrity baselines, **not signatures**.
Stored symlink text is recorded without hashing external target bytes. Host Python,
dynamic libraries, concurrent mutation and publisher authenticity remain outside
that guarantee. The launcher uses `-B` to avoid newly generated application bytecode.
Future legitimate environment changes will cause verification to fail closed.

**Compatibility change:** legacy installations without environment receipts are
not silently adopted. Rollback is refused; removal of unrecorded environment content
can also be refused. Existing installations were not migrated or modified. Review
legacy lifecycle handling before using the revised manager against real installations.

## Failure history and evidence loss

An initial runner setup failed before testing because it constructed the wrong XDG
runtime variable; the subsequent setup used an explicit disposable `XDG_RUNTIME_DIR`.
The first full run reported 2,486 passed / 30 failed, with inherited Wayland state and
personal-asset dependencies contributing to failures. Later temporary runs reported
2,518 passed / 7 failed while fixtures were being repaired. Their raw temporary logs
were lost across the session boundary; counts survive only in conversation outputs.
An additional temporary run's final result was never recovered and remains incomplete.

Retained persistent run `retrovault-regression-0pspobb9` recorded 2,527 passed / 1 failed:
long evidence paths saturated the width test. It remains preserved alongside the
final passing run. No failed result was rewritten into a pass.

## Remaining qualification register

**16 December follow-up for Q01 and Q03.** The [managed installer check](usqe_milestone12_linux_distribution.md#managed-libretro-installer-check-16-december-2026)
covers deadlines and cleanup within each installer's process group, plus a
disposable offline install, upgrade, launcher, rollback and removal. The table
below records the original November findings. The follow-up retains the
existing [legacy preservation procedure](legacy_compatibility_qualification_2026_11_02.md)
and leaves deployment and release separate.

**16 December 2026 follow-up for Q02 — passed in the regular application.**
The original November table is preserved below. [Saves and recovery](configuration_startup.md#saves-and-recovery)
now checks 8 MiB in-game saves and 32 MiB states before reading or replacing
them. The largest retained local qualification examples were 65,536 and
134,323 bytes respectively. These are per-file recovery limits, independent
of Managed Libretro's save channel.

- Version 1 recovery reads two named ZIP members. The metadata limit is 64 KiB
  for each JSON document and 64 KiB total for ZIP headers. Each packed member
  has at most 64 KiB above its raw budget. Only stored or DEFLATE data with
  matching local headers, lengths, CRC and a matching save digest can proceed.
  The reader checks the edition and runtime before inflating the save.
- All six full-size stored and DEFLATE round trips passed. At either ceiling
  plus one byte, inspection, backup and restore refused without replacing the
  destination. The previous and current readers each restored 18 backups
  written by the other version. Cancellation, changed files, active sessions
  and failed writes have separate regression cases.
- A separate [7z cache check](configuration_startup.md#cached-7z-launches)
  reproduced an incomplete 4-byte cache hit for a 32-byte cartridge. The
  corrected reader recovered all 32 bytes from the archive. Late failure,
  timeout or failed integrity checks preserve the previous cache entry.
- The application regression ran 2,616 tests across 169 modules with the
  checkout read-only and the network isolated. Two previously uncollected
  navigation tests now execute. A generic launch error found on the first
  full run now reports the core settings failure. Two offscreen Library
  windows verified backup, restore and recovery of the intervening save with
  disposable files. No game, external emulator or release was needed.

These checks cover accidental changes during confirmation and publication.
Q05's wider hostile filesystem model and Q06's CI policy remain separate.

**16 December 2026 follow-up for Q04 — controls verified, production trust open.**
The [Linux provenance review](linux_release_provenance.md) covers the four
runtime wheels and the separate installer. The reviewer reconstructs the
archive from two approved commits. The installer checks the detached
signature before unpacking and compares 3,504 installed files with the
original wheel hashes before startup and activation. An explicit legacy
installation cannot upgrade over an active signed version.

- Disposable Git repositories, a temporary Ed25519 key and the real locked
  wheels exercised reconstruction, signature verification, installation and
  comparison to the signed archive. The regular application then opened
  and closed offscreen using that environment. The comparison still passed.
- The 303 Qt and artwork checks, 80 release and installer checks and 42 final
  YAML, startup and lock checks covered 404 distinct passing cases. The last
  group includes 21 overlapping cases after the YAML change. The earlier Qt
  checks used PyYAML 6.0.3. Final setup used 6.0.5 with LibYAML 0.2.6.
- No production key or signed application release was established. The
  current checkout needs 47 managed files outside the committed source.
  Four runtime wheels lack PyPI publisher attestations. The Qt font
  advisory and native patch provenance remain open. The installed
  application, player settings, saves and cores were left in place.

### Concurrent changes

**Q05 · 16 December 2026 · Passed the local Linux checks.** The
[file guard](../services/file_guard.py) walks directories without following
links, holds file descriptors, checks versions and contents and requires
protected [Linux rename operations](https://man7.org/linux/man-pages/man2/rename.2.html).
Create-only publication refuses collisions. Replacing a file keeps the
displaced entry until it has been checked. A conflict can leave a private
entry for manual recovery. Keep the paths named in the error.

| Operation | What a concurrent change must preserve |
| --- | --- |
| Settings, Library identity and migration | Existing keys, later scans, the original migration copy and the mapping from cartridge to save |
| Save and restore | The selected edition, the previous file and a verified safety backup through confirmation and commit |
| Managed desktop | Current and compatible prior saves, active ownership and evidence required to recover an interrupted session |
| RVDB and local core import | The held bytes, the active bundle, the rollback checkpoint and existing core files |
| Ubuntu and trial installation | The inspected release, its launcher, and unrecognized files during activation, rollback, removal or legacy preservation |
| Overlays, shaders and asset moves | The source shown at confirmation, later edits to destinations and interrupted installations |

The [race tests](../tests/test_concurrent_files.py) include file substitution
at publication, a changed parent, two processes, invalid backups, a third
writer and a same-size edit with a restored timestamp. All 12 disposable legacy
scenarios passed. A temporary signed test package held both application locks
during offscreen startup and matched its receipt after exit. A separate
two-filesystem transfer checked six files, a timestamp, a user tag and an
unrelated save.

When a native overlay has unexpected old files, the active package is
replaced and the old directory is kept beside it under a hidden name such as
`.classic.retrovault-preserved-…`. A failed shader rollback can leave a
`.retrovault-shader-backup-…` directory. Cross-volume moves verify the complete
copy before starting source removal. If cleanup fails, inspect both locations.
Keep backups until the installed files and any interrupted moves have been
reconciled.

**Limits.** These checks cover local Linux filesystems that support the required
operations. Locks coordinate participating processes. An exchange can be
briefly visible before a rollback. Linux has no general atomic conditional
unlink by expected inode. Arbitrary same-user interference, changes after
handoff to an external emulator, I/O stalls, power loss and remote filesystems
remain outside this evidence. Close the game and application before maintenance.

### Regression enforcement

**Q06 · 16 December 2026 · Verified locally.** The
[manual workflow](../.github/workflows/regression.yml) selects Ubuntu 26.04
x86-64 and CPython 3.14. It uses read-only repository access, a
[pinned checkout action](https://github.com/actions/checkout/commit/d23441a48e516b6c34aea4fa41551a30e30af803),
[RVDB revision 8b07167](https://github.com/Retrovault-Ecosystem/RVDB/commit/8b071679440bfd34c2e4fda0078643e10cbb1472),
the reviewed bundle digest and [ten hash-locked wheels](../requirements-ci.lock).
Both repositories permit Actions. The job has no push, schedule, deployment
or release trigger. GitHub [requires the workflow on the default branch](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)
for manual dispatch. No hosted execution or branch protection is claimed.

The [runner](../scripts/audit_regression.py) checks a
[minimum module inventory](../scripts/regression-inventory.txt), runs new tests
automatically and checks the exit, JUnit records, subtest count and pytest
summary. Missing, failed and skipped tests block the two audited profiles.
Only the application profile excludes twelve modules that need separate
qualification files or containment facilities. The default profile still
selects the entire checkout. Test profiles receive a private home, XDG and
temporary directories, a minimal environment and Qt offscreen mode.

The disposable local run used the existing host packages and offline wheel
cache. It checked the selected workflow commands, the application inputs and
the pinned producer. An initial architecture test exposed a delivery-layer
import of the raw RVDB consumer. Validation now goes through the service
using the held bytes. The corrected run passed **3,478 application tests,
164 subtests and 407 RVDB tests** across 207 and 43 modules. All 602 staged
source and resource hashes matched afterward. Subsequent asset installation
changes were checked separately. This run does not exercise hosted APT setup.

### Distribution and deferred work

**Q07 · Distribution remains on hold.** Neither project supplied an adopted
project license for this review. The RVDB README explicitly defers its choice.
The exact five Linux wheels declare PyQt6 6.12.1 GPL-3.0-only, PyQt6-Qt6
6.12.1 LGPL v3, PyQt6-sip 13.13.1 BSD-2-Clause, PyYAML 6.0.5 MIT and the
offline installer pip 26.3.1 MIT. These are metadata declarations. They do
not settle rights for the applications, the bundle, native libraries, bundled
dependencies, artwork or shaders. The candidate source selection has four
runtime PNGs, ten CFG files, six presets and two shader sources. No games,
core binaries or personal saves are part of that selection. Before distribution,
the owner must decide licensing and review third-party terms, notices and
source obligations. The [publisher review](linux_release_provenance.md) is
also still open.

**Q08–Q10 · Retained scope.** Reuse the [bounded hardware and sustained-session
evidence](usqe_final_roadmap_audit.md) and the accepted two-console
[Managed Libretro path](managed_libretro.md). The Library proof verified NES
and SNES in-game saves across relaunch before restoring states with RetroArch
unavailable. The separate desktop checks covered user-selected backends,
Bluetooth recovery and keyboard controls. New hardware, other direct cores
and the RetroPie independence trial remain deferred. The prior investigation
of [KDE 528145](https://bugs.kde.org/show_bug.cgi?id=528145) verified the
deployment signature and recorded third-party fingerprint corroboration.
The exact downstream revision, nested inputs, patch order and effective
glibc configuration remain unresolved.

### Original November register

| ID | Area | Required work / acceptance evidence | Status |
| --- | --- | --- | --- |
| Q01 | Installer supervision | Bound venv/pip/startup steps, establish owned descendant cleanup, preserve primary and cleanup failures; test hangs and interruption | OPEN; source currently uses subprocess calls without deadlines |
| Q02 | Save/archive input resources | Define legitimate save limits; bound compressed/uncompressed reads and metadata before allocating; reject oversized fixtures without changing destinations | OPEN; save restore reads ZIP members without explicit size caps |
| Q03 | Release lifecycle after A01/A02 | Controlled install/upgrade/rollback/removal using real offline environment, plus ordinary-launch stability and documented legacy migration/removal route | NOT TESTED in this audit |
| Q04 | Artifact and dependency provenance | Authenticated dependency/release source chain and vulnerability review; current hashes/manual pins are not signatures | NOT ESTABLISHED |
| Q05 | Hostile concurrent filesystem changes | Descriptor-based path/lifetime design and adversarial tests if included in threat model | UNQUALIFIED; pathname checks alone do not eliminate races |
| Q06 | Automated enforcement | Review CI policy/environment and wire the clean-profile runner into an approved workflow; no tracked GitHub workflows found in either repository | PENDING; runner is available locally |
| Q07 | Licensing/distribution policy | Owner decision on licensing and third-party redistribution obligations; no license is invented by this audit | OPEN; RVDB README explicitly defers licensing |
| Q08 | Hardware/live behavior | Physical gamepads, hotplug, multiplayer, display families, sustained gameplay, slow/network storage and actual OS-image install coverage | NOT TESTED; historical bounded evidence remains separate |
| Q09 | SDK provenance | Publisher evidence for exact deployed SDK, downstream revisions, GLibc patches/configuration and authenticated publication linkage | BLOCKED pending evidence; Bug 528145 is user-reported |
| Q10 | SDK wrapper/core/trial | SDK operational checks, loader/symbol/dependency qualification, integrated wrapper/isolation, replacement-core build/fixtures and exact trial configuration | BLOCKED; not exercised here |

RetroPie remains a configured discovery candidate in `services/retroarch/discovery.py`.
That is not itself an application defect or a proof of dependence. Any independence
trial must explicitly select approved components and enforce exclusions; changing
general discovery behavior is not a substitute for that trial.

## Reproduction and change control

Use existing environments; no dependency installation is part of these commands:

```sh
python3 -B scripts/audit_regression.py $HOME/retrovault --suite application --evidence-root /absolute/audit-directory
python3 -B scripts/audit_regression.py $HOME/rvdb --suite rvdb --evidence-root /absolute/audit-directory
```

The runner applies a 240-second suite deadline, observes a 16 MiB log threshold,
preserves receipts, kills its owned process group and waits for its direct child.
Polling permits output overshoot; it is not a hard output-byte limiter. It does not
prove containment of descendants that escape the group, network isolation, or host
write denial. Review new tests before use.

### Original November change record

No SDK tools, core loading, gameplay, installation, dependency download, publisher
contact or security-policy changes were performed by this audit. Project source,
tests, documentation and disposable audit artifacts changed; production installations
and user save/configuration data were not intentionally modified. No new exhaustive
host-write audit or protected-core hash verification is claimed.

Review `retrovault.patch`, `rvdb.patch`, and the source inventory in the evidence
directory before accepting changes. Patches do not include untracked files; those
are separately snapshotted. No commit, push, release or automatic schedule is created.
Do not revert unrelated work when reviewing or rejecting this candidate.
