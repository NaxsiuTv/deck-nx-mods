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
- **Free accounts** - **Download from Mod Page** opens the mod's Files tab in a full browser (also from Gaming Mode);
  "Mod Manager Download" there is handed to the running app (`nxm://`), and a Manual Download in `~/Downloads` is
  picked up and offered for installation. *Settings > Downloads & Storage > After browser download* decides whether the
  browser is then closed, left in the background (and the app brought back) or left alone.
- **`nxm://` links** - "Mod Manager Download" on Nexus hands the file to the already running app and installs it.
- **Error reports** - **Report Error to GitHub** (on an error toast and in *Settings > Diagnostics*) copies a cleaned
  report (no API key, account name, home folder or Steam ID) to the clipboard and opens a pre-filled GitHub issue.

## Installing on a Steam Deck

1. Switch to **Desktop Mode**.
2. Download `DeckNxMods-<version>-steamos-x86_64.tar.gz` from **Releases** and extract it.
3. Double-click **"Install DeckNxMods.desktop"** (or run `./install.sh` in a terminal). The installer copies the
   app to `~/.local/share/DeckNxMods/app`, adds a menu entry, registers `nxm://` and - after restarting Steam
   automatically (5 second countdown, Ctrl+C skips) - adds **DeckNxMods to your Steam library** with artwork. The shortcut's launch options are
   `DECKNXMODS_SIZE=1280x800 %command%`, so it renders at the Deck's native resolution.
4. While installing, the terminal asks you to **paste your Nexus Mods API key** (the text is hidden). Press Enter to
   keep the key that is already saved or to skip. The key goes straight to `~/.config/DeckNxMods/settings.json`
   and the rest of your settings are left untouched.
5. Return to **Gaming Mode** - DeckNxMods is in your library under *Non-Steam Games*.

Options: `./install.sh --no-steam` (no Steam shortcut), `./install.sh --yes` (no questions; set
`DECKNXMODS_API_KEY` in the environment to provide the key). Uninstall: `./uninstall.sh` (`--purge` also removes
settings and the mod store).

## Settings

Two-column layout: categories on the left, options with short descriptions on the right.

| Category | Options |
|---|---|
| Account & API | API key (type, paste from clipboard, load from file), account status (Premium / Free), adult (NSFW) filter: hide / follow Nexus profile / show |
| Downloads & Storage | Parallel downloads, Download-ahead buffer, Unpack ahead, Bandwidth limit, Disk Safety, keep archives |
| Content & Display | Mod language, touch scroll speed, controller hints |
| Diagnostics | Report a problem (anonymised logs exported to `~/Downloads`), Steam libraries, extra library, add to Steam, version |

## Load order

- **Stellar Blade** - Unreal loads `.pak` files alphabetically and later files win. DeckNxMods prefixes mod
  folders / files with `001_`, `002_`, ... to match the list (lower in the list = loads later = wins).
- **The Witcher 3** - priorities are written to `mods.settings` in the Proton prefix
  (`compatdata/292030/pfx/.../Documents/The Witcher 3/`, created after the first launch). Higher in the list =
  lower priority number = wins (community convention).
- Custom games: set `load_order` in the profile (`pak_prefix`, `witcher3` or empty).

## Built-in games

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

## API key

Copy the *Personal API Key* from <https://next.nexusmods.com/settings/api-keys> - it is the section at the **very
bottom of that page** (scroll all the way down). The installer opens that page for you. In the app: **Settings >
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
- **Update & Restart** downloads the new release from GitHub, verifies its SHA-256 and installs it in place.
- Conflicts are detected by file path; the contents of `.pak` files are not compared.
- The public Nexus API has no per-mod picture list or bug reports. The gallery shows the mod's main picture plus
  the screenshots embedded in its description, and a mod's **Bugs** tab links to the bug list on nexusmods.com.
  Collection bug reports are real in-app data. The collection manifest (FOMOD choices) needs an API key; without it
  the defaults are used.

## Changelog

See [CHANGELOG.md](CHANGELOG.md) for the full history of changes, or the
[Releases](https://github.com/NaxsiuTv/deck-nx-mods/releases) page for the latest version.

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
