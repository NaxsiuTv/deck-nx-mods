<p align="center"><img src="docs/banner.png" alt="DeckNxMods - DNXM neon logo" width="100%"></p>

# DeckNxMods

[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)

A full-screen [Nexus Mods](https://www.nexusmods.com) manager for the **Steam Deck** (SteamOS, Linux x86_64),
built to run in **Gaming Mode** as a non-Steam game. Dark graphite UI with a magenta accent, usable with the
built-in controls, any number of external pads, or the touch screen alone.

> **Disclaimer:** DeckNxMods is an unofficial, community-made open-source mod manager for SteamOS / Steam Deck and is
> not affiliated with or endorsed by Nexus Mods. "Nexus Mods" is a trademark of its owner. The app talks to the public
> Nexus Mods API with your own personal API key and identifies itself with the `Application-Name: DeckNxMods` and
> `Application-Version` headers; no key or token is shipped with the app.

## Features

- **Controls** - D-pad / left stick to move, **A** select, **B** back, **X / Y** context actions, **LB / RB** tabs,
  **MENU** options, **VIEW** launch the game. Every screen also works by touch: a big `<- Back` button in the
  top-left corner, 48 px+ buttons, finger-drag scrolling with momentum and a visible scrollbar on every long list.
- **Several controllers at once** - the built-in pad plus Xbox / PlayStation / generic pads over USB or
  Bluetooth, including pads connected while the app is running.
- **Crisp native-resolution rendering** - the window is drawn at its real size (1280x800 on the Deck;
  1920x1200 and others are scaled without blur; other aspect ratios are letterboxed).
- **Nexus Mods** - personal API key (stored locally in `~/.config/DeckNxMods/settings.json`, mode `600`),
  browse, search, trending, tracked mods, thumbnails, descriptions and file lists.
- **One-tap install** - on a mod page, a big magenta **Download & Install** button with a file / version
  selector right below it. `.zip` / `.7z` / `.rar` archives are unpacked into the game's mod folder; enabling and
  disabling never needs a re-download; removing restores any game file a mod had overwritten.
- **Variants** - archives with `fomod/ModuleConfig.xml` (steps, groups, conditions, descriptions, images) or
  several variant folders (for example outfit colours) show a picker before anything is extracted.
- **Existing mods** - mod folders are scanned at startup; mods added by hand or by other tools can be enabled,
  disabled and deleted.
- **Remove all mods** - Options > *Remove all mods...* turns every enabled mod off, deletes its files (files that are
  already gone are fine), restores game files it had replaced and updates the home counter without a restart.
- **Game actions** - **Launch game** (`steam://rungameid/<AppID>`), **Disable All** (Vanilla mode, reversible)
  and **Reset Game Modding** (with confirmation).
- **Game tabs** - three: **Browse** (search bar, a swipeable *Collections* carousel and the *Mods* grid; Trending is a
  sort option), **Manage** (My Mods, Load Order, Health, Updates) and **Downloads** (queue + archives).
- **Steam** - Steam libraries are detected automatically, including the SD card.
- **`nxm://` links** - the "Mod Manager Download" button on Nexus (Desktop Mode) hands the file to the running
  app (this is the way to install with a Free account).

### New in 0.5.13.6

- **Steam artwork heals itself after any update** - the new version installs its own library artwork on its first
  start (previously only the older, already running updater could do it). Shortcuts are matched whatever the
  capitalisation of their fields, and every step (appid, files replaced or removed) is written to the log.

### New in 0.5.13.5

- **Steam artwork now lands on the right shortcut** - the installer and the in-app updater read the shortcut's real
  `appid` from `shortcuts.vdf` (shortcuts added by hand or by older versions use a different one), and `install.sh`
  refreshes the library artwork on every install and update.

### New in 0.5.13.4

- **Respects Nexus rate limits** - requests pause (with a clear message) when the hourly or daily quota is used up or
  Nexus answers HTTP 429, and slow down when it is nearly gone. GraphQL requests handle 429 too.
- Small tidy-ups: English-only CLI/UI messages, README clean-up.

### New in 0.5.13.3

- **Witcher 3: "Mod Verification" fixes** - Install and Fix / Fix all hoist `content/` and `scripts/` that are buried
  inside `mods/modX/Mods/modX/...` or an archive subfolder up to `mods/modX/`, and remove empty or readme-only
  `mod*` stub folders. Health shows a red *Malformed mod folders* issue for them.
- **Less conflict noise** - `metadata.store` and `blob*.bundle` container files are no longer reported as conflicts.

### New in 0.5.13.2

- **Hero artwork** - the Steam library hero is now the synthwave Steam Deck artwork.
- **Home header** - the DECKNXMODS wordmark is truly centred at every window size (it now follows the UI scale like the
  buttons), on the same midline as Exit and Downloads.

### New in 0.5.13.1

- **Home header** - the DECKNXMODS wordmark is centred in the header, on the same centreline as Exit and Downloads, and
  larger. `Update vX.Y.Z` sits just left of Downloads and never touches the logo.
- **Artwork refreshes by itself** - Update & Restart now also replaces the Steam library artwork and the menu icon
  (from this version on; no need to re-run `install.sh`).

### New in 0.5.13

- **New neon artwork** - icon, window icon, Steam library art (cover, header, hero, logo) and the home-screen wordmark.
  Installing or updating replaces the old library artwork, also when Steam is left running.
- **Update button** - the home screen checks for a newer release at launch (silently, 6 s timeout) and shows
  `Update vX.Y.Z` in the header (reach it with Up from the first game row).
- **Witcher 3 folders** - wrapper folders (`<Name>-<ID>-<Ver>/`), `Mods/` casing and nested `mods/mods` are flattened
  by Fix / Fix all; tracked paths follow, so nothing is falsely reported missing. Fix messages say why 0 items changed.
- **Remove all mods** (Options) works on enabled mods in one step.

### New in 0.5.12

- **Remove all mods** (Options) works on enabled mods in one step and refreshes the home counter at once.
- **License is now GPLv3** (was MIT); a Trademark & Naming Notice protects the name and artwork.
- The Settings > About screen and this README carry a non-affiliation notice for Nexus Mods.

### New in 0.5.11

- **Fix all is safe** - re-sorting the load order renames mod files in two phases (no file can overwrite another), is
  journaled, and is rolled back completely if anything fails; a failure is shown as a message instead of crashing.
  An interrupted re-sort is finished or repaired automatically at startup and when you open Manage.
- **No more crashes from a broken screen** - errors while drawing or handling input are logged and shown as a toast.

### New in 0.5.10

- **Mod page** - the `Posts · Bugs · Logs · Stats` pill is reached with LB / RB (or the D-pad) and opened with A or a tap;
  Y toggles "Show old files" again. The home tiles count only mods installed on this device.

### New in 0.5.9

- **Editions bind to their profile** - e.g. The Witcher 3 GOTY now uses the built-in Witcher 3 profile (matched by
  AppID, Nexus domain or title).
- **Full mod browser for every Nexus game** - any detected or located game with a Nexus page opens Browse / Manage /
  Downloads, with the install folder derived from the engine (Unreal, REDengine, Unity/BepInEx, RE Engine) or a `mods`
  folder in the game root. The info screen is only for games with no Nexus match.
- **Cleaner home screen** - Steam apps without a Nexus page (e.g. Lossless Scaling) and live-service games (e.g.
  Warframe) are hidden by default. X > Hide from home screen, Settings > Hidden games > Restore and
  Settings > Show unlisted Steam apps control this.
- **Open Game Folder** moved into the X menu and is hidden in Gaming Mode.

### New in 0.5.8

- **Automatic game discovery** - every installed Steam game (internal storage and microSD, read from
  `libraryfolders.vdf` and the `appmanifest_*.acf` files; Proton, Steam Linux Runtime and Steamworks
  redistributables are skipped) appears on the home screen by itself.
- **Locate Game Folder** - replaces the 8-field custom game form and the catalog picker. Choose a folder and the name,
  Steam AppID and mod layout (Unreal `Content/Paks`, BepInEx, RE Engine, built-in profiles) are worked out for you.
- **Nexus Mods page** - `/v1/games.json` is cached for 7 days (`nexus_games_cache.json`) and every game is matched
  to its Nexus page. Games without a known mod layout get an info view with the Nexus link and an
  "Open Game Folder" shortcut.
- **SteamOS-style glyphs** - white, supersampled controller glyphs with dark cut-out letters, and footer pill text
  centred on its visible pixels.

### New in 0.5.7

- **Self-update fix** - the updater now finds the app folder inside the two-level release archive
  (`DeckNxMods-<ver>-steamos-x86_64/DeckNxMods/`), so the new version actually replaces the old one.
- **Settings are safe** - `settings.json.bak` is written before every save / update and used if the file is damaged.
- **Game recovery** - games with an `installed/<game>.json` registry are re-added on startup (and their library
  folder remembered) if they vanished from the home screen.

### New in 0.5.6

- **Settings > Updates & About** - version, update check, **Update & Restart** and the data folder moved out of
  Diagnostics. New **GitHub Token** field (Edit with Steam keyboard, Paste, Clear) for private release repositories;
  update checks and downloads send it as a Bearer token and fetch assets through the GitHub API.
- **One Settings button** - the duplicate header button on the home screen is gone (`Y` still opens Settings).
- **Load Order counter** - `Load Order (N in conflict)` counts only conflicts that are still unresolved.

### New in 0.5.5

- **Search by name that works** - `sana`, `sana the healing sign`, `killable guards` all find their mods. Punctuation and
  word order are ignored; the Nexus GraphQL name index, a wildcard filter and the description index are tried in turn,
  and if all of them come back empty or fail, several pages of the game's mods are scanned locally (every typed word
  must appear in the title or summary).
