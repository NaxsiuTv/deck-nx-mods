# Changelog

All notable changes to DeckNxMods, newest first. Download releases from the
[Releases](https://github.com/NaxsiuTv/deck-nx-mods/releases) page.

## New in 0.5.13.13

- **Clear message after an update in Gaming Mode** - Steam cannot track a process the app starts itself, so after
  *Update & Restart* DeckNxMods now shows "Update installed! DeckNxMods will now close - please launch it again from
  Steam." with a 3 second countdown and a *Close App* button (A), then exits on purpose. On the desktop the app still
  restarts itself.
- **No pile of old tabs in Firefox** - before DeckNxMods starts a fresh Firefox it deletes the session-restore files
  (`sessionstore.jsonlz4`, `sessionstore-backups/recovery.*`) of the Flatpak and system profiles, so the page you asked
  for is the only tab. Cookies and the Nexus Mods login are untouched, and a Firefox that is already running is never
  touched.
- **Collections refresh themselves** - a mod finishing its download / install in the background, or coming back to the
  collection after a browser download, flips it to *Installed* at once. New *Refresh* button (and the View button) for
  a manual refresh.

## New in 0.5.13.12

- **Collections use the full browser too** - *Get* on a collection mod (Free account) no longer opens Steam's overlay
  browser (which fails on downloads). It uses the same external browser, the same "Waiting for Browser Download"
  screen and the same return-to-the-collection as a mod page.
- **One tap, one browser window** - opening the same page again within 5 seconds (touch + controller firing together)
  is ignored; the browser is only raised.
- **"Close browser" works on both paths** - when the `nxm://` link arrives through the hand-off queue and when a file
  shows up in `~/Downloads`. A desktop notification (`notify-send "DeckNxMods" "Download started: <mod>"`) goes out
  first, then the browser DeckNxMods started is closed (polite close, then `flatpak kill` / SIGTERM / SIGKILL) and
  the app comes back to the front. A browser that survived a failed close, or an app restart, is still recognised as
  ours; one you opened yourself is never touched.
- **Controls legend on the waiting screen** - Scroll page: Right Joystick (Up/Down) or Right Trackpad; Click / Select:
  tap the screen or press R2; Download: Mod Manager Download (or Manual Download) -> Slow Download.
- **Covers for new releases** - a game without Steam library art (e.g. *Resident Evil Requiem*) or whose header is not on
  the classic CDN path gets its official cover from the public Steam Store (search by name, `appdetails` header,
  `library_600x900.jpg` / capsule), saved in the app cache and reused.

## New in 0.5.13.11

- **Real finger scrolling in Gaming Mode** - under Gamescope, X11 / XWayland windows only get emulated mouse clicks.
  When a Wayland session (or `gamescope`) is detected the browser is started natively on Wayland: Firefox with
  `MOZ_ENABLE_WAYLAND=1` and `MOZ_USE_XINPUT2=1` (Flatpak `--env=` and process environment) plus `--new-window` (no
  extra empty tab next to the mod page); Chrome / Brave / Edge / Chromium with `--ozone-platform=wayland`,
  `--enable-features=UseOzonePlatform` and `--touch-events=enabled`.
- **"Close browser" no longer hangs on "Close 2 tabs?"** - after the polite window close DeckNxMods waits at most
  1.5 s; if the browser it started is still running it is ended (`flatpak kill`, or SIGTERM then SIGKILL) and the
  DeckNxMods window gets the focus back. A browser that was already open before is still never touched (checked by
  window *and* process, so native Wayland windows count too).
- **Back to the collection after a Free download** - a mod page opened from a collection returns to the collection
  list once the download is caught (short "Download started" toast), so the next mod is one tap away. Mods opened
  elsewhere still land on the Downloads tab.
- **Update check without the GitHub API limit** - the latest version is read from the redirect of
  `github.com/<repo>/releases/latest` (HEAD, then GET) and the package / `.sha256` URLs are built from the tag, so
  *"GitHub rejected the request (rate limit)"* is gone. `api.github.com` is only a fallback and uses `ETag` /
  `If-None-Match`.
- **Clearer error report** - the button is now *Report Error (Save Log & GitHub)* and the message says the cleaned
  report is already saved in `~/Downloads/DeckNxMods-error-report.txt` and copied to the clipboard: no GitHub account
  needed, just send the file.

## New in 0.5.13.10

- **New setting: Settings > Downloads & Storage > After browser download** - what happens once DeckNxMods catches the
  download of a mod you opened from the app (the `nxm://` link or a finished file in `~/Downloads`):
  - **Close browser** (default) - closes the browser DeckNxMods started (never one that was already open) and brings
    DeckNxMods back to the front;
  - **Switch to app** - keeps the browser in the background and brings DeckNxMods to the front;
  - **Stay in browser** - changes nothing, handy when downloading several mods at once.

## New in 0.5.13.9

- **Touch works in the Gaming Mode browser** - Firefox is started with `MOZ_USE_XINPUT2=1` (Flatpak and system
  binary) and Chrome / Brave / Edge with `--touch-events=enabled`, so a finger scrolls the page instead of acting as a
  mouse pointer.
- **The browser comes to the front** - after opening a page DeckNxMods raises the browser window (xdotool, wmctrl or a
  built-in X11 request), even when the browser was already running in the background.
- **"Waiting for Browser Download" screen** (Free accounts) - big step-by-step instructions with *Bring Browser to
  Front* and *Cancel / Back*. It closes by itself and jumps to the Downloads tab as soon as the `nxm://` link or a
  file in `~/Downloads` is caught.
- **install.sh restarts Steam without asking** - no more `[y/N]` that a reflexive Enter skipped: a 5 second countdown
  (Ctrl+C skips), a clean `steam -shutdown`, the shortcut and artwork are written and Steam is started again (only
  with a graphical session).

## New in 0.5.13.8

- **Free accounts: Download from Mod Page** - instead of a button that ended in an error, the mod screen shows
  **Download from Mod Page**. It opens the mod's Files tab (`nexusmods.com/<game>/mods/<id>?tab=files`) in a real
  browser window - Firefox, Chrome, Brave or Edge (Flatpak first, then system binaries, then `xdg-open`) - so it works
  as a normal Gamescope window in Gaming Mode instead of Steam's cut-down overlay browser.
- **Mod Manager Download goes straight to the running app** - the `nxm://` link is handed to the already running
  DeckNxMods (no second copy of the app starts), which downloads with the key from the link and installs the mod.
  The nxm:// handler registration is checked at every start (also from Gaming Mode) and repaired when needed.
- **Manual Download is not lost** - for a few minutes after *Download from Mod Page* DeckNxMods watches
  `~/Downloads`; a new `.zip` / `.7z` / `.rar` is moved into its downloads folder and offered for one-click
  installation when you return to the app.
- **Report Error to GitHub** - offered with an error toast (tap it), after a crash-type error, and in
  *Settings > Diagnostics*. The last 100 log lines are cleaned of your API key, tokens, `nxm://` key / expires /
  user_id, home folder, account name and Steam IDs; the report is copied to the clipboard, saved to
  `~/Downloads/DeckNxMods-error-report.txt` and a pre-filled GitHub issue opens in your browser. Nothing is sent by
  the app itself.

## New in 0.5.13.7

- **Fixed: mod pages closing with "Text has zero width"** - descriptions, names or file names made only of
  zero-width characters (or stray line breaks) no longer abort the frame. All text drawing is now safe against empty,
  whitespace-only and zero-width strings, and such characters are stripped from Nexus descriptions.
- **Settings > Updates & About** - the scrolling list is clipped exactly under the section title.
- **GitHub Token removed from the UI** - the repository is public, so the token tiles and the README note are gone.
- **Easier API key setup** - the installer opens the Nexus API keys page for you (when a desktop session is
  available) and says that the *Personal API Key* is at the very bottom of the page; the same hint is in
  *Settings > Account & API > Where do I find my key?* and the README.
- The video placeholder in descriptions now reads `[video]`.

## New in 0.5.13.6

- **Steam artwork heals itself after any update** - the new version installs its own library artwork on its first
  start (previously only the older, already running updater could do it). Shortcuts are matched whatever the
  capitalisation of their fields, and every step (appid, files replaced or removed) is written to the log.

## New in 0.5.13.5

- **Steam artwork now lands on the right shortcut** - the installer and the in-app updater read the shortcut's real
  `appid` from `shortcuts.vdf` (shortcuts added by hand or by older versions use a different one), and `install.sh`
  refreshes the library artwork on every install and update.

## New in 0.5.13.4

- **Respects Nexus rate limits** - requests pause (with a clear message) when the hourly or daily quota is used up or
  Nexus answers HTTP 429, and slow down when it is nearly gone. GraphQL requests handle 429 too.
- Small tidy-ups: English-only CLI/UI messages, README clean-up.

## New in 0.5.13.3

- **Witcher 3: "Mod Verification" fixes** - Install and Fix / Fix all hoist `content/` and `scripts/` that are buried
  inside `mods/modX/Mods/modX/...` or an archive subfolder up to `mods/modX/`, and remove empty or readme-only
  `mod*` stub folders. Health shows a red *Malformed mod folders* issue for them.
- **Less conflict noise** - `metadata.store` and `blob*.bundle` container files are no longer reported as conflicts.

## New in 0.5.13.2

- **Hero artwork** - the Steam library hero is now the synthwave Steam Deck artwork.
- **Home header** - the DECKNXMODS wordmark is truly centred at every window size (it now follows the UI scale like the
  buttons), on the same midline as Exit and Downloads.

## New in 0.5.13.1

- **Home header** - the DECKNXMODS wordmark is centred in the header, on the same centreline as Exit and Downloads, and
  larger. `Update vX.Y.Z` sits just left of Downloads and never touches the logo.
- **Artwork refreshes by itself** - Update & Restart now also replaces the Steam library artwork and the menu icon
  (from this version on; no need to re-run `install.sh`).

## New in 0.5.13

- **New neon artwork** - icon, window icon, Steam library art (cover, header, hero, logo) and the home-screen wordmark.
  Installing or updating replaces the old library artwork, also when Steam is left running.
- **Update button** - the home screen checks for a newer release at launch (silently, 6 s timeout) and shows
  `Update vX.Y.Z` in the header (reach it with Up from the first game row).
- **Witcher 3 folders** - wrapper folders (`<Name>-<ID>-<Ver>/`), `Mods/` casing and nested `mods/mods` are flattened
  by Fix / Fix all; tracked paths follow, so nothing is falsely reported missing. Fix messages say why 0 items changed.
- **Remove all mods** (Options) works on enabled mods in one step.

## New in 0.5.12

- **Remove all mods** (Options) works on enabled mods in one step and refreshes the home counter at once.
- **License is now GPLv3** (was MIT); a Trademark & Naming Notice protects the name and artwork.
- The Settings > About screen and this README carry a non-affiliation notice for Nexus Mods.

## New in 0.5.11

- **Fix all is safe** - re-sorting the load order renames mod files in two phases (no file can overwrite another), is
  journaled, and is rolled back completely if anything fails; a failure is shown as a message instead of crashing.
  An interrupted re-sort is finished or repaired automatically at startup and when you open Manage.
- **No more crashes from a broken screen** - errors while drawing or handling input are logged and shown as a toast.

## New in 0.5.10

- **Mod page** - the `Posts · Bugs · Logs · Stats` pill is reached with LB / RB (or the D-pad) and opened with A or a tap;
  Y toggles "Show old files" again. The home tiles count only mods installed on this device.

## New in 0.5.9

- **Editions bind to their profile** - e.g. The Witcher 3 GOTY now uses the built-in Witcher 3 profile (matched by
  AppID, Nexus domain or title).
- **Full mod browser for every Nexus game** - any detected or located game with a Nexus page opens Browse / Manage /
  Downloads, with the install folder derived from the engine (Unreal, REDengine, Unity/BepInEx, RE Engine) or a `mods`
  folder in the game root. The info screen is only for games with no Nexus match.
- **Cleaner home screen** - Steam apps without a Nexus page (e.g. Lossless Scaling) and live-service games (e.g.
  Warframe) are hidden by default. X > Hide from home screen, Settings > Hidden games > Restore and
  Settings > Show unlisted Steam apps control this.
- **Open Game Folder** moved into the X menu and is hidden in Gaming Mode.

## New in 0.5.8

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

## New in 0.5.7

- **Self-update fix** - the updater now finds the app folder inside the two-level release archive
  (`DeckNxMods-<ver>-steamos-x86_64/DeckNxMods/`), so the new version actually replaces the old one.
- **Settings are safe** - `settings.json.bak` is written before every save / update and used if the file is damaged.
- **Game recovery** - games with an `installed/<game>.json` registry are re-added on startup (and their library
  folder remembered) if they vanished from the home screen.

## New in 0.5.6

- **Settings > Updates & About** - version, update check, **Update & Restart** and the data folder moved out of
  Diagnostics. New **GitHub Token** field (Edit with Steam keyboard, Paste, Clear) for private release repositories;
  update checks and downloads send it as a Bearer token and fetch assets through the GitHub API.
- **One Settings button** - the duplicate header button on the home screen is gone (`Y` still opens Settings).
- **Load Order counter** - `Load Order (N in conflict)` counts only conflicts that are still unresolved.

## New in 0.5.5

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

## New in 0.5.4

- **In-app updates** - the app checks GitHub Releases (`releases/latest`) at start; when a newer version exists a
  discreet **Update vX.Y.Z** button appears on the home screen. In *Settings > Diagnostics*:
  **App updates > Check** and **Update & Restart**. It downloads `DeckNxMods-*-steamos-x86_64.tar.gz` and its `.sha256`,
  verifies the SHA-256 (a mismatch installs nothing), swaps the app folder `~/.local/share/DeckNxMods/app` atomically
  (with rollback) and restarts into the new version; unfinished downloads resume. Only available in the installed build.
- **Your data is never touched** - updates (and `install.sh`) replace only the app folder. `~/.config/DeckNxMods`
  (API key, GitHub token, settings, game profiles) and the installed-mod registry with mod profiles stay as they are.
  `install.sh` now keeps an existing API key without asking ("Existing API key preserved"); `--ask-key` asks again.

## New in 0.5.3

- **Choose Winner** - *Manage > Health*: press A on a conflict card, pick the mod that should win. In games with a load
  order it is moved after (or, for Witcher 3, before) the other conflicting mods; games without one disable the rest.
- **Fast scrolling** - L2 / R2 scroll a page in My Mods, Load Order, Downloads, menus, the file browser and the Browse
  grid / carousel; the right stick scrolls smoothly (also by touch-like drag). LB / RB still switch tabs.

## New in 0.5.2

- **NXM handler** - the installer registers a `decknxmods.desktop` entry (`Exec=... --nxm %u`,
  `MimeType=x-scheme-handler/nxm;`) and sets it as the default handler, so **Mod Manager Download** in your
  browser (Desktop Mode) queues the file in DeckNxMods. *Settings > Register NXM handler* repeats this at any time and
  shows whether it is registered; from a terminal: `DeckNxMods --register-nxm`, or `DeckNxMods --nxm "nxm://..."`
  to queue a link by hand.
- **Backup / Restore** - *Settings > Export Backup* writes `~/Downloads/DeckNxMods-backup-YYYY-MM-DD.zip` with the
  settings, game profiles, mod profiles and the installed-mod registry; you choose whether your API key (and GitHub
  token) is included. *Import Backup* restores a zip through the file browser and can keep your current API key. Mod
  files and archives are not part of a backup, so restoring is meant for the same device.

## New in 0.5.1

- **Mod Profiles** - *Manage > My Mods > Profiles* (or Options): save the current enabled / disabled mods and their load
  order under a name (Default, Performance, Full Pack...), switch with one tap, update or delete profiles.
- **Install from file** - a button in *Downloads*: a touch / controller file browser (starts in `~/Downloads`, folders,
  `.zip` / `.7z` / `.rar` only, Y shows all files). The archive uses the normal installer, FOMOD wizard included.
- **Engine detection** - for installed games the folder is inspected: Unreal (`<Project>/Content/Paks/~mods`, a
  `LogicMods` folder is reported in *Show paths*), Unity (`BepInEx/plugins`) and RE Engine (`natives/STM`). It only
  replaces a guessed mods folder that does not exist yet; a working setup is never changed.
- **Export mod list** - *My Mods > Export mod list* writes `~/Downloads/<game>_modlist.txt` (order, Enabled / Disabled,
  version, Nexus ID and link) for crash reports or sharing.

## New in 0.5.0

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

## New in 0.4.0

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
