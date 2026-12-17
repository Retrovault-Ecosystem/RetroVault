# Linux release provenance

**Q04 · 16 December 2026 · Release on hold.** The Linux installer now requires
a detached publisher signature for new builds. The test key was disposable.
No production key has been approved, and the current working tree contains
uncommitted sources. Neither project HEAD carries a commit signature.

## Dependency review

The target is Ubuntu 26.04 x86-64 with CPython 3.14. The
[trusted manager](../scripts/linux_release.py) lists each accepted wheel's
filename, size and SHA-256. The prior seven files all matched their
[PyPI release records](https://docs.pypi.org/api/json/). They remain intact.

| Input | Reviewed change | Publisher evidence for the candidate |
| --- | --- | --- |
| PyQt6 and PyQt6-Qt6 | 6.11.0 and 6.11.1 to 6.12.1 | PyPI hashes, no file attestations returned |
| PyQt6-sip | 13.11.1 to 13.13.1 for the new bindings | PyPI hash, no file attestation returned |
| PyYAML | 6.0.3 to 6.0.5 with LibYAML 0.2.6 | PyPI hash, no file attestation returned |
| pip | Locked 26.3.1 for offline setup, outside site-packages | Verified PyPI publish attestation for `pypa/pip` |
| setuptools and wheel | Removed from the application requirements | No runtime consumer found |
| Development tools | Pillow 13.0.0, packaging 26.2, pytest 9.1.1, pluggy 1.6.0, iniconfig 2.3.0, Pygments 2.21.0 | Publish attestations verified for the first five. Pygments had no file attestation. |

The [PyPI verifier](https://docs.pypi.org/attestations/consuming-attestations/)
ran offline against local wheels, provenance documents and expected upstream
repositories. It used the verifier's bundled Sigstore trust data. PyPI file
metadata authenticates a repository lookup over HTTPS. It cannot supply a
missing publisher signature.

The [OSV version queries](https://google.github.io/osv.dev/post-v1-querybatch/)
and PyPI advisory records returned no matches for the eleven selected
top-level Python packages. This snapshot excludes general host OS coverage.
Recheck when changing pins and before distribution.

- Qt 6.12.1 addresses the vendor's [SVG](https://www.qt.io/blog/security-advisory-cve-2026-95611-qt),
  [WAV](https://www.qt.io/blog/security-advisory-cve-2026-118968-denial-of-service-vulnerability-in-wav-audio-decoding-impacts-qt)
  and [XML](https://www.qt.io/blog/security-advisory-cve-2026-131915-qt) advisories.
  **[CVE-2026-124650](https://www.qt.io/blog/security-advisory-cve-2026-124650-qt)
  still covers 6.12.1.** The reviewed application contains no custom font
  loader or bundled fonts. Keep untrusted fonts out and review the vendor fix
  or a patched build before release. The Qt binaries identify ICU 73.2 and
  FFmpeg 9.0.2. The [ICU advisory](https://ubuntu.com/security/CVE-2025-5222)
  concerns the absent genrb program. A newer [FFmpeg 9.0.3](https://ffmpeg.org/download.html)
  exists. Those version strings cannot establish the precise native patch sets.
- The previous YAML wheel contained LibYAML 0.2.5. The replacement embeds
  [LibYAML 0.2.6](https://github.com/yaml/libyaml/releases/tag/0.2.6), which
  addresses CVE-2026-44842. The application uses Python's safe loader.
  [PyYAML 6.0.5](https://github.com/yaml/pyyaml/releases/tag/6.0.5) also
  bounds integer parsing for CVE-2026-142207 and fixes merge-key regressions.
- The former setuptools 83.0.0 pin matched a
  [Windows-only legacy installer advisory](https://github.com/advisories/GHSA-xmj3-9gf7-h52w).
  A separate check of pip's 18 vendored components found three setuptools
  advisory groups. The wheel carries only `pkg_resources` from that project.
  The affected [PackageIndex](https://github.com/advisories/GHSA-5rjg-fvgr-3xxf),
  [source builder](https://github.com/advisories/GHSA-h35f-9h28-mq5c) and
  Windows installer code paths are absent. Version 2 creates its venv
  without ensurepip. The existing development venv and Ubuntu packages are unchanged.
- [Pillow 13](https://pillow.readthedocs.io/en/stable/releasenotes/13.0.0.html)
  replaces the affected 12.3.0 test and artwork dependency. No artwork was regenerated.

## Build and review

Run from the trusted checkout. Use a clean build source and an empty wheel
directory. Only the explicit download command needs a connected environment.
Use an independently maintained pip there. The printed lock contains all
four runtime dependencies and the installer. [Hash checking](https://pip.pypa.io/en/stable/topics/secure-installs/)
also applies during offline setup.

```sh
python3.14 -IB scripts/linux_release.py wheel-lock > "$LOCK"
python3.14 -IB -m pip --isolated download --only-binary=:all: --require-hashes \
  --dest "$WHEELS" -r "$LOCK"
python3.14 -B -m scripts.linux_release build --repo . --release "$ID" \
  --bundle "$BUNDLE" --bundle-sha "$BUNDLE_SHA256" --producer-commit "$RVDB_COMMIT" \
  --wheels "$WHEELS" --output "$ARCHIVE"
```

The reviewer needs the approved release ID, both full commit IDs, the original
RVDB digest and the proposed archive digest from separate review records.
The [offline reviewer](../scripts/review_linux_release.py) reads the committed
blobs directly, removes local ROM paths from a copy of RVDB, and reconstructs
the entire compressed archive. A dirty build or a mismatch blocks approval.

```sh
python3.14 -B -m scripts.review_linux_release "$ARCHIVE" --sha256 "$SHA256" \
  --release "$ID" --repo . --source-commit "$APP_COMMIT" --rvdb-repo "$RVDB_REPO" \
  --producer-commit "$RVDB_COMMIT" --bundle-sha "$BUNDLE_SHA256" --wheels "$WHEELS"
```

The comparison establishes byte identity to the selected inputs. The owner
must authenticate those inputs and authorize a release separately. A publisher
would sign the exact archive bytes using an [OpenSSH detached signature](https://man.openbsd.org/ssh-keygen.1)
in namespace `retrovault-linux-release-v2`. The installer accepts one independently
trusted Ed25519 public key. Never take a key from the download being checked.

## Offline verification

Use the trusted manager and its companion [file guard](../services/file_guard.py)
from the same reviewed checkout. A new candidate must contain those exact
sources. Keep the checkout and the verification key separate from the archive.
The first command checks the archive
without installing. The remaining commands apply only to an approved installation.

```sh
python3.14 -IB scripts/linux_release.py verify-archive "$ARCHIVE" --sha256 "$SHA256" \
  --publisher-key "$TRUSTED_PUBLIC_KEY" --signature "$SIGNATURE"
python3.14 -IB scripts/linux_release.py install "$ARCHIVE" --sha256 "$SHA256" \
  --publisher-key "$TRUSTED_PUBLIC_KEY" --signature "$SIGNATURE" --root "$ROOT"
python3.14 -IB scripts/linux_release.py verify-archive "$ARCHIVE" --sha256 "$SHA256" \
  --publisher-key "$TRUSTED_PUBLIC_KEY" --signature "$SIGNATURE" --root "$ROOT"
```

With `--root`, the comparison checks the selected application and its receipt
against the signed archive. It also checks the installed runtime against the
original [wheel records](https://packaging.python.org/en/latest/specifications/binary-distribution-format/).
Only pip's generated INSTALLER, REQUESTED and rewritten RECORD have separate
handling. The venv launcher, generated scripts, installed RECORD bytes and
host interpreter remain local trust boundaries. Ordinary `verify` checks
the local inventory only.

The [existing recovery procedures](usqe_milestone12_linux_distribution.md#build-and-use)
still cover version 1 installations. For a historical version 1 archive with
an independently approved digest, `install --legacy-sha256-only` explicitly
selects checksum-only handling. It cannot install version 2, replace an active
signed release or silently recover from a signature failure.
