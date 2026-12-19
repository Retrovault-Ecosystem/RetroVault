# RetroVault desktop guide

## Find your way around

Choose a section on the left, then use the tabs just above your games or tools.
**How do I…?** stays in the middle of the top bar. Press **F1** to get help
for the current view.

| Section | Open | What you can do |
| --- | --- | --- |
| My Games | **Game Library** | Browse **Games**, explore **Systems** or organize **Playlists**. Your game search stays in place while you switch tabs. |
| Game Visuals | **Media** | Browse **Media Packs**, preview styles or change one kind of media at a time. |
| Configuration | **Settings** | Jump to a setting or open **RetroArch Cores** to see which plug-ins can play your games. |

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
| A core is needed for RetroArch | A core is the plug-in that runs a particular console. Install that core in RetroArch or choose your existing **Core directory**. If several copies match, select a folder containing one matching copy. |
| Check core support | Open **RetroArch Cores** to review compatible systems. A catalog entry alone does not mean the core is installed. |
| Managed Libretro needs attention | Open **Settings → Managed Libretro → Check availability**. Managed NES and SNES use separately verified local cores. Follow the [core setup guide](managed_libretro.md) if one is missing. |
| Snes9x needed | If you chose standalone Snes9x, check its application path in SNES settings. |

After a repair, choose **Settings → Managed Libretro → Check availability** to refresh the checks.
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
   choices and discards previews. **Get media…** offers [optional extras](#get-media).

| Section | What you can change |
| --- | --- |
| Pictures | For one game, pick a picture or a 3D box for the Library card. **Use system setting** undoes that choice. For a system or all systems, pick a preferred view and choose **Save card style**. Individual choices win, then the system style, then the Library style. |
| Videos | **Choose video…** links one MP4 to the game. **Choose folder…** links clips to one system. **Use system folder** removes the individual link and leaves the video on disk. Pictures and videos follow the Library card across editions. |
| Bezels | For Managed Libretro on NES or SNES, choose a full-screen setting and a border for a file or its console. See [full-screen play](#full-screen-play-and-bezels). |
| Overlays | Pick an installed RetroArch overlay. **Try as a bezel…** lets you preview a compatible single picture on NES or SNES. Only **Use this frame** saves that preview. |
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

A bezel is the artwork around the game. Managed Libretro supports it for
**NES and SNES**. The game keeps its own proportions, so some screens will
still have black bars.

1. For a console, open **Media → Bezels** and choose NES or SNES.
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
| Media Packs | Pick a console to see its included frame and TV filter. **Install** copies an item into the RetroArch folder. **Try in Bezels** previews an NES or SNES frame for Managed Libretro. **Back to packs** returns to the collection. |
| Artwork | Pick a game to view covers, turn a 3D box or add pictures. Pick a system or all systems to change the picture on game cards. |
| Themes | Midnight, Lagoon, Afterglow and Ember change the menus and Library. **Keep theme** saves the colors. **Undo preview** or leave the tab to cancel. |
| Bezels | RetroVault Classic and the four Skyline styles are included. Skyline uses the theme colors around the game. You can mix any menu theme and frame. |
| Overlays | Browse installed RetroArch borders, organize local files or preview a compatible frame in **Bezels**. |
| Filters | Choose a screen effect from your RetroArch presets. Some TV filters need Mega Bezel. The included frames work separately. |
| Videos | Link local MP4 clips or choose videos from EmuMovies. A whole collection can be several gigabytes. |
| Sounds | Try a menu sound, adjust the volume or choose **Off**. Game audio stays the same. |
| Creators | Links to Orionsangel, Duimon and EmuMovies open in your browser. Read the pack description and terms before downloading. |

**Bezels** offers six [Duimon](https://github.com/Duimon/Retroarch-Overlays)
frames each for NES and SNES, including day and night styles. Select one to
see its size. Choose **Download** to preview it and **Use this frame** to keep
it. RetroVault checks the picture against the expected file.

For your own frame, choose **My picture → Choose file…**. Pick a still PNG
with a transparent center, up to 24 MiB, or a simple `.cfg` referencing
one PNG in the same folder. You can also try an existing static overlay from
**Overlays → Try in Bezels**. Saving keeps a local copy of only the
picture. RetroArch handles its own shaders, touch controls and complex presets.

## Cover art and movie previews

### Library artwork

1. Choose **Artwork…** beside **Add games…** or **Media → Library artwork…**.
   Select a game, a system or **Entire Library**. The count shows how many games you are about to check.
2. Pick the types of pictures you want. Start with **Front cover**, use **3D box set**
   for front, back and spine, or **Select all** for all nine online types.
   **Include alternate regions** also gets other available editions.
3. Choose **Find missing** to fill gaps or **Refresh artwork** to check for updated
   copies. Refresh keeps personal images and pinned card choices. You can close the
   dialog while the download continues. Return to see progress or cancel.

To fill gaps whenever you add a games folder or start RetroVault, turn on **Fill
missing artwork after imports and on startup**. To check saved downloads for
newer versions, separately select every week, 30 days or 90 days. Choose **Save
preferences** to apply these settings across the Library. Both options start off
and only run inside RetroVault. Local covers can display before the scan finishes.
Games become playable after the live scan checks their files.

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

### Get media

Open **Media → Media Packs** or **Media → Get media…**. Browsing the categories is offline. Buttons
marked **↗** open the creator's site in your browser. Check each pack's current
size and usage terms there. Accounts and payments stay with the provider.

| Category | Available choices |
| --- | --- |
| Artwork | Find individual images or open the EmuMovies 3D sets for [NES](https://emumovies.com/files/file/887-nintendo-entertainment-system-3d-boxes-pack-2265/), [SNES](https://emumovies.com/files/file/1579-super-nintendo-3d-boxes-pack-no-intro/) and [Genesis](https://emumovies.com/files/file/645-sega-genesis-boxes-3d-pack-1218/). **Open 3D folder…** opens the matching folder for your unpacked pictures. |
| Themes | Download the [Catppuccin palette](https://github.com/catppuccin/palette) for Frappé, Macchiato and Mocha. Preview the colors, then choose **Keep theme** to save them. |
| Bezels | Choose an [NES](https://github.com/thebezelproject/bezelproject-NES) or [SNES](https://github.com/thebezelproject/bezelproject-SNES) game for one matching frame from The Bezel Project. Check the preview before applying it to that game file. |
| Overlays | Browse [Orionsangel](https://forums.libretro.com/t/orionsangels-console-game-themed-bezels/10472), [Duimon](https://github.com/Duimon/Retroarch-Overlays) and [EmuMovies](https://emumovies.com/files/category/2363-bezels-overlays/). Managed Libretro accepts compatible static frames. Use RetroArch for multi-file effects. |
| Videos | Choose NES, SNES or Genesis to open its EmuMovies collection. The website supplies standard-quality clips. See [EmuMovies help](https://emumovies.com/faq/2-questions-about-the-ftp) for higher-quality access. |
| Sounds | Get four [ViRiX Dreamcore cues](https://github.com/libretro/retroarch-assets/blob/dd61d066d981ee34a7dc9ca56d98b78dcaa30855/sounds/Licence.txt) under [CC BY-NC 3.0 US](https://creativecommons.org/licenses/by-nc/3.0/us/). Select a sound and volume, choose **Listen**, then **Save sound**. **Off** silences page changes without changing game audio. |

### Choose files from EmuMovies

1. Choose an EmuMovies collection under **Media → Media Packs**, or open
   **Get media… → EmuMovies…**. For one game, start from its **Media Studio**.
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

The private window uses WebKitGTK 4.1 on Linux and lasts for one download.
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