- **Browse headers are buttons** - **Collections >** and **Mods >** can be focused with the controller and tapped.
  Collections opens a full-screen multi-row grid (L2/R2 page, sort, search); Mods opens the mod grid without the
  carousel. `B` or `<` returns. While searching, an empty Collections section is hidden; with no results at all you get
  one message with **Clear search**.
- **Search dialog** - Steam keyboard, Paste, Clear and Done react on touch even while the on-screen keyboard is open and
  the controller gets the buttons back as soon as it closes.
- **Downloads: View Mod + History** - every queue row, archive and history entry has **View Mod** (also in the `Y`
  menu). A per-game **History** filter keeps a permanent log (date, mod, version, file ID, status); on first run it is
  filled from the installed-mod registry and the archives on disk.
- **Vortex-style conflict rules** - each conflicting pair gets a stored *loads after / loads before* rule; the Load
  Order is a stable topological sort of all rules, loops are detected (with a Reverse option). Only pairs that share
  files and have no applied rule appear in *Manage > Health*; resolved ones show a green lightning icon in My Mods
  (tap it to see or change the rules). **Suggest** follows Vortex: a mod that requires the other one or looks like a
  patch / fix / compat / addon / override loads after it, otherwise the newer install wins. **Fix all** applies every
  suggestion, re-sorts and shows a summary.
