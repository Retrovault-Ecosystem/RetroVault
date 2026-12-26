# RetroVault desktop guide

## Find your way around

Choose a section on the left, then use the tabs just above your games or tools.
**How do I…?** stays in the middle of the top bar. Press **F1** to get help
for the current view.

| Section | Open | What you can do |
| --- | --- | --- |
| My Games | **Game Library** | Browse **Games**, explore **Systems**, organize **Playlists** or search the **Catalog**. Your game search stays in place while you switch tabs. |
| Game Visuals | **Media** | Browse **Media Packs**, preview styles or change one kind of media at a time. |
| Configuration | **Settings** | Open **Core Manager** to see which cores can play your games. RetroArch controls appear when it is installed. |

## Start here

1. In **Game Library**, choose **Add games…** and pick a folder with your games.
   Your files stay where they are. Use **Refresh Library** when you add more files.
2. Pick a game. **Play** starts it. If you have several copies, choose the one you want.
   A gold setup message explains anything missing. For a different look, choose **Media…**.
3. Press **F1** in the main window for **How do I…?**. Search for a task such as
   “save”, “controller” or “cover”. Choose the button under the instructions to go there.

On a small screen, **Add games…**, **Refresh Library** and **Pick for me** are
shortened to **Add…**, **Refresh** and **Random**. Hover over a sidebar icon
for its name and shortcut. **Clear filters** brings hidden games back.

### Choose which versions to add

**Add games…** asks you to review a folder when it contains several regions,
multiple copies of a game, or labels such as a language, a dump flag, a revision,
a mod or an early release. Ordinary unmarked games can go straight into your Library.

* Choose **Region** and **Language** independently. You can choose several
  values in a list. For example, **USA** and **Europe** include either region.
  Adding **EN** then keeps only versions that also list English, including
  **EN-US** and **EN-GB**. Choose a specific language code to narrow it further.
* Use **Release type** to find fan mods, translations, unofficial releases,
  pre-releases, special editions and revisions. **Standard** means there is no
  different release tag in the name. It does not certify originality.
* **Dump quality** describes the label on the copy. A name like
  `Sky Patrol (USA) (En) [!].nes` reads **USA**, **EN**, **Verified Good Dump**.
  The `[!]` comes from the name. RetroVault has not compared it to a trusted dump.
  **Unknown** means the name didn't specify that detail.
* Check individual versions or use **Check shown** and **Uncheck shown**.
  Only checked results still shown when you click **Import** are added.
  Clearing the filters brings back earlier checkmarks. **Cancel** leaves the
  folder and Library unchanged.

RetroVault remembers skipped files across restarts and refreshes. To add them
later, use **Add games…** on the same folder and check them. Existing Library
entries and saves are kept. Supported 7z archives can be narrowed to individual
playable versions. Arcade ZIP sets stay together. No game file is changed.

**Neo Geo:** Keep the original short ZIP names. A recognized set such as
`mslug.zip` appears as Metal Slug. Its shared `neogeo.zip` supplies system
files and stays out of the game list. Keep it beside the games. The Library
uses the Neo Geo set name for artwork and passes the original ZIP to FinalBurn
Neo in RetroArch. A different edition or test build keeps its own identity.

**Arcade games** use the original ZIP in RetroArch. For example, Willow uses
MAME and can start without a console screen preset. Some Capcom games need
an extra sound file in MAME. When it isn't beside the game, RetroVault can
choose FinalBurn Neo before launch for a complete matching set, such as
1944: The Loop Master. It checks the file names, sizes and checksums listed
in the selected ZIP. The player checks the game data. A different set can
still need the MAME version of the game, its parent or the QSound files.
RetroVault never downloads firmware or tries another player after an error.

### Which other files do I need?

Choose **Files to check** to isolate games that need attention. Select one and
choose **View required files…**. You can search for a filename in the import
window, including a BIOS (the system software from a console), a disc track or a
shared arcade file. For example, a US Sega CD game may need `bios_CD_U.bin`.

* **Missing** means the file was absent from the folder checked.
* **Check** means the right file depends on your player, region or edition,
  or RetroVault could not verify its location. If several BIOS options appear,
  look for the one matching your system and game.
* **Found** means a readable, nonempty file matches the name. **Included**
  means it appears in the archive. These checks cannot prove its contents.

