#!/usr/bin/env bash
# DeckNxMods installer for SteamOS / Linux x86_64.
# Usage: ./install.sh [--no-steam] [--yes] [--ask-key]
# Only the app folder is replaced; ~/.config/DeckNxMods (API key, profiles, registry) is never touched.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_SRC="$SRC/DeckNxMods"
DEST="${XDG_DATA_HOME:-$HOME/.local/share}/DeckNxMods/app"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
SETTINGS="${XDG_CONFIG_HOME:-$HOME/.config}/DeckNxMods/settings.json"
BIN="$DEST/DeckNxMods"
# The Steam shortcut renders at the Deck's native resolution (crisp, never upscaled).
STEAM_RESOLUTION="1280x800"

ADD_STEAM=1
ASSUME_YES=0
ASK_KEY=0
for arg in "$@"; do
  case "$arg" in
    --ask-key) ASK_KEY=1 ;;
    --no-steam) ADD_STEAM=0 ;;
    --yes|-y) ASSUME_YES=1 ;;
  esac
done

say() { printf '\033[1;35m==>\033[0m %s\n' "$*"; }

if [[ ! -x "$APP_SRC/DeckNxMods" ]]; then
  echo "Could not find $APP_SRC/DeckNxMods - run this script from the extracted package." >&2
  exit 1
fi

say "Copying the app to $DEST"
rm -rf "$DEST.new"
mkdir -p "$DEST.new"
cp -a "$APP_SRC/." "$DEST.new/"
rm -rf "$DEST"
mv "$DEST.new" "$DEST"
chmod +x "$BIN"
[[ -f "$DEST/bin/7zz" ]] && chmod +x "$DEST/bin/7zz"

say "Generating icon and artwork"
ART="$DEST/art"
"$BIN" --export-art "$ART" >/dev/null
mkdir -p "$ICON_DIR"
cp "$ART/icon.png" "$ICON_DIR/decknxmods.png"

say "Creating the application menu entry (handles nxm:// links)"
mkdir -p "$APPS_DIR" "$HOME/.local/bin"
cat > "$APPS_DIR/decknxmods.desktop" <<EOT
[Desktop Entry]
Type=Application
Name=DeckNxMods
GenericName=Nexus Mods Manager
Comment=Nexus Mods manager for Steam Deck
Exec="$BIN" --nxm %u
Path=$DEST
Icon=decknxmods
Terminal=false
Categories=Game;Utility;
MimeType=x-scheme-handler/nxm;x-scheme-handler/nxm-protocol;
StartupNotify=false
EOT
ln -sf "$BIN" "$HOME/.local/bin/decknxmods"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
command -v xdg-mime >/dev/null && xdg-mime default decknxmods.desktop x-scheme-handler/nxm >/dev/null 2>&1 || true

# --- Nexus Mods API key: the only thing we ask for -------------------------------------------
# The pasted key is shown (trimmed, with a preview and its length) so you can see that the paste worked;
# it is passed on stdin, never on a command line. Pressing Enter
# keeps the key that is already saved. Other settings in settings.json are left untouched.
have_key=0
[[ -f "$SETTINGS" ]] && grep -Eq '"api_key"[[:space:]]*:[[:space:]]*"[^"]{8,}"' "$SETTINGS" && have_key=1
API_KEY="${DECKNXMODS_API_KEY:-}"
if [[ -z "$API_KEY" && $have_key -eq 1 && $ASK_KEY -eq 0 ]]; then
  say "Existing API key preserved (change it in DeckNxMods: Settings > Account & API, or run install.sh --ask-key)"