- **Steam launch option** - *Options > Copy Steam launch option (WINEDLLOVERRIDES)* for Stellar Blade and other Unreal /
  UE4SS games copies `WINEDLLOVERRIDES="dwmapi=n,b" %command%` (no `xinput1_3`, so controllers keep working).

### New in 0.5.4

- **In-app updates** - the app checks GitHub Releases (`releases/latest`) at start; when a newer version exists a
  discreet **Update vX.Y.Z** button appears on the home screen. In *Settings > Diagnostics*:
  **App updates > Check** and **Update & Restart**. It downloads `DeckNxMods-*-steamos-x86_64.tar.gz` and its `.sha256`,
  verifies the SHA-256 (a mismatch installs nothing), swaps the app folder `~/.local/share/DeckNxMods/app` atomically
  (with rollback) and restarts into the new version; unfinished downloads resume. Only available in the installed build.
- **Your data is never touched** - updates (and `install.sh`) replace only the app folder. `~/.config/DeckNxMods`
  (API key, GitHub token, settings, game profiles) and the installed-mod registry with mod profiles stay as they are.
  `install.sh` now keeps an existing API key without asking ("Existing API key preserved"); `--ask-key` asks again.

### New in 0.5.3

- **Choose Winner** - *Manage > Health*: press A on a conflict card, pick the mod that should win. In games with a load
  order it is moved after (or, for Witcher 3, before) the other conflicting mods; games without one disable the rest.