You can import the game and supply missing files later. Keep tracks with their
disc and use the player's system folder for BIOS files. RetroVault never fetches
the game or system software for you. Unknown releases may have other requirements.

### Play a game with several discs or floppy disks

Add the folder that contains all the parts. For example, `Trip (Disc 1).chd`
and `Trip (Disc 2).chd` appear together. The same applies to numbered floppies
and Side A / Side B. A local `.m3u` or `.m3u8` list takes priority when present.
Keep every track with its original disc sheet, including files such as
`.bin` and `.wav`. You don’t need to join, convert or unpack a supported set.

Press **Play** once. If several systems use the same format, pick the system.
RetroVault uses the compatible disc player and creates any needed list privately.
It reads only the selected set from a supported ZIP or 7z archive and keeps
writable floppy copies separate from the originals. You can cancel preparation.

If the game asks you for the next disc, open **Quick Menu → Disc Control** in a
compatible player, eject, choose the next disk and insert it. The game decides
when a swap is needed. Multi-file sets require an installed RetroArch player
and a core that supports lists and the images in that set. A few players only
accept a single image. RetroVault reports incomplete or incompatible sets
instead of guessing which copy to launch.

### What happens the first time I press Play?

After you choose a game or edition, **Play** uses the installed core for your
selected player. If it is missing, RetroVault installs a matching local build or
downloads and verifies just the recommended core, then continues the launch.
You can cancel. Later launches use the installed copy, including after a restart.
Browsing or importing does not download cores.

Your chosen player and existing saves stay in place. If you selected **Local
files only**, or a verified download is unavailable, you may need to supply a
compatible local file. RetroVault won’t replace an unverifiable installation.

## Find a game

Press **Ctrl+K** from any page. Search the whole Library by title, system,
year, genre, developer or publisher. Try combining a system with part of a
title. Choose **Favorites**, **Multiple editions**, **No cover linked** or
**Needs setup** to narrow the list. Use the arrow keys and **Enter** to
open Game info. **Esc** cancels without changing the Library view.

When several versions of the same game are recognized on one system, they
share one Library card. Choose **Play**, click a version and confirm your
choice. Check the filename below the recommendation. If two versions have
the same filename, the folder tells them apart. **Cancel** returns without
starting a game. RetroVault keeps the original files and their save identities.

| In the main window | Shortcut |
| --- | --- |
| Next or previous tab in this section | Ctrl+Page Down or Ctrl+Page Up |
| Game Library, Systems, Playlists | Alt+1, Alt+2, Alt+3 |
| Overlays, Media, Filters, RetroArch Cores | Alt+4, Alt+5, Alt+6, Alt+7 |
| Settings | Ctrl+, |
| Search titles within the current Library filters | Ctrl+F |
| Gallery, Details, Compact | Ctrl+1, Ctrl+2, Ctrl+3 |

## Find a system

Choose **Game Library → Systems** and expand a family such as **Atari** to find its 2600,
5200, 7800 and other systems. Search by system, alternate name or core.
Choose **In my Library** to see just the systems with games in your collection.