elif [[ -z "$API_KEY" && $ASSUME_YES -eq 0 && -t 0 ]]; then
  echo
  echo "Paste your Nexus Mods API key and press Enter."
  KEY_URL="https://next.nexusmods.com/settings/api-keys"
  echo "Get it at $KEY_URL"
  echo "  >> The 'Personal API Key' section is at the VERY BOTTOM of that page - scroll all the way down. <<"
  if [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]] && command -v xdg-open >/dev/null 2>&1; then
    (xdg-open "$KEY_URL" >/dev/null 2>&1 &) || true         # best effort: no graphical session = just skip
    echo "(Opening that page in your browser now.)"
  fi
  if [[ $have_key -eq 1 ]]; then
    echo "A key is already saved - just press Enter to keep it."
  else
    echo "Press Enter to skip; you can also paste it later in the app (Settings > Account & API)."
  fi
  while true; do
    read -r -p "API key: " API_KEY || API_KEY=""
    API_KEY="${API_KEY//[[:space:]]/}"                     # trim spaces, tabs and stray line breaks
    [[ -z "$API_KEY" ]] && break
    n=${#API_KEY}
    if (( n >= 20 )); then
      echo "  Received $n characters: ${API_KEY:0:4}...${API_KEY: -4}"
      break
    fi
    echo "  That is only $n character(s) - Nexus API keys are much longer. Paste it again, or press Enter to skip."
  done
fi
if [[ -n "$API_KEY" ]]; then
  if printf '%s' "$API_KEY" | "$BIN" --set-api-key; then
    :
  else
    echo "The key was not saved. You can paste it in the app: Settings > Account & API."
  fi
fi
unset API_KEY

if [[ $ADD_STEAM -eq 1 ]]; then
  STEAM_WAS_RUNNING=0
  if pgrep -x steam >/dev/null 2>&1 || pgrep -f 'steamwebhelper' >/dev/null 2>&1; then
    STEAM_WAS_RUNNING=1
    echo
    echo "Restarting Steam in 5 seconds to apply the DeckNxMods shortcut and artwork (press Ctrl+C to skip)..."
    SKIP_RESTART=0
    trap 'SKIP_RESTART=1' INT
    for n in 5 4 3 2 1; do
      printf '  %s...\n' "$n"
      sleep 1 || true
      [[ $SKIP_RESTART -eq 1 ]] && break
    done
    trap - INT
    if [[ $SKIP_RESTART -eq 1 ]]; then
      echo "Skipped - Steam was left running."
      STEAM_WAS_RUNNING=0
      ADD_STEAM=0
    else
      say "Closing Steam..."
      steam -shutdown >/dev/null 2>&1 || true
      for _ in $(seq 1 40); do
        pgrep -x steam >/dev/null 2>&1 || break
        sleep 1
      done
      if pgrep -x steam >/dev/null 2>&1; then
        echo "Steam is still running - skipping the automatic shortcut."
        STEAM_WAS_RUNNING=0
        ADD_STEAM=0
      fi
    fi
  fi
  if [[ $ADD_STEAM -eq 1 ]]; then
    say "Adding to your Steam library (resolution $STEAM_RESOLUTION)"
    "$BIN" --add-to-steam || echo "Could not add the shortcut automatically."
    if [[ $STEAM_WAS_RUNNING -eq 1 ]]; then
      if [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
        say "Starting Steam"
        (nohup steam >/dev/null 2>&1 &) || true
      else
        echo "No graphical session here - start Steam yourself to see the new shortcut."
      fi
    fi
  else
    echo
    echo "Add it by hand: Steam > Add a Game > Add a Non-Steam Game > tick \"DeckNxMods\"."
    echo "Then set its launch options to:  DECKNXMODS_SIZE=$STEAM_RESOLUTION %command%"
  fi
fi

# Always (re)install the library artwork for the shortcut that exists in Steam - on a fresh install, on an update and
# when the shortcut could not be added automatically. Needs no Steam restart; harmless when there is no shortcut.
"$BIN" --refresh-steam-art || echo "Could not refresh the Steam artwork."

echo
say "Done! Find DeckNxMods in your Steam library (category: Non-Steam Games)."
echo "Uninstall: $SRC/uninstall.sh"
