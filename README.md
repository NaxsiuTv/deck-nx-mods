# DeckNxMods

Pełnoekranowy menedżer modów [Nexus Mods](https://www.nexusmods.com) dla **Steam Decka** (SteamOS, Linux x86_64),
zaprojektowany do uruchamiania w **Gaming Mode** jako gra spoza Steam. Ciemny interfejs w stylu Big Picture,
pełna obsługa pada i ekranu dotykowego.

## Funkcje

- **Sterowanie padem** – krzyżak/lewy analog: nawigacja, **A** wybierz, **B** wstecz, **X** szukaj / usuń,
  **Y** sortowanie / szczegóły / ustawienia, **LB/RB** (lub LT/RT) zakładki, **MENU** opcje, **VIEW** kolejka pobierania.
  Dotyk: stuknięcie wybiera, przeciągnięcie przewija, podpowiedzi przycisków na dole też da się stuknąć.
- **Nexus Mods** – osobisty klucz API (zapisany lokalnie w `~/.config/DeckNxMods/settings.json`, prawa `600`),
  przeglądanie (najczęściej pobierane, najlepiej oceniane, najnowsze, zaktualizowane), wyszukiwanie,
  „Na czasie”, śledzone mody, miniatury, opisy, lista plików.
- **Instalacja jednym przyciskiem** – pobieranie i rozpakowanie `.zip` / `.7z` / `.rar` (dołączony statyczny `7zz`)
  prosto do folderu modów gry; włączanie/wyłączanie bez ponownego pobierania; usuwanie z przywróceniem
  nadpisanych plików gry.
- **Steam** – automatyczne wykrywanie bibliotek: `~/.local/share/Steam/steamapps`, wpisy z `libraryfolders.vdf`
  oraz karty SD w `/run/media/...`; gra lokalizowana po `appmanifest_<AppID>.acf`.
- **Linki `nxm://`** – przycisk „Mod Manager Download” na stronie Nexusa (tryb pulpitu) przekazuje plik
  do działającego DeckNxMods (konta bez Premium).
- **Pliki lokalne** – instalacja archiwów z `~/Downloads`.

### Wbudowane gry

| Gra | Steam AppID | Domena Nexus | Folder modów |
|---|---|---|---|
| Stellar Blade | 3489700 | `stellarblade` | `SB/Content/Paks/~mods` |
| The Witcher 3: Wild Hunt | 292030 | `witcher3` | `mods` |

## Instalacja na Steam Decku

1. Przełącz się na **tryb pulpitu**.
2. Pobierz `DeckNxMods-<wersja>-steamos-x86_64.tar.gz` z zakładki **Releases** (lub artefakt z **Actions**)
   i rozpakuj (Dolphin → prawy klik → *Rozpakuj*).
3. Kliknij dwukrotnie **„Install DeckNxMods.desktop”** (albo w Konsoli: `./install.sh`).
   Instalator skopiuje aplikację do `~/.local/share/DeckNxMods/app`, doda ją do menu, zarejestruje `nxm://`
   i – po zamknięciu Steam na chwilę – doda **DeckNxMods do biblioteki Steam** razem z grafikami.
4. Wróć do **Gaming Mode** – DeckNxMods jest w bibliotece w sekcji *Gry spoza Steam*.

Opcje: `./install.sh --no-steam` (bez skrótu w Steam), `./install.sh --yes` (bez pytań).
Odinstalowanie: `./uninstall.sh` (`--purge` usuwa także ustawienia i magazyn modów).

## Klucz API

Na stronie <https://next.nexusmods.com/settings/api-keys> skopiuj *Personal API Key*. W aplikacji: **Y → Klucz API**.
Możesz go wkleić („Wklej”), wpisać klawiaturą ekranową, klawiaturą Steam (**Steam + X**) albo zapisać w pliku
`~/nexus_apikey.txt` i użyć **Wczytaj klucz z pliku**.

> Nexus Mods pozwala na bezpośrednie pobieranie z aplikacji tylko kontom **Premium**. Na koncie darmowym
> użyj przycisku „Mod Manager Download” na stronie moda w trybie pulpitu – link `nxm://` trafi do DeckNxMods.
> Przeglądanie i wyszukiwanie działa bez klucza.

## Dodawanie gier

W aplikacji: kafelek **Dodaj grę** (albo **X** na grze, by ją edytować). Lub ręcznie w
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

| Pole | Znaczenie |
|---|---|
| `mod_path` | folder modów względem katalogu gry |
| `install_mode` | `subfolder` – każdy mod w osobnym folderze `mod_path/<mod>/` (Unreal `.pak`), `root` – układ z archiwum |
| `game_root_markers` | jeśli archiwum zawiera te foldery (np. `bin`, `SB`), pliki trafiają względem katalogu gry |
| `strip_prefixes` | foldery „opakowujące” do pominięcia (np. `~mods`) |
| `wrap_markers` | w trybie `root`: folder (np. `content`), który musi leżeć w folderze moda – brakujący zostanie utworzony |
| `game_path` | ręczna ścieżka gry (puste = wykrywanie Steam) |

Wpis z tym samym `id` co wbudowany profil nadpisuje go.

## Gdzie są dane

| Ścieżka | Zawartość |
|---|---|
| `~/.config/DeckNxMods/settings.json` | ustawienia i klucz API |
| `~/.config/DeckNxMods/games.json` | Twoje profile gier |
| `~/.local/share/DeckNxMods/downloads/` | pobrane archiwa |
| `~/.local/share/DeckNxMods/staging/` | kopie zainstalowanych modów (do włączania/wyłączania) |
| `~/.local/share/DeckNxMods/installed/` | rejestr zainstalowanych modów |

## Budowanie

GitHub Actions (`.github/workflows/build.yml`) na każdym pushu buduje paczkę PyInstaller na Ubuntu 22.04
(zgodna z glibc SteamOS), dołącza statyczny 7-Zip (`7zzs`) i font Noto Sans, uruchamia testy i `--selftest`,
testuje instalator i publikuje artefakt. Tag `v*` tworzy Release.

Lokalnie:

```bash
pip install -r requirements.txt pytest
python -m pytest tests
python -m decknxmods --windowed
```

Klawiatura w trybie deweloperskim: strzałki, Enter (A), Esc (B), F3 (X), F4 (Y), PgUp/PgDn (LB/RB), F10 (MENU), F9 (VIEW).

## Ograniczenia

- Instalatory FOMOD (wybór wariantów) nie są obsługiwane – instalowana jest cała zawartość archiwum.
- Brak sortowania kolejności ładowania (load order).

## Licencja

MIT. Dołączony 7-Zip – licencja GNU LGPL + ograniczenie unRAR (`bin/7zip-License.txt`).
Font Noto Sans – SIL Open Font License.
