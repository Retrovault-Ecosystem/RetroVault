# Configuration and startup reproducibility

## Milestone #14 integration status

Milestone #14 closes the approved 14-milestone roadmap. No Milestone #15 has begun.
See [M14 evidence and limits](milestone14_final_integration.md). RVDB `validate` (or `v`)
and `build` now return nonzero process status on failure. Build rejects duplicate IDs
and replaces its output atomically only after successful serialization/flush.
The existing consumer bundle installation and configuration ordering below are unchanged.
Standalone settings distinguish a successful save with a failed refresh from a write failure.
Historical runtime files are not automatically deleted; archive extraction is retained cache.

## Setup

Use the repository's virtual environment, not a global Python installation with
accidental dependencies. From the RetroVault checkout:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
# Required only for development/tests and rebuilding approved artwork:
.venv/bin/python -m pip install -r requirements-dev.txt
```

PyYAML is an application dependency. Pillow and pytest are development/tooling
dependencies. RetroArch, libretro cores and an optional 7-Zip executable are external
installations; installing Python dependencies does not install them.

The RVDB runtime bundle remains explicitly delivered, Git-ignored application data.
Obtain a bundle from the RVDB producer's validated build, then install that exact file:

```sh
.venv/bin/python -m scripts.install_rvdb_bundle /absolute/path/to/rvdb.bundle.json \
  --expected-sha256 APPROVED_SHA256 --producer-commit APPROVED_FULL_COMMIT
.venv/bin/python -B -m scripts.check_startup
.venv/bin/python app.py
```

The installer requires an independently approved SHA-256 and full producer commit
from `https://github.com/Retrovault-Ecosystem/RVDB`. Obtain these through the trusted
producer review/build process, not merely from a file accompanying an unknown
candidate. The commit is recorded provenance, not a signature or an online Git
verification. Producer schema/reference validation remains RVDB's responsibility;
consumer validation checks the existing portable contract without redefining it.

Before atomic activation, the installer writes `<bundle>.rollback.json` containing
the exact previous validated bytes/checksum and intended candidate provenance.
This is an intent checkpoint, not proof activation completed. It retains one
rollback point; repeated installation of identical bytes does not overwrite it.
A persistent `<bundle>.delivery.lock` coordinates explicit delivery commands.
A failed stage or replacement leaves the active bytes intact. Staged files are
cleaned on handled errors; abrupt process termination may leave an inert staging
file, which is never selected at startup. No general cache reclamation is performed.
File contents are flushed and synced before replacement; this is not a guarantee
against every filesystem/power-loss failure. Keep independent release backups.

Rollback is explicit and needs no source file or network:

```sh
.venv/bin/python -m scripts.install_rvdb_bundle --rollback
```

Use `--destination /absolute/path/to/bundle.json` consistently for an alternate
installation. Rollback revalidates retained bytes, refuses corrupt checkpoints,
and refuses to replace an unrelated valid active bundle. A missing or malformed
active bundle can be recovered. First installation has no previous bundle to
restore. A malformed existing active bundle prevents a new install from silently
replacing the rollback point; recover through its existing checkpoint first.
The local checkpoint is integrity-checked, not protected against an attacker who
can rewrite it and its checksum. Destination/checkpoint symlinks are rejected.

Run updates with RetroVault closed and restart afterward. No automatic reload,
download, user-store migration, readiness promotion or sibling-repository runtime
search is introduced. Without an update, offline startup continues with the
installed bundle. Missing/invalid bundle startup retains its existing diagnostics.

Launch from another directory with the absolute paths to the environment and app:

```sh
/absolute/path/to/retrovault/.venv/bin/python /absolute/path/to/retrovault/app.py
```

Application resources, including RVDB, are resolved from the checkout, not the
working directory. For module-based diagnostic commands from another directory,
set `PYTHONPATH` to the checkout explicitly.

## Configuration contract

