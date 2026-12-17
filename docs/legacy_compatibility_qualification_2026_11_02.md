# Legacy compatibility qualification — 2026-11-02

## Review-correction addendum

The initial evidence below is retained as historical evidence. Three review
findings have now been corrected in the candidate:

1. Inventories include a `.` entry for installation-root mode, UID and GID.
   Recovery refuses a changed root mode. A regression test changes the mode,
   verifies refusal without a move, then restores it and verifies recovery.
   Older journals lacking this entry fail inventory comparison; no automatic
   migration or implied trust is provided.
2. Every interrupted case retains the exact journal bytes in
   `interrupted-journal.json` before recovery changes the live journal.
   `interrupted-boundary.json` records its SHA-256 and independently specified
   expected versus observed root/archive presence and journal status. Mismatches
   fail the case before recovery. Exit `-9` alone is no longer sufficient.
3. Post-move failures retain their primary exception and attach the source,
   destination, receipt path and whether the move completed. CLI errors print
   this context. Uncertain rename completion is explicitly identified rather
   than asserted successful. Six tests cover both directions and failures in
   verification, directory synchronization and journal update.

Focused validation: **57 passed**. Persistent qualification: **12/12 passed**,
including all eight abrupt-termination cases with boundary assertions.
Full regression: **2,569 passed**, exit 0. Retained log and supervisor receipt:
`$LOCAL_EVIDENCE/legacy-review-regression-20261102/retrovault-regression-i8kpzxfa`

New evidence (original evidence remains untouched):
`$LOCAL_EVIDENCE/legacy-qualification-review-corrections-20261102`

The evidence demonstrates the tested boundary states; it does not prove the
origin of every possible SIGKILL or cover power loss. Diagnostic notes are not
a durable independent failure channel: process termination or reporting failure
may prevent delivery. A journal and endpoint review remains necessary after an
incomplete operation. No real installation was operated on. Release remains on
hold pending review of this revised evidence.

## Initial qualification record

Disposition: the five criteria pass within the synthetic preservation/recovery
scope below. Release and deployment remain on hold pending review. This is not
qualification of destructive removal, disk reclamation, real installations,
arbitrary version rollback, or execution of a legacy Python environment.

## Proposed recovery path

`scripts/legacy_release.py` adds an explicit, reversible alternative for managed
installations whose environment receipts are missing or unusable. It moves the
entire installation to a unique sibling directory using Linux atomic no-clobber
rename. It never deletes the retained installation. Unknown files, empty
directories, stored symlink text, and the old environment move with it.

The original installation must be quiescent: close RetroVault, emulators and
other writers first. Use a trusted host Python from the reviewed project root,
not the legacy environment. These commands are instructions, not authorization
to operate on an existing installation:

```sh
python3 -B -m scripts.legacy_release preserve-remove --root /exact/managed/install
python3 -B -m scripts.legacy_release preserve-remove --root /exact/managed/install --receipt /exact/printed/receipt.json
python3 -B -m scripts.legacy_release recover-preserved --root /exact/managed/install --receipt /exact/printed/receipt.json
```

The second command resumes an interrupted preservation. The third restores the
original location, without launching anything. Retain the printed receipt and
the sibling archive together. Recovery refuses an occupied destination and
changed contents. Never delete an occupied destination to force recovery.
Missing or malformed preservation receipts require manual evidence review;
there is no guessed receipt or automatic trust fallback.

An old `release.json` is opaque preserved data. The new inventory receipt is a
local preservation journal, always marked `UNVERIFIED`; it does not authenticate
the old release. Normal receipt-qualified rollback retains its strict checks.
No purge command is supplied. Storage is not reclaimed.

## Evidence and acceptance

| Requirement | Implemented behavior and evidence | Disposition |
| --- | --- | --- |
| Legacy recovery | All four old receipt states restore the original inventory; no legacy executable runs | PASS within scope |
| Safe removal | Whole-directory no-clobber move deactivates the original path; occupied destinations and unmanaged roots are refused | PASS for preservation removal |
| Unknown-file protection | Before/after SHA-256, modes, directory and link inventories match; unrelated fixture content remains unchanged | PASS within fixtures |
| Receipt integrity | Missing, malformed and legacy release receipts never gain trust; invalid preservation journals fail closed | PASS within cases |
| Failure safety | Eight SIGKILL cases across preservation/recovery and before/after move/journal update recover; focused tests cover I/O failures and conflicts | PASS within fault matrix |

The final persistent run contains 12/12 passing cases: four receipt states and
eight abrupt-termination cases. Each case has independently reviewable before,
interrupted/preserved and after inventories, plus child outcomes where applicable.
The plan, results and final receipt reconcile all 12 case identifiers.

Evidence directory:
`$LOCAL_EVIDENCE/legacy-qualification-20261102-final`

Reproduction (use a new evidence directory; existing evidence is never reused):

```sh
.venv/bin/python -B -m scripts.qualify_legacy_release --evidence-dir /new/disposable/evidence-directory
```

The full RetroVault regression run passed **2,562 tests**, exit 0, including 33 new
legacy tests and 17 existing release tests. Durable log and supervisor receipt:
`$LOCAL_EVIDENCE/legacy-qualification-regression-20261102/retrovault-regression-yqt_8zam`

The earlier 45-test focused run and initial 12-case evidence run are retained.
The final 12-case run followed removal of unused imports; its source-identity
record pins the final implementation, release helper and evidence generator.

## Limits and remaining review

**16 December 2026 follow-up.** The [file-change checks](project_audit_2026_11_02.md#concurrent-changes)
also cover the preservation journal, the source inventory and the exact directory
observed after each move. Recovery refuses to replace a destination that appeared
after inspection. The 12 disposable preservation and recovery scenarios passed
with these checks, including eight interruption points. Keep the installation
closed throughout this procedure.

- Bounds: 100,000 inventory entries, 8 GiB regular-file data, cooperative
  120-second inventory deadline, 64 MiB journal. Special files are rejected.
  These are cooperative checks, not externally enforced storage-I/O deadlines.
- The existing managed-root lock coordinates cooperating operations. This is not
  a guarantee against hostile concurrent writers, privileged actors or pathname
  races. The required quiescent-installation precondition remains material.
- Atomic rename and fsync reduce interruption risk. Process-kill tests do not
  simulate power loss, filesystem corruption or every possible failure point.
- Inventory checks cover bytes, modes, directory presence and stored link text;
  they do not independently audit ACLs, extended attributes or host integrity.
  Whole-directory rename retains those objects rather than recreating them.
- The test driver uses controlled synthetic children; it is not a qualified
  general-purpose isolation or descendant-containment supervisor.
- Recovery restores recorded original state, not a newly trusted environment or
  an arbitrary older version. Existing destructive removal remains outside this
  qualification. Real-install, hardware, artifact authentication, SDK provenance
  and independence-trial requirements remain separate.

No existing installation, production save data, SDK or installed core was changed
by this work. No SDK execution, core loading, gameplay, deployment or commit was
performed. Source changes remain review candidates in the working tree.

Rollback of this development change means excluding the three new Python files
and this documentation from a future release; do not reset unrelated audit work.
Any preserved installation must be recovered through its journal before deleting
its preservation directory. No automatic archive deletion is authorized.