- **Fast scrolling** - L2 / R2 scroll a page in My Mods, Load Order, Downloads, menus, the file browser and the Browse
  grid / carousel; the right stick scrolls smoothly (also by touch-like drag). LB / RB still switch tabs.

### New in 0.5.2

- **NXM handler** - the installer registers a `decknxmods.desktop` entry (`Exec=... --nxm %u`,
  `MimeType=x-scheme-handler/nxm;`) and sets it as the default handler, so **Mod Manager Download** in your
  browser (Desktop Mode) queues the file in DeckNxMods. *Settings > Register NXM handler* repeats this at any time and
  shows whether it is registered; from a terminal: `DeckNxMods --register-nxm`, or `DeckNxMods --nxm "nxm://..."`
  to queue a link by hand.
- **Backup / Restore** - *Settings > Export Backup* writes `~/Downloads/DeckNxMods-backup-YYYY-MM-DD.zip` with the
  settings, game profiles, mod profiles and the installed-mod registry; you choose whether your API key (and GitHub
  token) is included. *Import Backup* restores a zip through the file browser and can keep your current API key. Mod
  files and archives are not part of a backup, so restoring is meant for the same device.

### New in 0.5.1

- **Mod Profiles** - *Manage > My Mods > Profiles* (or Options): save the current enabled / disabled mods and their load
  order under a name (Default, Performance, Full Pack...), switch with one tap, update or delete profiles.
- **Install from file** - a button in *Downloads*: a touch / controller file browser (starts in `~/Downloads`, folders,
  `.zip` / `.7z` / `.rar` only, Y shows all files). The archive uses the normal installer, FOMOD wizard included.
- **Engine detection** - for installed games the folder is inspected: Unreal (`<Project>/Content/Paks/~mods`, a
  `LogicMods` folder is reported in *Show paths*), Unity (`BepInEx/plugins`) and RE Engine (`natives/STM`). It only
  replaces a guessed mods folder that does not exist yet; a working setup is never changed.
- **Export mod list** - *My Mods > Export mod list* writes `~/Downloads/<game>_modlist.txt` (order, Enabled / Disabled,
  version, Nexus ID and link) for crash reports or sharing.

### New in 0.5.0

- **Browse** - one page: a search bar, a horizontal *Collections* carousel (swipe it, or LEFT/RIGHT) and the *Mods*
  grid below. The search bar also opens a mod by **ID** (`1496`), by **link** (a nexusmods.com mod or collection URL) or
  by a collection **code** (`cdj7fh`). Tracked is gone; Trending is a sort option.
- **Manage** - My Mods, Load Order, Health and Updates in one area. **Load Order** flags every mod that shares files
  with another one (`!` badge, highlighted row, who wins and with whom it conflicts), has *Enable/Disable* on each
  row and a *Show only conflicting mods* filter. **Fix all** in Health explains what it cannot repair itself.
- **Downloads** - the live queue and the archives in one list. Finished installs vanish by themselves after a few
  seconds, *Clear finished* is instant. Tick several archives to delete or install them, or *Delete all*. Unfinished
  downloads are saved when you exit and continue at the next start; installs that are running are allowed to finish.
- **Text input** - a *Clear* button in every text field and next to *Paste* for the API key, and holding Backspace
  repeats. `install.sh` now shows the pasted key (trimmed, first/last 4 characters and its length).
- **Options menu** and scrolling - scrolls with the wheel, touch, D-pad / stick and keyboard; no duplicates of the
  Launch / Disable All buttons.