`config/retroarch.yaml` supplies portable defaults. User overrides live at
`$XDG_CONFIG_HOME/retrovault/runtime.json`, falling back to
`~/.config/retrovault/runtime.json`. Recursive dictionary merging and whole-list
replacement are unchanged; unrelated extension keys are retained. Known fields
are validated before consumers use them. Source IDs are unique, enabled flags are
booleans, and local source records include ID, name, type and absolute/tilde path.

Directory/configuration-file values accept absolute paths or `~`, not paths relative
to the working directory. Empty paths mean unconfigured. Executables may be an
absolute/tilde path or a bare PATH command, but not a relative path containing `/`.
No environment-variable substitution is performed inside saved values.

Fresh defaults contain no Library sources and no assumed core directory. Existing
user overrides remain effective and are not rewritten during startup. Settings can
save an empty Library or create the first source when a directory is supplied.
Managed Libretro is the first choice on supported systems. RetroArch controls
appear only when the application finds an installed player. RetroVault validates
the executable when saving those runtime settings. A missing optional player
does not block edits to unrelated settings or erase your previous choice.
Browsing the game catalog requires neither an emulator nor a core.

ConfigWriter locks the configuration directory while merging an update. It
preserves unrelated keys and checks the original version again at publication.
If another window changed the file, reload Settings before saving again.
Filesystem errors are reported in Settings. Malformed configuration stays in place. Startup
shows the failing file/field and exits before Library construction on invalid
configuration. Correct the file and restart. This is not a multi-process transaction
or a synchronization service.

## Startup and activation

Preflight reads settings, validates the bundle, reports resolved locations and
checks basic executable/core/config availability. `python -B` also suppresses Python
bytecode writes. Preflight does not scan ROMs, migrate identities, create user stores,
invoke RetroArch or install assets. Its output is configuration evidence, not a
claim that a core or presentation is playable. Exit 1 indicates invalid configuration
or unavailable RVDB; missing local emulator prerequisites are warnings so setup can
continue.

Missing/invalid RVDB permits the application shell and Settings to open, but blocks
Library scanning/import until a valid bundle is installed and the application is
restarted. This prevents silent legacy-only identification such as the earlier
Genesis defect. Normal configured Library startup retains its established identity
registration/migration behavior. Disposable archive caches retain their invalidation
rules and do not become identity or runtime validation authority.

| Change | Takes effect |
| --- | --- |
| RetroArch executable | After application restart; Settings keeps showing the restart notice until then |
| RVDB bundle | After application restart |
| Primary RetroArch config | Next launch |
| Core and production overlay/shader roots | Next launch, with existing validation |
| Source path changed through Settings | Existing live Library reload signal |
| Artwork/overlay browser root | Existing page refresh signals |

The launcher reads one fresh configuration snapshot for package roots and primary
selection for each launch. The shared executable remains the one selected at window
construction. Separate UI operations may reload settings; there is no global frozen
configuration and no promise of atomic external edits spanning multiple user stores.

If the emulator changes while an archive or cheat picker is open, RetroVault
stops that launch. Launch again to use the updated emulator and its save
locations. A failed settings read or cancelled launch leaves play history alone.

## RetroArch primary configuration

Optional `retroarch.primary_config` is exposed in Settings. Priority is explicit
`LaunchProfile.config`, then the saved setting, then compatibility discovery:
Flatpak config, XDG config, native `~/.config/retroarch/retroarch.cfg`, and
`~/.retroarch.cfg`. Settings/preflight show the selected source. Automatic discovery
is deterministic but does not infer which installation a wrapper executable uses;
set the explicit path when multiple installations exist.

Canonical production launches isolate the selected primary config even without a
Wayland video-driver override. Missing primary configuration blocks that production
launch with a diagnostic. Space- and tab-separated directives are supported.
Duplicate controlled directives and `#include` configurations fail explicitly;
select a standalone config rather than silently leaving competing presentation
settings active. Persistent RetroArch configuration is never rewritten.

The existing session, overlay, core-options, shader, containment, adaptive bezel and
cheat services still own their layers. One ordered pipe-delimited `--appendconfig`
argument, qualified core geometry, shader behavior and process-group cleanup remain
unchanged. The qualification runner honors the same saved primary-config choice.

## User data and caches

