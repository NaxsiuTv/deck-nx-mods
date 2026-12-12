#!/usr/bin/env bash
# DeckNxMods installer for SteamOS / Linux x86_64.
# Usage: ./install.sh [--no-steam] [--yes]
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_SRC="$SRC/DeckNxMods"
DEST="${XDG_DATA_HOME:-$HOME/.local/share}/DeckNxMods/app"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"
BIN="$DEST/DeckNxMods"

ADD_STEAM=1
ASSUME_YES=0
for arg in "$@"; do
  case "$arg" in
    --no-steam) ADD_STEAM=0 ;;
    --yes|-y) ASSUME_YES=1 ;;
  esac
done

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }

if [[ ! -x "$APP_SRC/DeckNxMods" ]]; then
  echo "Nie znaleziono $APP_SRC/DeckNxMods – uruchom skrypt z rozpakowanej paczki." >&2
  exit 1
fi

say "Kopiowanie aplikacji do $DEST"
rm -rf "$DEST.new"
mkdir -p "$DEST.new"
cp -a "$APP_SRC/." "$DEST.new/"
rm -rf "$DEST"
mv "$DEST.new" "$DEST"
chmod +x "$BIN"
[[ -f "$DEST/bin/7zz" ]] && chmod +x "$DEST/bin/7zz"

say "Generowanie ikony i grafik"
ART="$DEST/art"
"$BIN" --export-art "$ART" >/dev/null
mkdir -p "$ICON_DIR"
cp "$ART/icon.png" "$ICON_DIR/decknxmods.png"

say "Tworzenie skrótu w menu aplikacji (obsługa linków nxm://)"
mkdir -p "$APPS_DIR" "$HOME/.local/bin"
cat > "$APPS_DIR/decknxmods.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=DeckNxMods
GenericName=Nexus Mods Manager
Comment=Menedżer modów Nexus Mods dla Steam Decka
Exec="$BIN" %u
Path=$DEST
Icon=decknxmods
Terminal=false
Categories=Game;Utility;
MimeType=x-scheme-handler/nxm;x-scheme-handler/nxm-protocol;
StartupNotify=false
EOF
ln -sf "$BIN" "$HOME/.local/bin/decknxmods"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
command -v xdg-mime >/dev/null && xdg-mime default decknxmods.desktop x-scheme-handler/nxm >/dev/null 2>&1 || true

if [[ $ADD_STEAM -eq 1 ]]; then
  STEAM_WAS_RUNNING=0
  if pgrep -x steam >/dev/null 2>&1 || pgrep -f 'steamwebhelper' >/dev/null 2>&1; then
    STEAM_WAS_RUNNING=1
    echo
    echo "Steam jest uruchomiony. Aby dodać DeckNxMods jako grę spoza Steam, Steam musi zostać"
    echo "zamknięty na chwilę (inaczej nadpisze zmianę przy wyjściu)."
    ans="n"
    if [[ $ASSUME_YES -eq 1 ]]; then ans="t"; else read -r -p "Zamknąć Steam i dodać skrót teraz? [t/N] " ans || true; fi
    if [[ "$ans" =~ ^[TtYy] ]]; then
      say "Zamykanie Steam…"
      steam -shutdown >/dev/null 2>&1 || true
      for _ in $(seq 1 40); do
        pgrep -x steam >/dev/null 2>&1 || break
        sleep 1
      done
      if pgrep -x steam >/dev/null 2>&1; then
        echo "Steam nadal działa – pomijam automatyczne dodanie."
        ADD_STEAM=0
      fi
    else
      ADD_STEAM=0
    fi
  fi
  if [[ $ADD_STEAM -eq 1 ]]; then
    say "Dodawanie do biblioteki Steam"
    "$BIN" --add-to-steam || echo "Nie udało się dodać skrótu automatycznie."
    if [[ $STEAM_WAS_RUNNING -eq 1 ]]; then
      say "Uruchamianie Steam"
      (nohup steam >/dev/null 2>&1 &) || true
    fi
  else
    echo
    echo "Dodaj ręcznie: Steam → Dodaj grę → Dodaj grę spoza Steam → zaznacz „DeckNxMods”."
  fi
fi

echo
say "Gotowe! DeckNxMods znajdziesz w bibliotece Steam (kategoria: Gry spoza Steam)."
echo "Odinstalowanie: $SRC/uninstall.sh"