- **Mod page** - a thumbnail strip under the picture (active one framed), `1/N` counter, and **Posts** next to **Bugs**
  (Nexus does not publish a mod's posts or bugs through its public API, so those tabs open the Nexus page, together
  with Files, Images, Videos, Stats and Logs).
- **Catalog** - added Bayonetta, NieR: Automata, Lies of P, Black Myth: Wukong and Monster Hunter Rise; **Add a game**
  now offers the catalog first, and a custom game only needs a name.

### New in 0.4.0

- **Nexus Collections** - a **Collections** tab in every game (browse, search, sort) plus the search bar to open a
  collection from a `nexusmods.com/.../collections/<slug>` link or just its slug (for example `cdj7fh`). The
  collection page shows name, author, number of mods, total size, description and every mod in it.
  **Install Collection** (magenta) reads the revision manifest (`collection.json`: modId, fileId, version and the
  saved FOMOD choices), then queues every mod through the normal download queue, so *Parallel downloads*,
  *Download-ahead* and *Disk Safety* all apply. Optional mods are offered separately. With a **Free** account
  (no direct downloads) the page lists the archives and a **Get** button opens each mod's "Mod Manager Download"
  (`nxm://`); the file is installed and added to the collection automatically.
- **Collections in My Mods** - installed collections appear as one expandable card (installed / enabled counters,
  **Enable all / Disable all**, **Uninstall**). Their mods are skipped by the single-mod update check.
- **Mod details** - picture gallery (swipe, arrows, tap for full screen), *Last updated*, *Created by* and
  *Uploaded by* above the description, and a **Bugs** tab. Collections show their real bug reports (title, status
  Open / Fixed / Not a bug, revision, replies, last activity, tap to read).
- **Steam's native keyboard** - tapping a text field in Gaming Mode opens Steam's on-screen keyboard
  (`steam://open/keyboard`); the characters arrive as normal text events. In Desktop Mode, just type.
- **Game catalog** - Resident Evil 4 (2023), Cyberpunk 2077, Baldur's Gate 3, Skyrim Special Edition, Fallout 4,
  Starfield, Hogwarts Legacy, Elden Ring, Red Dead Redemption 2, Stardew Valley, Monster Hunter: World, Palworld,
  Sekiro, Final Fantasy VII Remake and Clair Obscur: Expedition 33. A game appears on the home screen by itself as
  soon as Steam reports it installed (`appmanifest_*.acf`, including SD cards); *Settings > Show every supported
  game* lists all of them.

### Settings

Two-column layout: categories on the left, options with short descriptions on the right.

| Category | Options |
|---|---|
| Account & API | API key (type, paste from clipboard, load from file), account status (Premium / Free), adult (NSFW) filter: hide / follow Nexus profile / show |
| Downloads & Storage | Parallel downloads, Download-ahead buffer, Unpack ahead, Bandwidth limit, Disk Safety, keep archives |
| Content & Display | Mod language, touch scroll speed, controller hints |
| Diagnostics | Report a problem (anonymised logs exported to `~/Downloads`), Steam libraries, extra library, add to Steam, version |

### Load order

- **Stellar Blade** - Unreal loads `.pak` files alphabetically and later files win. DeckNxMods prefixes mod
  folders / files with `001_`, `002_`, ... to match the list (lower in the list = loads later = wins).
- **The Witcher 3** - priorities are written to `mods.settings` in the Proton prefix
  (`compatdata/292030/pfx/.../Documents/The Witcher 3/`, created after the first launch). Higher in the list =
  lower priority number = wins (community convention).
- Custom games: set `load_order` in the profile (`pak_prefix`, `witcher3` or empty).

### Built-in games

Stellar Blade and The Witcher 3 are always listed. The rest of the catalog (`decknxmods/data/catalog.json`) shows
up when the game is installed:

| Game | Steam AppID | Nexus domain | Mods folder |
|---|---|---|---|
| Stellar Blade | 3489700 | `stellarblade` | `SB/Content/Paks/~mods` |
| The Witcher 3: Wild Hunt | 292030 | `witcher3` | `mods` |
| Resident Evil 4 (2023) | 2050650 | `residentevil42023` | `natives` (+ `reframework`) |
| Cyberpunk 2077 | 1091500 | `cyberpunk2077` | `archive/pc/mod` |
| Baldur's Gate 3 | 1086940 | `baldursgate3` | `Mods` in the Proton prefix (after the first launch) |
| Skyrim Special Edition | 489830 | `skyrimspecialedition` | `Data` |
| Fallout 4 | 377160 | `fallout4` | `Data` |
| Starfield | 1716740 | `starfield` | `Data` |
| Hogwarts Legacy | 990080 | `hogwartslegacy` | `Phoenix/Content/Paks/~mods` |
| Elden Ring | 1245620 | `eldenring` | `Game/mods` |
| Red Dead Redemption 2 | 1174180 | `reddeadredemption2` | `lml` |
| Stardew Valley | 413150 | `stardewvalley` | `Mods` |
| Monster Hunter: World | 582010 | `monsterhunterworld` | `nativePC` |
| Palworld | 1623730 | `palworld` | `Pal/Content/Paks/~mods` |
| Sekiro: Shadows Die Twice | 814380 | `sekiro` | `mods` |
| Final Fantasy VII Remake | 1462040 | `finalfantasy7remake` | `End/Content/Paks/~mods` |
| Clair Obscur: Expedition 33 | 1903340 | `clairobscurexpedition33` | `Sandfall/Content/Paks/~mods` |

Folders that also contain base-game files (`Data`, `nativePC`) are marked `shared_mod_dir`: DeckNxMods never scans
or wipes them. Mod loaders (SMAPI, REFramework, Mod Engine, script extenders, ...) are not installed for you.

## Installing on a Steam Deck

1. Switch to **Desktop Mode**.
2. Download `DeckNxMods-<version>-steamos-x86_64.tar.gz` from **Releases** and extract it.
3. Double-click **"Install DeckNxMods.desktop"** (or run `./install.sh` in a terminal). The installer copies the
   app to `~/.local/share/DeckNxMods/app`, adds a menu entry, registers `nxm://` and - after closing Steam for a
   moment - adds **DeckNxMods to your Steam library** with artwork. The shortcut's launch options are
   `DECKNXMODS_SIZE=1280x800 %command%`, so it renders at the Deck's native resolution.
4. While installing, the terminal asks you to **paste your Nexus Mods API key** (the text is hidden). Press Enter to
   keep the key that is already saved or to skip. The key goes straight to `~/.config/DeckNxMods/settings.json`
   and the rest of your settings are left untouched.
5. Return to **Gaming Mode** - DeckNxMods is in your library under *Non-Steam Games*.

Options: `./install.sh --no-steam` (no Steam shortcut), `./install.sh --yes` (no questions; set
`DECKNXMODS_API_KEY` in the environment to provide the key). Uninstall: `./uninstall.sh` (`--purge` also removes
settings and the mod store).

## API key

Copy the *Personal API Key* from <https://next.nexusmods.com/settings/api-keys>. In the app: **Settings >
Account & API**. Paste it with the **Paste** button, type it with the on-screen keyboard, use Steam's keyboard
(**Steam + X**), or save it in `~/nexus_apikey.txt` and use **Load**.

> Direct in-app downloads need **Premium**; with a Free account use "Mod Manager Download" on the mod page
> (see above). Browsing and searching work without a key.

## Adding games

Installed Steam games (internal storage and SD card) appear by themselves. For anything else use the **Add a game**
tile (**Locate Game Folder**); **X** on a game opens its options. Profiles can also be written by hand in
`~/.config/DeckNxMods/games.json`:

```json
{
  "games": [
    {
      "id": "cyberpunk2077",
      "name": "Cyberpunk 2077",
      "steam_appid": "1091500",
      "nexus_domain": "cyberpunk2077",
      "mod_path": "archive/pc/mod",
      "install_mode": "root",
      "game_root_markers": ["archive", "bin", "r6", "red4ext", "engine", "mods"],
      "strip_prefixes": [],
      "wrap_markers": [],
      "game_path": ""
    }
  ]
}
```