Durable filenames and schemas for favorites/recent history, identities, collections
and presentation assignments remain unchanged. Active transient owners and archive
classification/extraction use `$XDG_CACHE_HOME/retrovault`, with `~/.cache/retrovault`
as fallback. Empty or relative XDG values use the home fallback; preflight reports
relative values. Explicit injected directories still take precedence.

Changing the cache root does not move/delete older caches. Cold caches may rebuild;
archive extraction caches remain separate from one-session transient cleanup.
Existing explicitly saved artwork and asset paths are honored as written.

No new platforms, artwork, shaders, RVDB schemas, identity migration, background
scanning, installer distribution, hot executable switching, automatic downloads,
cross-platform qualification or cloud/multi-process synchronization are included.

## Saves and recovery

Quit the game normally. In the Library, select the game, open **Saves and
recovery** and choose the physical edition if prompted. This screen supports
registered loose cartridges with separate RetroArch storage or native Snes9x.
For [Managed Libretro](managed_libretro.md), use the running game's save-state
controls. Archive launches keep their existing save routing.

1. For RetroArch, **Use separate saves for this edition** is optional. It starts
   with empty folders the first time. Returning to RetroArch's folders keeps
   both sets of files. Enabling separate storage again reuses that edition's
   files. Nothing is automatically moved, copied or merged.
2. Select an existing in-game save or emulator state. **Show folders** reveals
   the locations. **Back up save** creates a `.rvsave` under
   `$XDG_DATA_HOME/retrovault/save-backups` (normally
   `~/.local/share/retrovault/save-backups`).
3. Choose **Restore backup** to replace the selected file. RetroVault checks
   the backup against the edition, cartridge, emulator, core, file type and
   destination before asking for confirmation. Review the sizes. After approval,
   RetroVault saves the current contents first and shows that safety backup's
   location. Select it to undo the restore.

The limits are **8 MiB** for in-game saves and **32 MiB** for emulator states.
Oversized saves stay in place. Earlier RetroVault version 1 backups remain
readable within those limits. Invalid, mismatched or oversized backups stop
before replacement. Recovery requires an existing destination. It cannot
convert another emulator's save format or authenticate a third-party backup.

