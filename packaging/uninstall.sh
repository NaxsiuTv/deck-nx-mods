#!/usr/bin/env bash
# Removes the DeckNxMods application. Installed mods, settings and downloads are kept
# unless --purge is given (mods already copied into games stay in place).
set -euo pipefail
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
rm -rf "$DATA/DeckNxMods/app"
rm -f "$DATA/applications/decknxmods.desktop" "$DATA/icons/hicolor/256x256/apps/decknxmods.png" \
      "$HOME/.local/bin/decknxmods"
command -v update-desktop-database >/dev/null && update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
if [[ "${1:-}" == "--purge" ]]; then
  rm -rf "$DATA/DeckNxMods" "${XDG_CONFIG_HOME:-$HOME/.config}/DeckNxMods" "${XDG_CACHE_HOME:-$HOME/.cache}/DeckNxMods"
  echo "Usunięto również ustawienia, klucz API, magazyn modów i pobrane archiwa."
fi
echo "DeckNxMods odinstalowany. Skrót w Steam usuń ręcznie (Zarządzaj → Usuń skrót gry spoza Steam)."