The offline list groups names from the pinned [Libretro core descriptions](https://github.com/libretro/libretro-super/tree/93f0b2ea66d1a1ea335c18d6009245958cc3e4a0/dist/info)
and [game databases](https://github.com/libretro/libretro-database/tree/cfa993720857619c41e117863462e857fa3db9a9/rdb).
Regional names can lead to the same entry. Some entries are for reference only.
Only systems connected to the RetroVault Library have game and media actions.
Browsing the list never installs a core.

## When a system needs setup

Select a game or open **Game Library → Systems** to see what is missing.
To see every affected game, open **Quick Find** and choose **Needs setup**.
The check uses local information and downloads nothing.

The former **Setup · 1** button meant one system needed attention.
**All genres** showed all categories until you picked one, such as Racing.
Both controls are hidden. **Clear filters** restores the full list.
You can still search by genre in **Quick Find**.

| Message | What to do |
| --- | --- |
| RetroArch needed | Install RetroArch or select the copy already on your computer under **Settings → RetroArch Runtime**. |
| A core is needed for RetroArch | Choose **Play** to download an available signed core once. You can also select an existing **Core directory**. If several copies match, select a folder containing one matching copy. |
| Check core support | Open **RetroArch Cores** to review compatible systems. A catalog entry alone does not mean the core is installed. |
| Managed Libretro needs attention | Open **Settings → Core Manager** and search for your system. Select its exact build and check the game file types. See [installing a core](managed_libretro.md#core-manager). |
| Snes9x needed | If you chose standalone Snes9x, check its application path in SNES settings. |

After a repair, choose **Settings → Core Manager → Check again**.
RetroVault keeps your chosen player and checks the game again at launch.

## Media Studio

Select a game in **Game Library** or **Playlists** and choose **Media…**.
You can also open **Systems → Edit media…** or **Media → Media Studio…**.
To start with a particular installed overlay or filter, select it in
**Overlays** or **Filters** and choose **Media Studio…** at the top.
On small screens the button says **Studio…**.

1. Under **Change**, choose **One game**, **One system** or **All systems**.
   You can change the system and look up a title or filename right here.
   If you see a file picker, check the edition before saving.
2. Choose a section on the left. Check the line above the preview to see
   what will change and which player uses it.
3. Save the choices you like. **Done** closes the window. It keeps saved
   choices and discards previews. **Download media…** gets [media by system](#download-media-by-system).
   **Get media…** offers [individual extras](#get-media).

| Section | What you can change |
| --- | --- |
| Pictures | For one game, pick a picture or a 3D box for the Library card. **Use system setting** undoes that choice. For a system or all systems, pick a preferred view and choose **Save card style**. Individual choices win, then the system style, then the Library style. |
| Videos | **Choose video…** links one MP4 to the game. **Choose folder…** links clips to one system. **Use system folder** removes the individual link and leaves the video on disk. Pictures and videos follow the Library card across editions. |
| Bezels | Preview a system border. Managed Libretro also offers a separate border and full-screen setting for each game file. See [full-screen play](#full-screen-play-and-bezels). |
| Overlays | Pick an installed RetroArch overlay. **Try as a bezel…** lets you preview a compatible single picture for direct play. Only **Use this frame** saves that preview. |
| Filters | Choose an installed RetroArch screen effect. **Included filters…** shows the TV filters that come with RetroVault. Supported systems also have TV picture controls. |
| Themes | Preview the menu colors and choose **Keep theme** to change the whole app. |
| Sounds | Pick a menu sound or **Off**, set the volume and choose **Save sound**. Game audio is separate. |

RetroArch can have a different overlay and filter for a file, a system and
the general default. Clearing one keeps the other. When a built-in RetroVault
set takes priority, Media Studio explains why the saved choice is not active.
Changing media leaves the player and game saves alone.

**Show before play** is optional. Check it once to open Media Studio after
choosing an edition, before the game starts. The game and file stay fixed.
Choose **Continue to play** to launch or **Cancel play** to return. Saved
changes stay in place either way. Uncheck the box to skip this step next time.

## Full-screen play and bezels

A bezel is the artwork around the game.

### Arcade and Neo Geo

**Media → Bezels → System Bezels** includes an Arcade cabinet and a Neo Geo
AES console. Both are on by default for supported game sets played through
RetroArch. They need no download or separate installation. Your own game or
system filter or overlay takes priority.

Choose **Preview full screen** to check the fit. For Arcade, **Preview a
vertical game** shows how a tall game fits. This changes the preview only.
The game keeps its original proportions and the controls stay below the screen.

To use your previous display settings, select **Off → Turn off bezel**.
To bring the border back, select **RetroVault Classic → Use system bezel**.
Each change applies to the selected system on the next launch.

### Managed Libretro

Every Managed Libretro system can use
a Skyline frame or your own picture. RetroVault Classic is included for NES,
SNES and Sega Genesis. The game keeps its own proportions, so some screens
will still have black bars.

1. For a system, open **Media → Bezels** and choose the system.
   For one game, open **Game info → Full screen and bezels…** from the
   Library or Playlists. If you see several files, choose the one you play.
2. **Start in full screen** saves immediately for the next launch. Clear it
   for windowed play. The checkbox leaves the current frame choice alone.
3. Choose a style. **Preview full screen** shows a 4:3 guide without
   starting a game. Use **F10** to compare with and without a frame.
   Click, press **Esc** or press **F11** to return.
4. Click **Use this frame** to keep it, or choose **No frame → Remove frame**
   to play without artwork. **Use console defaults** clears both display
   choices for just the selected file.

During play, **F11** switches between a window and full screen. **F10**
shows or hides the selected frame. Both changes last for the current
session. **F1** shows controls. [Saving and loading states](managed_libretro.md#saves)
still uses **F5–F8**.

Game choices follow the Library file. Two files with the same title can have
different frames. Versions inside a single `.7z` share the archive's display
choices and keep their own saves. Changing a frame never converts saves or
changes the emulator.

## Choose your look

Open **Media** on the left. Choose a collection in **Media Packs** or go straight
to the tab for the change you want. **Included** shows local packs. **Optional**
shows additional collections. You can search by system, creator or item name.

| Media tab | What you can do |
| --- | --- |
| Media Packs | Pick a console to see its included frame and TV filter. **Install** copies an item into the RetroArch folder. **Try in Bezels** previews a Classic frame for Managed Libretro. **Back to packs** returns to the collection. |
| Artwork | Pick a game to view covers, turn a 3D box or add pictures. Pick a system or all systems to change the picture on game cards. |
| Themes | Midnight, Lagoon, Afterglow and Ember change the menus and Library. **Keep theme** saves the colors. **Undo preview** or leave the tab to cancel. |
| Bezels | RetroVault Classic and the four Skyline styles are included. Skyline uses the theme colors around the game. You can mix any menu theme and frame. |
| Overlays | Browse installed RetroArch borders, organize local files or preview a compatible frame in **Bezels**. |
| Filters | Choose a screen effect from your RetroArch presets. Some TV filters need Mega Bezel. The included frames work separately. |
| Videos | Link local MP4 clips or choose videos from EmuMovies. A whole collection can be several gigabytes. |
| Sounds | Try a menu sound, adjust the volume or choose **Off**. Game audio stays the same. |
| Creators | Links to Orionsangel, Duimon and EmuMovies open in your browser. Read the pack description and terms before downloading. |

**Bezels** offers [Duimon](https://github.com/Duimon/Retroarch-Overlays)
frames for NES, SNES, Genesis, Master System, Game Gear and SG-1000.
Choose **Duimon · Day** to preview a downloaded console frame offline.
NES and SNES also offer night styles and alternate designs. If a picture is
missing, RetroVault shows its size before you choose **Download**.

For a downloaded border that belongs to just one game, select the game in
the Library and open **Media Studio → Bezels → Game bezel · Downloaded**.
Choose **Use this frame** to apply it. Previewing leaves the current frame,
full-screen setting and saves alone.

For your own frame, choose **My picture → Choose file…**. Pick a still PNG
with a transparent center, up to 24 MiB, or a simple `.cfg` referencing
one PNG in the same folder. You can also try an existing static overlay from
**Overlays → Try in Bezels**. Saving keeps a local copy of only the
picture. RetroArch handles its own shaders, touch controls and complex presets.

## Cover art and movie previews

### Browse the game catalog

Open **Game Library → Catalog**. You can look around before adding games or installing a player.
If the list is empty, choose **Get game catalog** once. Setup gets game names and cover
references. **Update list** refreshes the directory separately. Browsing local results
and viewing saved pictures work offline.

* Search by game name or pick a system. **Highlights** puts your matched games first.
  **In my Games** limits the results to the game files you have. **Show in Games**
  opens your own copy in the Library. **Catalog only** never starts a game.
  If a game has no exact listing, you'll still see it under **In my Games** with
  its own name and any local picture. A similar name cannot supply its cover.
* **Saved covers** shows pictures that are already on this computer. You can
  search that view by title or system while offline. **Cover listed** means
  a source lists a matching front. The image may still need to be saved.
* **Get cover** saves a single matching front. **Get page covers** fills the
  missing matches on the current page. **Auto covers** starts off. Turn it on
  if you want to get matching covers as they come into view. It stops when
  you leave the tab. A transfer can be cancelled, and finished pictures stay saved.
* A **title card** shows the game's name when there is no local image. A missing,
  ambiguous or incompatible match stays a title card. No other region, image
  type or substitute game is downloaded to fill it. An existing picture or
  manual choice takes precedence.
* **More than one possible match** means the source could not identify one
  original cover. RetroVault skips the download. It also skips a picture
  claimed by different games, or a second spelling of a game with saved art.
  Demo discs, magazine issues and bonus discs can appear in searches without
  being offered as game covers. A game you've given a picture keeps that choice
  even if the picture is on a disconnected drive.
  If a transfer fails, only the same image can be requested again. You can
  still choose a picture from your computer in **Game info → Artwork**.
* To play, add your game folder in **Games**. Managed Libretro needs a compatible
  installed core. Choosing **Play** automatically obtains a missing core from
  a verified source. Browsing and importing never start a core download.

Catalog information comes from the [LaunchBox Games Database](https://gamesdb.launchbox-app.com/),
[Libretro database](https://github.com/libretro/libretro-database),
[Libretro thumbnails](https://github.com/libretro-thumbnails/libretro-thumbnails),
[TIC-80 released games](https://tic80.com/play/games/top),
[MAME software lists](https://github.com/mamedev/mame/tree/master/hash),
[CHIP-8 game names](https://github.com/chip-8/chip-8-database) and
[additional title lists](../services/game_catalog/platform_names.json).
Counts describe the connected directories. A listed title does not guarantee a
published cover, a downloadable game or compatible emulation. A system with
no confirmed list stays visible and explains the gap.

Some systems run other software first. **Oberon RISC** lists a program that
runs inside Oberon. **RVVM** lists [Debian games for RISC-V](https://packages.debian.org/trixie/riscv64/games/)
for browsing, with no promise of emulator compatibility. **McSoftServe** is a
standalone simulator. It has no separate game library.

### Library artwork

1. Choose **Artwork…** beside **Add games…** or **Media → Library artwork…**.
   Select a game, a system or **Entire Library**. The count shows how many games you are about to check.
2. **Entire Library** and system searches get one front per game. An existing
   picture or a manual choice always wins. Other types such as a back or spine
   are available for an individual game only when you specifically choose them.
   Choosing these also keeps the same front. A cover saved before catalog setup
   can be reused offline when its source and image match the catalog.
3. Choose **Find missing** to fill empty cards. A single-front refresh skips
   existing artwork. You can close the dialog while the download continues.
   Return to see progress or cancel.

To fill gaps whenever you add a games folder or start RetroVault, turn on **Fill
missing artwork after imports and on startup**. To recheck missing covers,
select every week, 30 days or 90 days. Choose **Save preferences** to apply
these settings across the Library. Both options start off and only run inside
RetroVault. Automatic checks look for one front per game, even when old
preferences included extra types or regions. Local covers can display before
the scan finishes. Games become playable after the live scan checks their files.

The same choice covers every system you add later. A disc set gets one
picture for the title. Known arcade ZIP codes are matched to full game
names. For your own files, you can use folders such as `NeoGeo/Box Front`,
`SNES/Box Front` and `PlayStation/Box Front`. Within each folder use the
game filename without its extension, for example `mslug.png`. This keeps
same-name games on different systems separate.

If no safe match exists, you'll see a RetroVault title card. Hover over it
or open the artwork viewer to see why. If a picture is missing, unreadable
or differs from the provider's record, the other games still get checked. Automatic searches
leave that file alone for a day. **Find missing** can check it sooner.
RetroVault never tries a different edition in its place. If your preferred
style is **3D box image** and only a matching front was downloaded,
RetroVault uses that front to show a 3D box locally. No second download is needed.

**Community scans** uses the [public cover index](https://github.com/Denarmo/launchbox-covers)
for [LaunchBox Games Database](https://gamesdb.launchbox-app.com/) box scans, cartridges
and discs. [Libretro thumbnails](https://github.com/libretro-thumbnails/libretro-thumbnails)
supplies covers, logos, title screens and gameplay images. Availability varies by
game and system. Matching uses local filenames and Library metadata. Providers can
see which public lists and pictures you request. RetroVault never uploads game
files. Downloads are limited to 1 GiB per artwork pass. Completed pictures stay
available if you cancel, hit the limit or lose the connection.

### View both sides of a box

Open **Game info → Artwork…**. Choose **View in 3D**, then drag, press the arrow
keys or choose **Front**, **Spine** or **Back**. Open the visible scan flat and
use the mouse wheel or **+** and **−** to read small print. A missing side is
labeled. You can add it yourself without replacing the other sides.

**Use on Library card** remembers the selected picture or 3D view for that
game. **Use system setting** removes this choice. To set the Library fallback,
choose **Artwork… → Card picture** and **Save preferences**. **3D box**
uses your scans. **3D box image** shows a ready-made still picture.

### Bring your own pictures

Use **Add a local picture…** for a single image, including a manual page,
poster, arcade cabinet, full box scan or another alternative. Your original
stays in place. For a whole set, choose **Artwork settings** and use a folder
for each console. The default is `~/.local/share/retrovault/artwork` on Linux.
Downloaded and added pictures live inside `.retrovault` in that folder.

For `Moon Run (USA).nes`, add files like these under your artwork folder,
then choose **Refresh Library**.

| Picture | Example relative path |
| --- | --- |
| Standard | `NES/Box Front/Moon Run (USA).png` |
| Back | `NES/Box Back/Moon Run (USA).jpg` |
| Spine | `NES/Spine/Moon Run (USA).webp` |
| Other editions | `NES/Box Front/Moon Run (USA)-01.png`, `NES/Box Front/Moon Run (USA)-02.png` |
| Ready-made 3D | `NES/3D Boxes/Moon Run (USA).png` |

Still PNG, JPG, JPEG and WebP files work. Use pictures up to 16 MiB and
24 megapixels with neither edge over 8,192 pixels. If a title has no usable
cover, RetroVault draws a local illustration.

### Download media by system

1. Open **Media → Media Studio… → Download media…**. For one game, open
   **Bezels** or **Overlays** on its Media Studio page first. Leave **Only
   the selected game** checked and confirm the game file shown. Uncheck it
   to choose systems and get borders for all matching games on them.
2. Choose a source. Check systems on the left and the kinds of media you
   want on the right. **Select shown** follows the search. Clearing the
   search reveals any systems still checked. A label like **2 of 3** means
   that type is offered for two of your three systems. Hover to see which ones.
3. Check the summary and choose **Download**. Matching, unpacking and filing
   happen automatically. **Stop** keeps completed items. **Details** breaks
   down the results by system and kind of media.

| Source | What happens |
| --- | --- |
| Libretro | Adds front covers, logos, title screens or gameplay pictures to matching games. |
| LaunchBox | Adds the selected artwork, including 3D boxes, back covers, cartridges and arcade cabinets. The first request can include about 110 MB of public image listings. RetroVault reuses the checked list for seven days. |
| GitHub | Choose system borders by Duimon or game borders by The Bezel Project. Get **bezels** for Managed Libretro, **overlays** for RetroArch when installed, or both. Choose **RetroVault menus** for Catppuccin colors or ViRiX menu sounds. |
| EmuMovies | Choose **Sign in…** or start with **Download**. Sign in on the private site window and choose **Continue to Media Studio**. Confirm each pack on the site, or choose **Skip pack**. One session covers the queue. **End session** or closing the picker clears the private session. |

The border collections cover NES, SNES, Sega Genesis, Master System, Game
Gear and SG-1000. A system border works even before you import a game.
If you choose both formats, RetroVault gets the picture once and builds
the overlay settings on your computer. It also checks your local pictures
before fetching a missing border. Preview the result and save your choice
to change what you see during play.

Browsing the built-in lists works offline. These are supported collections,
not a live list of account benefits. EmuMovies controls membership, limits
and available files. Complete selections are skipped. A website pack for
missing items can include several GB of extras, including duplicates.
Only unique matches for the requested kinds are kept. The private copy is
cleared after processing. If the website offers several parts, you can also
[review individual files](#choose-files-from-emumovies).

Check **Pictures** or **Watch preview** on a game for its new media. Find
borders, colors and sounds under **Media**. Existing choices stay in place.
The downloader skips ambiguous matches and does not try a different source.
If you already have everything requested, no media transfer is needed.

### Get media

Open **Media → Media Packs** or **Media → Get media…**. Browsing the categories is offline. Buttons
marked **↗** open the creator's site in your browser. Check each pack's current
size and usage terms there. Accounts and payments stay with the provider.

| Category | Available choices |
| --- | --- |
| Artwork | Find individual images or open the EmuMovies 3D sets for [NES](https://emumovies.com/files/file/887-nintendo-entertainment-system-3d-boxes-pack-2265/), [SNES](https://emumovies.com/files/file/1579-super-nintendo-3d-boxes-pack-no-intro/) and [Genesis](https://emumovies.com/files/file/645-sega-genesis-boxes-3d-pack-1218/). **Open 3D folder…** opens the matching folder for your unpacked pictures. |
| Themes | Download the [Catppuccin palette](https://github.com/catppuccin/palette) for Frappé, Macchiato and Mocha. Preview the colors, then choose **Keep theme** to save them. |
| Bezels | Choose a game from [NES](https://github.com/thebezelproject/bezelproject-NES), [SNES](https://github.com/thebezelproject/bezelproject-SNES), [Genesis](https://github.com/thebezelproject/bezelproject-MegaDrive), [Master System](https://github.com/thebezelproject/bezelproject-MasterSystem), [Game Gear](https://github.com/thebezelproject/bezelproject-GameGear) or [SG-1000](https://github.com/thebezelproject/bezelproject-SG-1000). **Preview game bezel** opens an installed picture offline. **Get game bezel** looks for one matching picture from The Bezel Project. |
| Overlays | Browse [Orionsangel](https://forums.libretro.com/t/orionsangels-console-game-themed-bezels/10472), [Duimon](https://github.com/Duimon/Retroarch-Overlays) and [EmuMovies](https://emumovies.com/files/category/2363-bezels-overlays/). Managed Libretro accepts compatible static frames. Use RetroArch for multi-file effects. |
| Videos | Choose NES, SNES or Genesis to open its EmuMovies collection. The website supplies standard-quality clips. See [EmuMovies help](https://emumovies.com/faq/2-questions-about-the-ftp) for higher-quality access. |
| Sounds | Get four [ViRiX Dreamcore cues](https://github.com/libretro/retroarch-assets/blob/dd61d066d981ee34a7dc9ca56d98b78dcaa30855/sounds/Licence.txt) under [CC BY-NC 3.0 US](https://creativecommons.org/licenses/by-nc/3.0/us/). Select a sound and volume, choose **Listen**, then **Save sound**. **Off** silences page changes without changing game audio. |

### Choose files from EmuMovies

1. To review files by hand, choose an EmuMovies collection under **Media →
   Media Packs**, or open **Get media… → EmuMovies…**. For one game, start
   from its **Media Studio** and choose **EmuMovies…** at the bottom.
2. Choose what to add and check the destination. A **Theme video** is an
   animated game preview. To change the app colors, use **Media → Themes**.
3. Choose **Sign in & browse…**. Sign in directly on the provider’s site, then
   choose **Browse selected media**. Confirm the file you want. If the site
   needs your usual browser, choose **Use my browser ↗** and then **Choose
   local file…**. RetroVault does not ask for or store your password.
4. Review the files. **One system** shows only unique matches. Check the ones
   you want. Use **One game** to choose between several matches yourself.
   Select **Preview** to inspect a picture before keeping it.
5. Choose the action at the bottom to keep your selection. **Done** clears
   the temporary download. Files you picked from disk stay where they are.

| Selection | Where it goes |
| --- | --- |
| Artwork | The selected game’s album under **Artwork**. A pinned picture keeps its place. |
| Bezel | The selected NES or SNES game file or console in **Bezels**. Full-screen settings stay the same. |
| Screen overlay | The **EmuMovies** folder inside your configured RetroArch overlay folder. Select the border under **Overlays** to use it. |
| Gameplay or theme video | The game’s **Watch preview** action. Replacing a link keeps the previous file on disk. |

The private window uses WebKitGTK 4.1 on Linux. In this manual workflow
it lasts for one download. [Download media…](#download-media-by-system)
keeps the same sign-in for several packs.
ZIP, 7z and RAR reading uses the system libarchive. Single PNG, JPEG, WebP
and MP4 files also work. A download can be up to 4 GB. Select up to 2,500
items and 512 MB per batch. RetroVault skips scripts and third-party settings.
Overlays use a fresh local configuration for a single PNG. A cancelled import
keeps items already added. Check the count before closing the dialog.

### Watch a local clip

Under **Media → Videos**, link a folder for each console. RetroVault
looks for the cartridge filename first, then the Library title, with an
`.mp4` or `.MP4` extension. Keep clips at or below 128 MiB each. For a
different filename, choose **Game info → Movie options → Link one MP4…**.
Click **Watch preview** to play a clip. Unlinking leaves your files in place.