Close the game before restoring. The confirmation dialog leaves the application
responsive. Restore rechecks the original file and folder after confirmation,
verifies the safety archive, then checks the archive again as the save changes.
If another writer changes a file, refresh **Saves and recovery** and check both
versions. Keep any partial or recovery path named in the message until reviewed.
Do not delete it to force a retry. An edition that uses managed saves keeps
the [separate Managed Libretro recovery rules](managed_libretro.md#recovery).

## Cached 7z launches

For the regular RetroArch route, RetroVault checks the selected archive member
again at launch. A cached copy needs the current size and CRC. A damaged copy
is rebuilt from the selected member, and entries without a CRC are extracted
afresh. Only a successful, checked extraction replaces a cache entry. The
original archive stays in place and remains the Library identity.

The Linux reader accepts 7z files up to 16 GiB. Listings are limited to 4 MiB,
8,192 entries and 16 KiB per record. The output limit is 128 MiB per cartridge,
or 16 GiB for `.bin`, `.chd` and `.iso` images. Listing and extraction have
30-second and 120-second process deadlines. Slow filesystem calls can delay
cleanup. CRC detects accidental corruption and does not authenticate the source.


## Milestone #7 qualification and closure

Completed 2026-09-30. Evidence is retained under `build/milestone7/`:

- `automated-tests.log`: 1,999 passed; `final-settings-tests.log`: 82 passed after
  the final persistent restart-notice correction.
- `startup-diagnostics.json`: no errors or warnings from an unrelated working directory.
- `nes/report.json`, `snes/report.json`, `genesis/report.json`: successful bounded
  production launches from `/tmp`, clean Stop/shutdown, no remaining process group
  or session transients, and unchanged persistent RetroArch configuration.
- `acceptance-evidence.json`: selected PNG hashes and effective presentation settings
  match the previously user-accepted NES/SNES/Genesis baseline. These reports are not
  screenshots or a substitute for human visual observation.
- `preserved-files-before.json`: baseline for the 12 checked user/configuration/artwork
  files; all remained unchanged after qualification.

Dependency consistency and compilation checks passed. The RVDB producer and consumer
bundle SHA-256 remains `0c32be3117d31830c5c2e4a8554b2c2f627ed7474c81dbc1697511e5afbf3b9a`.
No RVDB changes were required. Qualification covers the installed Linux environment;
it does not claim distribution packaging or other operating-system qualification.

Requested repeat verification: `retest/nes/report.json`, `retest/snes/report.json`,
and `retest/genesis/report.json` each passed a 20-second run, Stop/shutdown,
persistent-config preservation and complete transient cleanup. Fresh visual
acceptance remains unconfirmed; process success alone does not establish it.


## USQE #2: Library browsing preferences

The implemented Library browsing group in Settings previews three application preferences:

| JSON field | Default | Accepted values |
| --- | --- | --- |
| `library.display.opening_view` | `gallery` | `gallery`, `details`, `compact` |
| `library.display.card_size` | `default` | `small`, `default`, `large` |
| `library.display.normal_sort` | `name` | `name`, `year` |

Changes preview in memory. Navigate to Library to inspect them, then return to Settings.
Apply saves through the existing atomic ConfigWriter. Cancel restores the last applied
preferences without undoing current game selection or search/filter actions. Reset only
previews approved defaults; Apply is still required. Closing the app discards unsaved preview.
Ordinary Library view/sort clicks stay session-only and do not change the Settings draft.

Missing values use defaults without writing. Invalid/obsolete display values fall back
per field; a malformed display section falls back entirely. Submitted values are validated
strictly. Invalid JSON and unrelated invalid configuration retain their existing errors.
No migration occurs. Unrelated configuration and unknown fields are preserved.

A failed write retains the previous durable configuration and leaves an explicitly unsaved
preview available for retry or Cancel. Successful write/failed reread is reported as saved
with a refresh warning; the successfully written preferences become the applied baseline.

Default Gallery cards remain 190 px wide with a 160×200 artwork area. Small uses
170 / 140×175; Large uses 230 / 200×250. These are bounded choices, not pixel controls.
The existing five-column grid remains; narrow views may require horizontal scrolling.
Artwork retains its aspect ratio. Candidate sizes elide long titles and expose the full
name in a tooltip; protected Default title rendering remains unchanged.

Name retains the original startup service order until a normal refresh sorts it; Year
sorts at startup. Normal refresh Name/Year comparison semantics are unchanged, including
unknown years first. Recently Played retains history order and playlists remain independent.

These settings have no gameplay/presentation/runtime authority. See the
[Milestone #2 record](usqe_milestone2_customization.md) for evidence and approved closure.


## USQE #3: Background Library discovery

With valid RVDB knowledge and enabled sources, the window opens before Library discovery
finishes. Refresh and Bulk Import prepare a detached candidate Library in a worker.
The last published Library remains available for browsing. Progress reports observed
work, not a guessed completion percentage. Cancel scan discards preparation; another
Refresh supersedes older preparation. Only the latest requested update may publish.

Publication runs on the application thread and cannot be cancelled once it starts.
It rejects changed source/artwork settings or identity-registry snapshots. Current
favorites, selection, filters, view preferences and scroll positions are retained where
applicable. Initial default Name ordering preserves the established startup behavior.
Closing waits for the owned discovery worker to stop before normal runtime shutdown.

Persistence retains existing atomic per-file writes and retryable identity migration.
If a later write or preparation step fails, earlier source/identity writes may already
be durable; the UI reports this and asks for a retry. It does not promise a cross-file
rollback. Archive discovery listing has a 30-second timeout and terminates only its
owned listing process on cancellation. See [cached 7z launches](#cached-7z-launches)
for the separate extraction checks.
Cancellation is cooperative: a blocking filesystem call or canonicalization phase may
delay acknowledgement. Final publication and rendering still run on the UI thread.
See the [Milestone #3 record](usqe_milestone3_responsive_discovery.md) for measured limits.