| Field | Meaning |
|---|---|
| `mod_path` | mods folder relative to the game directory |
| `install_mode` | `subfolder` - every mod in its own `mod_path/<mod>/` folder (Unreal `.pak`), `root` - keep the archive layout |
| `game_root_markers` | if the archive contains these folders (for example `bin`, `SB`), files are placed relative to the game directory |
| `strip_prefixes` | wrapper folders to drop (for example `~mods`) |
| `wrap_markers` | in `root` mode: a folder (for example `content`) that must exist inside the mod folder - it is created if missing |
| `load_order` | `pak_prefix`, `witcher3` or empty - how load order is applied |
| `game_path` | manual game path (empty = detect through Steam) |
| `shared_mod_dir` | `true` if the mods folder also holds base-game files (it is then never scanned or wiped) |
| `prefix_root` | mods live in the Proton prefix, path relative to `drive_c` (for example Baldur's Gate 3) |

An entry with the same `id` as a built-in profile overrides it.

## Where data lives

| Path | Contents |
|---|---|
| `~/.config/DeckNxMods/settings.json` | settings and API key |
| `~/.config/DeckNxMods/games.json` | your game profiles |
| `~/.local/share/DeckNxMods/downloads/` | downloaded archives |
| `~/.local/share/DeckNxMods/staging/` | copies of installed mods (for enable / disable) |
| `~/.local/share/DeckNxMods/installed/` | registry of installed mods (order, Vanilla mode) |
| `~/.local/share/DeckNxMods/logs/` | application log (API key, account name and home path are redacted in reports) |

## Building

GitHub Actions (`.github/workflows/build.yml`) builds a PyInstaller package on Ubuntu 22.04 (glibc-compatible
with SteamOS) on every push, bundles a static 7-Zip (`7zzs`) and the Noto Sans font, runs the tests and
`--selftest`, tests the installer and publishes an artifact. A `v*` tag creates a Release.

Locally:

```bash
pip install -r requirements.txt pytest
python -m pytest tests
python -m decknxmods --windowed
```

Set `DECKNXMODS_SIZE=1920x1200` to try another resolution. Keyboard in development mode: arrows, Enter (A),
Esc (B), F3 (X), F4 (Y), PgUp / PgDn (LB / RB), F10 (MENU), F9 (VIEW).

## Limitations

- FOMOD: steps, groups, flags, file dependencies and conditional installs are supported; installer scripts
  (C# / `.dll`) are ignored.
- Update checks for DeckNxMods itself need access to the release repository; for a **private** repository put a
  read-only token in **Settings > Updates & About > GitHub Token**. **Update & Restart** downloads, verifies
  (SHA-256) and installs the new release in place.
- Conflicts are detected by file path; the contents of `.pak` files are not compared.
- The public Nexus API has no per-mod picture list or bug reports. The gallery shows the mod's main picture plus
  the screenshots embedded in its description, and a mod's **Bugs** tab links to the bug list on nexusmods.com.
  Collection bug reports are real in-app data. The collection manifest (FOMOD choices) needs an API key; without it
  the defaults are used.

## Support the project

DeckNxMods is free and always will be. If it saved you time and you would like to chip in, voluntary support is
welcome but never expected.

Please also support the mod authors on [Nexus Mods](https://www.nexusmods.com) - endorse the mods you use.

## License

DeckNxMods is free software under the **GNU General Public License v3.0** (see [LICENSE](LICENSE)): you may use,
study, modify and redistribute it, and any distributed modification must stay under the GPLv3 with its source
available. The bundled 7-Zip is under GNU LGPL + the unRAR restriction (`bin/7zip-License.txt`).
The Noto Sans font is under the SIL Open Font License.

## Trademark & Naming Notice

The source code is licensed under the GPLv3, but the name **"DeckNxMods"** and the official app artwork and icons
are not part of that license: they are reserved for official releases from this repository. If you publish a fork or
a modified build, give it a distinct name and its own icon, and do not present it as the official DeckNxMods.
DeckNxMods is unofficial and not affiliated with or endorsed by Nexus Mods.
