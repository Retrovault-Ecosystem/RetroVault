# Private downloads for Managed Libretro

## Playing a game

Open **Settings → Core Manager**. Choose **Managed downloads** in the core
filter to see missing cores with a download source. Select a system and
core, then choose **Set up on first Play**. In the Library press **Play**.
For installed or locally prepared cores, use the **Managed Libretro** filter.

* **Play** checks the local copy first. If the core is missing, RetroVault
  downloads and checks just that core, then starts the selected game.
  You can cancel the transfer. A cancelled or failed transfer stops Play.
* You still choose whether to switch players or install from Core Manager.
  **Local files only** disables automatic network transfers for Managed cores.
* When the core is installed, the game opens directly. The same installation
  works after restarting RetroVault and for other games that use that core.
  A second setup request during the same download stops with a message.
  Wait for the first window to finish and press **Play** again.

Your games, firmware, saves and artwork are separate. Selecting another
source or turning downloads off leaves them in place. To change your choice
see [Managed core server](managed_libretro.md#where-the-files-come-from).

## What is private

The optional service keeps an independent copy of each approved build under
the current Linux account. It listens only on `127.0.0.1`. The computer can
serve its own requests without Internet access. A fresh client on this
account can start with an empty install folder and empty build cache. A new
computer needs its own source or an exact local file.

The source and RetroVault authenticate each other for each private HTTPS
transfer. The server accepts one complete file request per connection.
It checks that the requested file belongs to its inventory and verifies
its bytes. The app checks the size and SHA-256 against the approved build
in its own catalog. A source cannot add support for new builds.

* The app needs no private connection to use an installed core.
* Browsing the Library and changing the source make no network requests.
* The private client certificate stays scoped to this connection. The
  request bypasses proxies and refuses redirects. System trust settings
  stay unchanged.
* This feature assumes the local account and its systemd user session are
  trusted. Keep both private folders out of Git, distribution packages,
  screenshots and shared backups. Never send a private key to another user.

## Setting up another development workstation

This is a maintainer operation for an ordinary Linux user running systemd
with the standard `~/.local/share` location. The repository and all exact
approved builds must already be present on the **source** computer. Use
the same source revision that supplied the approved gameplay records.

1. Check that the core files are either installed in
   `~/.local/share/retrovault/libretro/cores` or already prepared in
   `$XDG_CACHE_HOME/retrovault-core-builds/<sha256>/<filename>`. The
   default cache is `~/.cache`. Preparation cross-checks each build
   against the desktop catalog and the retained verification ledger.
2. From the repository root, create the store **once** on an unused
   loopback port. This requires the project Python environment and
   `/usr/bin/openssl`. The command refuses to overwrite existing files.
   If it stops, inspect the error and preserve any partial output.
3. Verify the store and the generated user units before enabling the
   listener. The socket activates a short-lived handler for each request.

```bash
.venv/bin/python -I -B tools/managed_core_source.py prepare --port 24681
.venv/bin/python -I -B tools/managed_core_source.py verify
systemctl --user daemon-reload
systemctl --user enable --now retrovault-core-source.socket
systemctl --user status retrovault-core-source.socket
```

The source lives in `~/.local/share/retrovault-core-source`. The app reads
its pairing from `~/.local/share/retrovault-core-access`. The unit files are
`retrovault-core-source.socket` and `retrovault-core-source@.service`
in `~/.local/share/systemd/user`. The setup creates a certificate pair valid
for 1,095 days. Use the following read-only checks to inspect the source
and certificate expiration dates.

```bash
.venv/bin/python -I -B tools/managed_core_source.py verify
openssl x509 -noout -dates -in ~/.local/share/retrovault-core-access/client.pem
openssl x509 -noout -dates -in ~/.local/share/retrovault-core-access/server.pem
```

If the certificate expires or the pairing changes unexpectedly, disable the
listener and inspect both sides before replacing the pairing. Never disable
certificate checks. Existing installed copies keep working. To stop serving
without deleting any files, run the following after current transfers finish.

```bash
systemctl --user disable --now retrovault-core-source.socket
```

## Using a separately managed HTTPS server

Enter the base address without credentials. It must serve each raw approved
file at `<base>/<sha256>/<filename>` over HTTPS without redirects. Do not
enter the private loopback URL as a custom address. Use **My private source
on this computer** for the paired connection. The generic HTTPS option uses
the normal public trust configuration and never sends the private client key.
