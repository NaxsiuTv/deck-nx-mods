import importlib
import os
import shutil
import zipfile

import pytest


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    import decknxmods.config as config
    importlib.reload(config)
    import decknxmods.games as games
    import decknxmods.modmanager as mm
    importlib.reload(games)
    importlib.reload(mm)
    config.ensure_dirs()
    return tmp_path, config, games, mm


def test_text_vdf():
    from decknxmods.steam import parse_text_vdf
    d = parse_text_vdf('"libraryfolders"\n{\n "0"\n {\n  "path"  "/home/deck/.local/share/Steam"\n'
                       '  "apps" { "292030" "123" }\n }\n "1" { "path" "/run/media/deck/SD" }\n}')
    assert d["libraryfolders"]["1"]["path"] == "/run/media/deck/SD"
    assert d["libraryfolders"]["0"]["apps"]["292030"] == "123"


def test_binary_vdf_roundtrip():
    from decknxmods import steam_shortcuts as ss
    data = {"shortcuts": {"0": {"appid": -12345, "AppName": "X", "Exe": '"/a b/x"', "tags": {"0": "t"}}}}
    assert ss.loads(ss.dumps(data)) == data
    assert ss.shortcut_id('"/x"', "DeckNxMods") & 0x80000000


def test_nxm_parse():
    from decknxmods import nxm
    link = nxm.parse("nxm://stellarblade/mods/1496/files/9876?key=abc&expires=123&user_id=5")
    assert (link.domain, link.mod_id, link.file_id, link.key, link.expires) == \
        ("stellarblade", 1496, 9876, "abc", "123")
    with pytest.raises(ValueError):
        nxm.parse("https://example.com")


def test_strip_markup():
    from decknxmods.nexus import strip_markup
    out = strip_markup('[b]Hello[/b]<br />[url=http://x]link[/url] &amp; [img]http://i[/img]more')
    assert out == "Hello\nlink & more"


def _games(games):
    return {g.id: g for g in games.load_games()}


def test_builtin_profiles(env):
    _, _, games, _ = env
    g = _games(games)
    assert g["stellarblade"].steam_appid == "3489700"
    assert g["stellarblade"].mod_path == "SB/Content/Paks/~mods"
    assert g["witcher3"].nexus_domain == "witcher3"
    assert g["witcher3"].mod_path == "mods"


def test_layout_stellarblade(env):
    _, _, games, mm = env
    sb = _games(games)["stellarblade"]
    assert mm.plan_layout(["Cool/a.pak", "Cool/a.utoc", "Cool/a.ucas", "Cool/readme.txt"], sb, "Cool_Mod") == {
        "Cool/a.pak": "SB/Content/Paks/~mods/Cool_Mod/a.pak",
        "Cool/a.utoc": "SB/Content/Paks/~mods/Cool_Mod/a.utoc",
        "Cool/a.ucas": "SB/Content/Paks/~mods/Cool_Mod/a.ucas",
    }
    m = mm.plan_layout(["SB/Content/Paks/~mods/x_P.pak"], sb, "M")
    assert m == {"SB/Content/Paks/~mods/x_P.pak": "SB/Content/Paks/~mods/x_P.pak"}
    m = mm.plan_layout(["~mods/x_P.pak", "readme.txt"], sb, "M")
    assert m == {"~mods/x_P.pak": "SB/Content/Paks/~mods/M/x_P.pak"}


def test_layout_witcher(env):
    _, _, games, mm = env
    w3 = _games(games)["witcher3"]
    assert mm.plan_layout(["modFoo/content/scripts/a.ws"], w3, "Foo") == \
        {"modFoo/content/scripts/a.ws": "mods/modFoo/content/scripts/a.ws"}
    assert mm.plan_layout(["Wrapper v1/mods/modFoo/content/a.ws", "Wrapper v1/bin/config/x.xml"], w3, "Foo") == {
        "Wrapper v1/mods/modFoo/content/a.ws": "mods/modFoo/content/a.ws",
        "Wrapper v1/bin/config/x.xml": "bin/config/x.xml",
    }
    assert mm.plan_layout(["content/blob0.bundle", "readme.txt"], w3, "Foo") == \
        {"content/blob0.bundle": "mods/Foo/content/blob0.bundle"}


def test_install_enable_disable_delete(env):
    tmp, config, games, mm = env
    game_dir = tmp / "Steam" / "steamapps" / "common" / "The Witcher 3"
    (game_dir / "bin" / "config").mkdir(parents=True)
    original = game_dir / "bin" / "config" / "x.xml"
    original.write_text("original")
    w3 = _games(games)["witcher3"]
    w3.game_path = str(game_dir)

    arc = tmp / "mod.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("Pack/mods/modFoo/content/a.ws", "script")
        z.writestr("Pack/bin/config/x.xml", "patched")
        z.writestr("../evil.txt", "nope")

    settings = config.Settings()
    man = mm.ModManager(settings)
    mod = man.install_archive(w3, str(arc), "Foo", mod_id=1, file_id=2)
    assert mod.enabled
    assert (game_dir / "mods" / "modFoo" / "content" / "a.ws").read_text() == "script"
    assert original.read_text() == "patched"
    assert not (tmp / "evil.txt").exists()

    man.disable(w3, mod.key)
    assert not (game_dir / "mods" / "modFoo").exists()
    assert original.read_text() == "original"
    assert (game_dir / "mods").is_dir()

    man.enable(w3, mod.key)
    assert original.read_text() == "patched"

    man.uninstall(w3, mod.key)
    assert original.read_text() == "original"
    assert man.list(w3) == []
    assert not os.path.exists(man.staging_dir(w3, mod.key))


def test_user_games_roundtrip(env):
    _, _, games, _ = env
    g = games.GameProfile.from_dict({"name": "Cyberpunk 2077", "steam_appid": 1091500,
                                     "nexus_domain": "cyberpunk2077", "mod_path": "archive/pc/mod"})
    games.save_user_game(g)
    loaded = _games(games)
    assert loaded["cyberpunk-2077"].steam_appid == "1091500"
    assert games.delete_user_game("cyberpunk-2077")
    assert "cyberpunk-2077" not in _games(games)


def test_extract_7z_and_zip_slip(tmp_path):
    import py7zr
    from decknxmods import archives
    src = tmp_path / "src" / "Mod"
    src.mkdir(parents=True)
    (src / "a.pak").write_bytes(b"pak")
    arc = tmp_path / "m.7z"
    with py7zr.SevenZipFile(arc, "w") as z:
        z.writeall(src, arcname="Mod")
    assert archives.detect_format(str(arc)) == "7z"
    assert archives.extract(str(arc), str(tmp_path / "out")) == ["Mod/a.pak"]

    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../../escape.txt", "x")
        z.writestr("ok/file.txt", "y")
    assert archives.extract(str(bad), str(tmp_path / "out2")) == ["ok/file.txt"]
    assert not (tmp_path / "escape.txt").exists()


# ================================================================ v0.2.0
FOMOD_XML = """<?xml version="1.0" encoding="UTF-8"?>
<config xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:noNamespaceSchemaLocation="x.xsd">
<moduleName>Test Mod</moduleName>
<requiredInstallFiles><file source="core\\core.pak" destination="core.pak"/></requiredInstallFiles>
<installSteps order="Explicit">
 <installStep name="Outfit">
  <optionalFileGroups order="Explicit">
   <group name="Color" type="SelectExactlyOne"><plugins order="Explicit">
    <plugin name="Black"><description>Black outfit</description>
      <conditionFlags><flag name="color">black</flag></conditionFlags>
      <files><folder source="black" destination=""/></files>
      <typeDescriptor><type name="Recommended"/></typeDescriptor></plugin>
    <plugin name="White"><description>White</description>
      <conditionFlags><flag name="color">white</flag></conditionFlags>
      <files><file source="white\\w.pak" destination="w.pak"/></files>
      <typeDescriptor><type name="Optional"/></typeDescriptor></plugin>
   </plugins></group>
  </optionalFileGroups>
 </installStep>
 <installStep name="Extras">
  <visible><flagDependency flag="color" value="white"/></visible>
  <optionalFileGroups><group name="Bonus" type="SelectAny"><plugins>
    <plugin name="Cape"><files><file source="cape.pak" destination="cape.pak"/></files>
      <typeDescriptor><type name="Optional"/></typeDescriptor></plugin>
  </plugins></group></optionalFileGroups>
 </installStep>
</installSteps>
<conditionalFileInstalls><patterns><pattern>
  <dependencies><flagDependency flag="color" value="black"/></dependencies>
  <files><file source="extra_black.pak" destination="extra.pak"/></files>
</pattern></patterns></conditionalFileInstalls>
</config>"""


def _fomod_archive(tmp_path):
    arc = tmp_path / "fomod.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("fomod/ModuleConfig.xml", "﻿" + FOMOD_XML)
        z.writestr("core/core.pak", "c")
        z.writestr("Black/b.pak", "b")
        z.writestr("white/w.pak", "w")
        z.writestr("cape.pak", "cape")
        z.writestr("extra_black.pak", "eb")
    return arc


def _sb_game(env, tmp, name="Stellar Blade"):
    _, config, games, mm = env
    game_dir = tmp / "Steam" / "steamapps" / "common" / name
    game_dir.mkdir(parents=True)
    sb = _games(games)["stellarblade"]
    sb.game_path = str(game_dir)
    return sb, game_dir


def test_fomod_wizard_and_install(env):
    tmp, config, games, mm = env
    sb, game_dir = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    prepared = man.prepare(sb, str(_fomod_archive(tmp)))
    assert prepared.kind == "fomod"
    wiz = prepared.wizard
    assert wiz.step.name == "Outfit"
    assert wiz.selected(0, 0)                 # Recommended preselected
    assert wiz.errors() == []
    wiz.toggle(0, 1)                          # radio: switch to White
    assert wiz.selected(0, 1) and not wiz.selected(0, 0)
    assert wiz.has_next()
    wiz.advance()                             # Extras visible because color=white
    assert wiz.step.name == "Extras"
    wiz.toggle(0, 0)
    wiz.advance()
    assert wiz.done
    out = tmp / "out"
    out.mkdir()
    opts = wiz.apply(str(out))
    assert sorted(os.listdir(out)) == ["cape.pak", "core.pak", "w.pak"]
    assert opts == ["White", "Cape"]
    prepared.cleanup()

    # black path: extra step hidden, conditional file installed
    prepared = man.prepare(sb, str(_fomod_archive(tmp)))
    w2 = prepared.wizard.auto()
    out2 = tmp / "out2"
    out2.mkdir()
    w2.apply(str(out2))
    assert sorted(os.listdir(out2)) == ["b.pak", "core.pak", "extra.pak"]
    prepared.cleanup()

    mod = man.install_archive(sb, str(_fomod_archive(tmp)), "Test Mod", mod_id=5, file_id=6)
    assert mod.options == ["Black"]
    assert (game_dir / "SB/Content/Paks/~mods" / "001_Test_Mod" / "core.pak").exists()


def test_variant_detection_and_install(env):
    tmp, config, games, mm = env
    sb, game_dir = _sb_game(env, tmp)
    arc = tmp / "variants.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("Outfit/Black Version/a_P.pak", "1")
        z.writestr("Outfit/White Version/a_P.pak", "2")
        z.writestr("Outfit/readme.txt", "doc")
    man = mm.ModManager(config.Settings())
    prepared = man.prepare(sb, str(arc))
    assert prepared.kind == "variants"
    assert [v.name for v in prepared.variants.variants] == ["Black Version", "White Version"]
    sel = prepared.default_selection()
    sel.chosen = ["White Version"]
    out = tmp / "o"
    out.mkdir()
    assert sel.apply(str(out)) == ["White Version"]
    assert (out / "a_P.pak").read_text() == "2"
    prepared.cleanup()
    mod = man.install_archive(sb, str(arc), "Outfit", mod_id=1, file_id=2,
                              chooser=lambda p: fomod_sel(p, "White Version"))
    assert mod.options == ["White Version"]
    assert len(mod.files) == 1
    # a plain archive with a single wrapper folder is not a variant set
    plain = tmp / "plain.zip"
    with zipfile.ZipFile(plain, "w") as z:
        z.writestr("Mod/a.pak", "1")
        z.writestr("Mod/a.utoc", "1")
    assert man.prepare(sb, str(plain)).kind == "plain"
    w3 = _games(games)["witcher3"]
    w3arc = tmp / "w3.zip"
    with zipfile.ZipFile(w3arc, "w") as z:
        z.writestr("modA/content/a.ws", "1")
        z.writestr("modB/content/b.ws", "1")
    assert man.prepare(w3, str(w3arc)).kind == "plain"


def fomod_sel(prepared, name):
    sel = prepared.default_selection()
    sel.chosen = [name]
    return sel


def test_adopt_external_disable_enable_remove(env):
    tmp, config, games, mm = env
    sb, game_dir = _sb_game(env, tmp)
    md = game_dir / "SB/Content/Paks/~mods"
    md.mkdir(parents=True)
    (md / "hand_P.pak").write_text("p")
    (md / "hand_P.utoc").write_text("u")
    (md / "FolderMod").mkdir()
    (md / "FolderMod" / "f.pak").write_text("f")
    man = mm.ModManager(config.Settings())
    new = man.scan_unmanaged(sb)
    assert {m.name for m in new} == {"hand_P", "FolderMod"}
    assert all(m.external and m.enabled for m in new)
    assert man.scan_unmanaged(sb) == []        # idempotent
    hand = next(m for m in new if m.name == "hand_P")
    man.disable(sb, hand.key)
    assert not (md / "hand_P.pak").exists()
    man.enable(sb, hand.key)
    assert (md / "hand_P.pak").read_text() == "p"
    man.uninstall(sb, hand.key)
    assert not (md / "hand_P.pak").exists() and not (md / "hand_P.utoc").exists()


def test_vanilla_and_reset(env):
    tmp, config, games, mm = env
    sb, game_dir = _sb_game(env, tmp)
    md = game_dir / "SB/Content/Paks/~mods"
    md.mkdir(parents=True)
    (md / "a_P.pak").write_text("a")
    (md / "keep.txt").write_text("x")
    man = mm.ModManager(config.Settings())
    man.scan_unmanaged(sb)
    assert man.play_vanilla(sb) == 2 and man.is_vanilla(sb)
    assert not (md / "a_P.pak").exists()
    assert len(man.list(sb)) == 2              # nothing deleted
    assert man.restore_mods(sb) == 2 and not man.is_vanilla(sb)
    assert (md / "001_a_P.pak").read_text() == "a"       # Stellar Blade: load order prefixes paks
    assert man.reset_modding(sb) >= 1
    assert os.listdir(md) == [] and man.list(sb) == []


def test_load_order_pak_prefix(env):
    tmp, config, games, mm = env
    sb, game_dir = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    keys = []
    for i, n in enumerate(("Alpha", "Beta", "Gamma")):
        arc = tmp / f"{n}.zip"
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr(f"{n}_P.pak", n)
        keys.append(man.install_archive(sb, str(arc), n, mod_id=i + 1, file_id=1).key)
    md = game_dir / "SB/Content/Paks/~mods"
    assert sorted(os.listdir(md)) == ["001_Alpha", "002_Beta", "003_Gamma"]
    man.move(sb, keys[2], -2)                  # Gamma to the top
    assert [m.name for m in man.list(sb)] == ["Gamma", "Alpha", "Beta"]
    assert sorted(os.listdir(md)) == ["001_Gamma", "002_Alpha", "003_Beta"]
    man.disable(sb, keys[1])
    assert sorted(os.listdir(md)) == ["001_Gamma", "002_Alpha"]       # Beta (3rd) disabled
    man.enable(sb, keys[1])
    assert (md / "003_Beta" / "Beta_P.pak").read_text() == "Beta"


def test_load_order_witcher_settings(env):
    tmp, config, games, mm = env
    w3 = _games(games)["witcher3"]
    lib = tmp / "Steam" / "steamapps"
    game_dir = lib / "common" / "The Witcher 3"
    (game_dir / "mods").mkdir(parents=True)
    docs = lib / "compatdata" / "292030" / "pfx/drive_c/users/steamuser/Documents/The Witcher 3"
    docs.mkdir(parents=True)
    (docs / "mods.settings").write_text("[modOld]\nEnabled=1\nPriority=9\n")
    w3.game_path = str(game_dir)
    man = mm.ModManager(config.Settings())
    for n in ("modA", "modB"):
        arc = tmp / f"{n}.zip"
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr(f"{n}/content/x.ws", n)
        man.install_archive(w3, str(arc), n, mod_id=ord(n[-1]), file_id=1)
    text = (docs / "mods.settings").read_text()
    assert "[modOld]" in text and "[modA]\nEnabled=1\nPriority=1" in text and "[modB]\nEnabled=1\nPriority=2" in text
    key_b = next(m.key for m in man.list(w3) if m.name == "modB")
    man.move(w3, key_b, -1)
    text = (docs / "mods.settings").read_text()
    assert "[modB]\nEnabled=1\nPriority=1" in text


def test_health_conflicts_and_fixes(env):
    tmp, config, games, mm = env
    from decknxmods import health
    w3 = _games(games)["witcher3"]
    game_dir = tmp / "W3"
    (game_dir / "mods").mkdir(parents=True)
    w3.game_path = str(game_dir)
    man = mm.ModManager(config.Settings())
    for n in ("modA", "modB"):
        arc = tmp / f"{n}.zip"
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr(f"{n}/content/scripts/game/player.ws", n)
        man.install_archive(w3, str(arc), n, mod_id=ord(n[-1]), file_id=1)
    issues = health.scan(man, w3)
    assert any(i.id.startswith("conflict:") and "modA" in i.title for i in issues)
    # break things and repair
    (game_dir / "mods" / "modA" / "content" / "scripts" / "game" / "player.ws").unlink()
    (game_dir / "mods" / "empty" / "sub").mkdir(parents=True)
    issues = health.scan(man, w3)
    ids = {i.id.split(":")[0] for i in issues}
    assert {"missing", "empty"} <= ids
    health.fix_all(man, w3, issues)
    assert (game_dir / "mods" / "modA" / "content" / "scripts" / "game" / "player.ws").exists()
    assert not (game_dir / "mods" / "empty").exists()
    reqs = {int(ord("A")): [{"mod_id": 999, "name": "Script Merger", "game_id": 952, "url": "u",
                             "notes": "", "external": False},
                            {"mod_id": 0, "name": "ext", "game_id": None, "url": "", "notes": "", "external": True}]}
    ri = health.requirement_issues(man, w3, reqs, 952)
    assert len(ri) == 1 and "Script Merger" in ri[0].title


def test_updates_and_filename_parsing():
    from decknxmods import updates
    from decknxmods.modmanager import InstalledMod
    assert updates.parse_archive_name("Cool Outfit-1496-3-1-0-1700000000.zip") == {
        "name": "Cool Outfit", "mod_id": 1496, "version": "3.1.0", "timestamp": 1700000000}
    assert updates.parse_archive_name("random.zip") is None
    assert updates.newer_version("1.10", "1.9") and not updates.newer_version("1.0", "1.0.0")
    files = [{"file_id": 1, "category": "OLD_VERSION", "date": 100, "version": "1.0", "primary": False},
             {"file_id": 2, "category": "MAIN", "date": 200, "version": "1.1", "primary": True}]
    assert updates.find_update(InstalledMod("k", "n", mod_id=1, file_id=2), files) is None
    up = updates.find_update(InstalledMod("k", "n", mod_id=1, file_id=1), files)
    assert up and up.latest_file["file_id"] == 2
    assert updates.find_update(InstalledMod("k", "n", mod_id=1, file_id=0, version="1.0"), files)


def test_disk_safety_and_rate_limiter(tmp_path, monkeypatch):
    from decknxmods import downloads
    monkeypatch.setattr(downloads, "free_bytes", lambda p: 3 * downloads.GIB)
    downloads.ensure_space(str(tmp_path), downloads.GIB, 2)        # 3 - 1 = 2 GiB left: ok
    with pytest.raises(downloads.DiskSafetyError):
        downloads.ensure_space(str(tmp_path), 2 * downloads.GIB, 2)
    import time
    rl = downloads.RateLimiter(lambda: 1000)
    t0 = time.monotonic()
    rl.consume(300)
    rl.consume(300)
    rl.consume(100)                                                # ~0.6 s of enforced delay
    assert time.monotonic() - t0 >= 0.5
    assert downloads.RateLimiter(lambda: 0).consume(10 ** 9) is None


def test_settings_adult_and_redaction(env):
    tmp, config, games, mm = env
    s = config.Settings()
    assert not s.show_adult
    s.adult_mode, s.nexus_adult = "profile", True
    assert s.show_adult
    s.nexus_adult = None
    assert not s.show_adult
    from decknxmods import log
    log.register_secret("SECRETKEY1234567890")
    assert "SECRET" not in log.redact("apikey: SECRETKEY1234567890 and ghp_abcdef123")


# ------------------------------------------------------------------ v0.3.0
def test_gfx_scaling_is_resolution_independent():
    pygame = pytest.importorskip("pygame")
    from decknxmods.ui import gfx
    old = gfx.SCALE
    try:
        gfx.set_scale(1.5)
        assert gfx.S(100) == 150
        assert gfx.R((10, 20, 100, 50)) == pygame.Rect(15, 30, 150, 75)
        assert gfx.to_logical((300, 150)) == (200, 100)
        # adjacent logical rects never leave a gap after scaling
        a, b = gfx.R((0, 0, 33, 10)), gfx.R((33, 0, 33, 10))
        assert a.right == b.left
        pygame.font.init()
        w1 = gfx.text_size("Download & Install", 20, True)[0]
        gfx.set_scale(1.0)
        w2 = gfx.text_size("Download & Install", 20, True)[0]
        assert abs(w1 - w2) <= 3          # logical text metrics are scale independent
    finally:
        gfx.set_scale(old)


def test_theme_colours_and_ascii_only_ui_strings():
    from decknxmods.ui import gfx
    assert gfx.BG == (13, 15, 18) and gfx.PANEL == (24, 27, 32) and gfx.LINE == (42, 47, 56)
    assert gfx.ACCENT == (217, 38, 169) and gfx.ACCENT_DIM == (176, 28, 136)
    import pathlib, re
    root = pathlib.Path(__file__).resolve().parent.parent / "decknxmods"
    bad = []
    for f in list(root.glob("*.py")) + list((root / "ui").glob("*.py")):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"[←-⇿■-◿…ąćęłńóśźż]", line):
                bad.append(f"{f.name}:{i}")
    assert not bad, f"arrows / ellipsis / Polish letters left in code: {bad}"


@pytest.mark.parametrize("size", ["1280x800", "1920x1200"])
def test_selftest_renders_at_native_sizes(tmp_path, size):
    import subprocess
    import sys
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", DECKNXMODS_SIZE=size,
               HOME=str(tmp_path), USERPROFILE=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / "c"),
               XDG_DATA_HOME=str(tmp_path / "d"), XDG_CACHE_HOME=str(tmp_path / "k"))
    r = subprocess.run([sys.executable, "-m", "decknxmods", "--selftest"], env=env, capture_output=True,
                       text=True, timeout=180)
    assert r.returncode == 0 and "selftest OK" in r.stdout, r.stdout + r.stderr


def test_set_api_key_cli_keeps_other_settings(env, monkeypatch):
    import io
    import json
    import sys
    _, config, _, _ = env
    config.atomic_write_json(config.SETTINGS_FILE, {"keep_archives": False, "parallel_downloads": 3})
    from decknxmods import app as appmod
    monkeypatch.setattr(sys, "stdin", io.StringIO("abcdefghijklmnopqrstuvwxyz012345\n"))
    assert appmod.main(["--set-api-key"]) == 0
    data = json.load(open(config.SETTINGS_FILE, encoding="utf-8"))
    assert data["api_key"].startswith("abcdef") and data["keep_archives"] is False
    assert data["parallel_downloads"] == 3
    monkeypatch.setattr(sys, "stdin", io.StringIO("tooshort\n"))
    assert appmod.main(["--set-api-key"]) == 1
    assert json.load(open(config.SETTINGS_FILE, encoding="utf-8"))["api_key"].startswith("abcdef")


def test_new_settings_defaults_and_validation(env):
    _, config, _, _ = env
    config.atomic_write_json(config.SETTINGS_FILE, {"download_ahead": 99, "touch_speed": 7})
    s = config.Settings.load()
    assert s.download_ahead == 2 and s.touch_speed == 1.0 and s.show_hints is True


def test_multiple_controllers_work_at_once():
    pygame = pytest.importorskip("pygame")
    from decknxmods.ui import input as inp
    m = inp.InputMapper()
    down = lambda iid, btn: pygame.event.Event(pygame.CONTROLLERBUTTONDOWN, button=btn, instance_id=iid)
    up = lambda iid, btn: pygame.event.Event(pygame.CONTROLLERBUTTONUP, button=btn, instance_id=iid)
    dpad_d, dpad_u = pygame.CONTROLLER_BUTTON_DPAD_DOWN, pygame.CONTROLLER_BUTTON_DPAD_UP
    assert m.handle(down(1, pygame.CONTROLLER_BUTTON_A)) == [inp.A]          # built-in pad
    assert m.handle(down(2, pygame.CONTROLLER_BUTTON_B)) == [inp.B]          # external pad
    assert m.handle(down(1, dpad_d)) == [inp.DOWN]
    assert m.handle(down(2, dpad_u)) == [inp.UP]
    m.handle(up(1, dpad_d))                                                  # releasing one pad ...
    assert m.held.get("dpad:2") == inp.UP and "dpad:1" not in m.held          # ... keeps the other's repeat
    m.handle(pygame.event.Event(pygame.JOYDEVICEREMOVED, instance_id=2))
    assert not any(k.startswith("dpad:2") for k in m.held)


def test_download_ahead_buffer(env):
    _, config, games, mm = env
    from decknxmods.downloads import DownloadManager, Task
    s = config.Settings.load()
    s.download_ahead, s.unpack_ahead = 2, True
    dm = DownloadManager(lambda: None, mm.ModManager(s), s)
    g = games.load_games()[0]
    waiting = [Task(game=g, name=f"m{i}") for i in range(2)]
    for t in waiting:
        t.state = "waiting"
    dm.tasks += waiting[:1]
    assert not dm._buffer_full()
    dm.tasks += waiting[1:]
    assert dm._buffer_full()
    s.unpack_ahead = False
    assert not dm._buffer_full()


def test_report_is_anonymised(env, monkeypatch):
    tmp, config, _, _ = env
    from decknxmods import log
    log.register_identity("CoolNexusUser")
    log.register_secret("SECRETKEY1234567890")
    out = log.redact(f"{tmp}/DeckNxMods and CoolNexusUser used SECRETKEY1234567890")
    assert "CoolNexusUser" not in out and "SECRETKEY" not in out and str(tmp) not in out


def test_english_helpers():
    from decknxmods.nexus import files_pl, human_count
    assert files_pl(1) == "1 file" and files_pl(5) == "5 files"
    assert human_count(874_400) == "874k" and human_count(3_100) == "3.1k" and human_count(2_500_000) == "2.5M"


# ------------------------------------------------------------------ v0.4.0
CATALOG_APPIDS = {
    "residentevil42023": "2050650", "cyberpunk2077": "1091500", "baldursgate3": "1086940",
    "skyrimspecialedition": "489830", "fallout4": "377160", "starfield": "1716740", "hogwartslegacy": "990080",
    "eldenring": "1245620", "reddeadredemption2": "1174180", "stardewvalley": "413150",
    "monsterhunterworld": "582010", "palworld": "1623730", "sekiro": "814380",
    "finalfantasy7remake": "1462040", "clairobscurexpedition33": "1903340",
    "bayonetta": "460790", "nierautomata": "524220", "liesofp": "1627720", "blackmythwukong": "2358720",
    "monsterhunterrise": "1446780",
}


def test_catalog_contents(env):
    _, _, games, _ = env
    cat = {g.id: g for g in games.catalog_games()}
    assert {k: v.steam_appid for k, v in cat.items()} == CATALOG_APPIDS
    assert all(g.nexus_domain == g.id and g.mod_path for g in cat.values())
    assert cat["skyrimspecialedition"].shared_mod_dir and cat["fallout4"].shared_mod_dir
    assert cat["baldursgate3"].prefix_root


def _fake_library(tmp_path, apps):
    lib = tmp_path / "Steam" / "steamapps"
    (lib / "common").mkdir(parents=True)
    for appid, d in apps.items():
        (lib / "common" / d).mkdir()
        (lib / f"appmanifest_{appid}.acf").write_text(
            '"AppState"\n{\n "appid" "%s"\n "installdir" "%s"\n}\n' % (appid, d), encoding="utf-8")
    return str(lib)


def test_catalog_autodetect_from_steam(env):
    tmp, _, games, _ = env
    lib = _fake_library(tmp, {"2050650": "RESIDENT EVIL 4 BIOHAZARD RE4", "1091500": "Cyberpunk 2077"})
    ids = {g.id for g in games.load_games([lib])}
    assert {"stellarblade", "witcher3", "residentevil42023", "cyberpunk2077"} <= ids
    assert "skyrimspecialedition" not in ids                      # not installed -> not listed
    everything = {g.id for g in games.load_games([lib], show_all=True)}
    assert set(CATALOG_APPIDS) <= everything
    re4 = next(g for g in games.load_games([lib]) if g.id == "residentevil42023")
    assert re4.game_dir([lib]).endswith("RESIDENT EVIL 4 BIOHAZARD RE4")


def test_prefix_root_game_dir(env):
    tmp, _, games, _ = env
    lib = _fake_library(tmp, {"1086940": "Baldurs Gate 3"})
    bg3 = next(g for g in games.catalog_games() if g.id == "baldursgate3")
    assert bg3.game_dir([lib]) is None                              # prefix not created yet
    pfx = tmp / "Steam" / "steamapps" / "compatdata" / "1086940" / "pfx" / "drive_c" / "users" / "steamuser" \
        / "AppData" / "Local" / "Larian Studios" / "Baldur's Gate 3"
    pfx.mkdir(parents=True)
    assert bg3.game_dir([lib]) == str(pfx)


def test_shared_mod_dir_is_never_wiped_or_scanned(env):
    tmp, _, games, mm = env
    lib = _fake_library(tmp, {"489830": "Skyrim Special Edition"})
    root = tmp / "Steam" / "steamapps" / "common" / "Skyrim Special Edition"
    (root / "Data").mkdir()
    (root / "Data" / "Skyrim.esm").write_text("base game")
    g = next(x for x in games.load_games([lib]) if x.id == "skyrimspecialedition")
    import decknxmods.config as config
    s = config.Settings.load()
    s.extra_library_paths = [lib]
    m = mm.ModManager(s)
    assert m.scan_unmanaged(g) == []                                # base files are not "hand-installed mods"
    m.reset_modding(g)
    assert (root / "Data" / "Skyrim.esm").exists()


def test_root_mod_path_layout(env):
    _, _, games, mm = env
    g = games.GameProfile.from_dict({"id": "x", "name": "X", "nexus_domain": "x", "mod_path": "",
                                     "install_mode": "root"})
    assert mm.plan_layout(["natives/a.bin", "dinput8.dll"], g, "mod") == {"natives/a.bin": "natives/a.bin",
                                                                       "dinput8.dll": "dinput8.dll"}


def test_collection_refs():
    from decknxmods.nexus import parse_collection_ref
    assert parse_collection_ref("https://www.nexusmods.com/games/residentevil42023/collections/cdj7fh") == \
        ("cdj7fh", "residentevil42023")
    assert parse_collection_ref("https://next.nexusmods.com/residentevil42023/collections/CDJ7FH?tab=mods") == \
        ("cdj7fh", "residentevil42023")
    assert parse_collection_ref("cdj7fh") == ("cdj7fh", None)
    assert parse_collection_ref("not a collection!") == (None, None)


def _collection_payload():
    return {"slug": "abc123", "name": "Test Collection", "user": {"name": "Author"},
            "game": {"domainName": "residentevil42023", "name": "RE4", "id": 5195},
            "description": "[b]Hello[/b]", "endorsements": 3, "totalDownloads": 10,
            "latestPublishedRevision": {
                "revisionNumber": 2, "modCount": 2, "totalSize": "3000", "downloadLink": "/v2/x",
                "modFiles": [
                    {"fileId": 11, "version": "1.0", "optional": False,
                     "file": {"modId": 1, "name": "A", "version": "1.0", "sizeInBytes": "1000",
                              "mod": {"name": "Mod A", "author": "au", "thumbnailUrl": "t"}}},
                    {"fileId": 22, "version": "2.0", "optional": True,
                     "file": {"modId": 2, "name": "B", "version": "2.0", "sizeInBytes": "2000",
                              "mod": {"name": "Mod B", "uploader": {"name": "up"}}}}]}}


def test_collection_normalisation_and_manifest_merge():
    from decknxmods import collections as cols
    from decknxmods.nexus import _norm_collection
    col = _norm_collection(_collection_payload(), full=True)
    assert (col["name"], col["author"], col["mod_count"], col["size"], col["revision"]) == \
        ("Test Collection", "Author", 2, 3000, 2)
    assert [(m["mod_id"], m["file_id"], m["optional"]) for m in col["mods"]] == [(1, 11, False), (2, 22, True)]
    assert [m["mod_id"] for m in cols.selected_mods(col, False)] == [1]
    manifest = {"mods": [{"source": {"modId": 1, "fileId": 11}, "choices": {"type": "fomod", "options": [
        {"name": "Step", "groups": [{"name": "G", "choices": [{"name": "P", "idx": 0}]}]}]}}]}
    assert cols.merge_manifest(col, manifest) == 1
    assert col["mods"][0]["choices"][0]["name"] == "Step" and col["mods"][1]["choices"] is None


def test_collection_registry_grouping_and_toggle(env):
    _, config, games, mm = env
    from decknxmods import collections as cols
    from decknxmods.modmanager import InstalledMod
    from decknxmods.nexus import _norm_collection
    g = next(x for x in games.load_games() if x.id == "stellarblade")
    m = mm.ModManager(config.Settings.load())
    col = _norm_collection(_collection_payload(), full=True)
    m._save(g, [InstalledMod(key="1-11", name="Mod A", mod_id=1, file_id=11, enabled=False, installed_at=1),
                InstalledMod(key="9-9", name="Loose", mod_id=9, file_id=9, installed_at=2)])
    assert cols.register(m, g, col, col["mods"]) == 1               # existing install gets tagged
    assert m.collections(g)["abc123"]["total"] == 2
    assert [x.key for x in m.collection_mods(g, "abc123")] == ["1-11"]
    st = cols.status(m, g, col)
    assert st[(1, 11)] == "installed" and st[(2, 22)] == "missing"
    tasks = cols.build_tasks(m, g, col, col["mods"])
    assert [(t.mod_id, t.file_id, t.collection, t.unattended) for t in tasks] == [(2, 22, "abc123", True)]
    m.collections(g)                                               # registry survives later saves
    m._save(g, m.list(g))
    assert "abc123" in m.collections(g)
    assert m.uninstall_collection(g, "abc123") == 1
    assert [x.key for x in m.list(g)] == ["9-9"] and "abc123" not in m.collections(g)


def test_fomod_choices_replay(tmp_path):
    from decknxmods import fomod
    cfg = fomod.FomodConfig(name="T", image="", required=[], conditional=[], steps=[
        fomod.Step("Pick", None, [fomod.Group("Outfit", "SelectExactlyOne", [
            fomod.Plugin("Red"), fomod.Plugin("Blue"), fomod.Plugin("Green")])]),
        fomod.Step("Extras", None, [fomod.Group("More", "SelectAny", [fomod.Plugin("X"), fomod.Plugin("Y")])])])
    w = fomod.FomodWizard(cfg, str(tmp_path))
    n = w.apply_choices([{"name": "Pick", "groups": [{"name": "Outfit", "choices": [{"name": "Blue", "idx": 1}]}]},
                         {"name": "Extras", "groups": [{"name": "More", "choices": [{"name": "Y", "idx": 1}]}]}])
    assert n == 2 and w.done
    assert w.option_names() == ["Blue", "Y"]


def test_task_replays_collection_choices(env):
    tmp, config, games, mm = env
    from types import SimpleNamespace
    from decknxmods.downloads import DownloadManager, Task
    s = config.Settings.load()
    dm = DownloadManager(lambda: None, mm.ModManager(s), s)
    g = games.load_games()[0]
    seen = {}
    wiz = SimpleNamespace(apply_choices=lambda ch: seen.setdefault("choices", ch), auto=lambda: "SELECTION")
    prepared = SimpleNamespace(kind="fomod", wizard=wiz, default_selection=lambda: "DEFAULT")
    t = Task(game=g, name="m", unattended=True, fomod_choices=[{"name": "S"}])
    assert dm._choose(t, prepared) == "SELECTION" and seen["choices"] == [{"name": "S"}]
    t2 = Task(game=g, name="m", unattended=True)
    assert dm._choose(t2, SimpleNamespace(kind="variants", default_selection=lambda: "DEFAULT")) == "DEFAULT"


def test_mod_gallery_and_author_fields():
    from decknxmods.nexus import _norm_mod, fmt_date, gallery_urls, vtag
    mod = _norm_mod({"modId": 5, "name": "N", "author": "Au", "uploader": {"name": "Up"}, "version": "1",
                     "updatedAt": "2026-05-17T19:12:46Z", "createdAt": "2025-06-02T00:00:00Z",
                     "pictureUrl": "https://staticdelivery.nexusmods.com/mods/1/images/5/5-1-2.jpg",
                     "thumbnailLargeUrl": "https://images.nexusmods.com/mod-images/1/t/large/5/5-1-2.jpg",
                     "description": "[img]https://i.ibb.co/x/shot1.png[/img] <img src='https://i.ibb.co/x/shot2.jpg'> "
                                    "[img]https://i.postimg.cc/p/patreon-button.png[/img]"})
    assert (mod["author"], mod["uploader"], fmt_date(mod["updated"]), fmt_date(mod["created"])) == \
        ("Au", "Up", "2026-05-17", "2025-06-02")
    urls = gallery_urls(mod)
    assert urls[0].startswith("https://images.nexusmods.com") and "shot1.png" in urls[1] and "shot2.jpg" in urls[2]
    assert len(urls) == 3                                          # duplicate main picture and donation button dropped
    assert vtag("1.2") == "v1.2" and vtag("v1.2") == "v1.2" and vtag("") == ""


def test_bug_report_labels():
    from decknxmods.nexus import bug_dict
    assert bug_dict("t", "open")["status"] == "Open"
    assert bug_dict("t", "closed", "fixed")["status"] == "Fixed"
    assert bug_dict("t", "closed", "not_a_bug")["status"] == "Not a bug"


def test_steam_keyboard_launch(monkeypatch):
    from decknxmods import osk
    calls = []
    monkeypatch.setattr(osk.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(osk.shutil, "which", lambda n: "/usr/bin/" + n if n in ("steam", "xdg-open") else None)
    monkeypatch.setattr(osk, "_last_call", 0.0)
    assert osk.open_keyboard() is True
    assert calls[-1] == ["steam", "-ifrunning", "steam://open/keyboard"]
    monkeypatch.setattr(osk.shutil, "which", lambda n: "/usr/bin/xdg-open" if n == "xdg-open" else None)
    osk.close_keyboard()
    assert calls[-1] == ["xdg-open", "steam://close/keyboard"]
    monkeypatch.setenv("SteamGamepadUI", "1")
    assert osk.gaming_mode()
    monkeypatch.delenv("SteamGamepadUI")
    monkeypatch.delenv("GAMESCOPE_WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    assert not osk.gaming_mode()


def test_text_dialog_takes_typed_text_and_enter():
    pygame = pytest.importorskip("pygame")
    from types import SimpleNamespace
    from decknxmods.ui import base
    got = []
    app = SimpleNamespace(inputs=SimpleNamespace(text_mode=False), toast=lambda *a, **k: None,
                          pop=lambda s: got.append("closed"))
    d = base.TextInputDialog(app, "Search", "ab", got.append)
    d.handle_text("cd")
    d.handle_key(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_BACKSPACE, mod=0))
    d.handle_key(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0))
    assert "abc" in got


# ------------------------------------------------------------------ v0.5.0
def _pak_game(games):
    return next(g for g in games.load_games() if g.id == "stellarblade")


def test_conflict_index_marks_winners(env):
    _, config, games, mm = env
    from decknxmods import health
    from decknxmods.modmanager import InstalledMod
    g = _pak_game(games)
    m = mm.ModManager(config.Settings.load())
    base = "SB/Content/Paks/~mods/%03d_%s/"
    m._save(g, [InstalledMod(key="a", name="A", files=[base % (1, "A") + "x.pak", base % (1, "A") + "only_a.pak"]),
                InstalledMod(key="b", name="B", files=[base % (2, "B") + "x.pak"]),
                InstalledMod(key="c", name="C", files=[base % (3, "C") + "z.pak"]),
                InstalledMod(key="d", name="D", enabled=False, files=[base % (4, "D") + "x.pak"])])
    idx = health.conflict_index(m, g)
    assert set(idx) == {"a", "b"}                                   # C is clean, D is disabled
    assert idx["a"]["files"] == 1 and idx["a"]["with"] == ["B"]
    assert (idx["a"]["wins"], idx["a"]["loses"]) == (0, 1)          # .pak: the later mod wins
    assert (idx["b"]["wins"], idx["b"]["loses"]) == (1, 0)


def test_fix_all_explains_manual_issues():
    from decknxmods import health
    issues = [health.Issue("conflict:a|b", "warn", "Conflict: a <-> b"),
              health.Issue("req:1:2", "warn", "needs X"),
              health.Issue("unmanaged", "info", "hand mods", fix="adopt")]
    text = health.describe_manual(issues)
    assert "1 file conflict" in text and "1 missing requirement" in text and "Load Order" in text
    assert health.describe_manual([issues[2]]) == ""


def test_download_queue_survives_restart_and_prunes(env, tmp_path):
    _, config, games, mm = env
    from decknxmods.downloads import DownloadManager, Task
    s = config.Settings.load()
    dm = DownloadManager(lambda: None, mm.ModManager(s), s)
    g = games.load_games()[0]
    t1 = Task(game=g, name="pending", mod_id=7, file_id=9, file_name="a.zip", collection="slug", unattended=True)
    t1.state = "queued"
    t2 = Task(game=g, name="finished")
    t2.state, t2.finished_at = "done", 1.0
    t3 = Task(game=g, name="downloading", mod_id=8, file_id=10)
    t3.state = "downloading"
    dm.tasks = [t1, t2, t3]
    path = str(tmp_path / "queue.json")
    assert dm.save_queue(path) == 2                                 # the finished task is not saved
    dm.tasks = []
    dm._q = type(dm._q)()                                           # stop the workers from touching the tasks
    assert dm.restore_queue(path, games.load_games()) == 2
    assert {(t.name, t.mod_id, t.collection, t.unattended) for t in dm.tasks} == {
        ("pending", 7, "slug", True), ("downloading", 8, "", False)}
    assert not os.path.exists(path)
    done = Task(game=g, name="old")
    done.state, done.finished_at = "done", 100.0
    fresh = Task(game=g, name="new")
    fresh.state, fresh.finished_at = "done", 1000.0
    err = Task(game=g, name="err")
    err.state, err.finished_at = "error", 100.0
    dm.tasks = [done, fresh, err]
    assert dm.prune_finished(max_age=20, now=1005.0) == 1 and [t.name for t in dm.tasks] == ["new", "err"]
    dm.clear_finished()
    assert dm.tasks == []


def test_menu_dialog_scrolls_with_wheel_and_pad():
    pygame = pytest.importorskip("pygame")
    from types import SimpleNamespace
    from decknxmods.ui import base, input as inp
    app = SimpleNamespace(inputs=SimpleNamespace(text_mode=False), pop=lambda s: None)
    d = base.MenuDialog(app, "T", [(f"item {i}", None) for i in range(30)])
    d.on_wheel(-1)                                                  # mouse wheel down
    assert d.scroll >= 1 and d.scroll <= d.sel <= d.scroll + d.VISIBLE - 1
    before = d.scroll
    d.on_drag(0, -200)                                              # finger drag up
    assert d.scroll > before
    d.handle_action(inp.RB)
    assert d.scroll > before + 3
    d.on_wheel(10)
    assert d.scroll >= 0


def test_game_screen_search_opens_ids_and_links(env):
    pytest.importorskip("pygame")
    from types import SimpleNamespace
    from decknxmods.ui import gamescreen
    pushed = []
    g = SimpleNamespace(nexus_domain="residentevil42023", name="RE4", id="re4")
    fake = SimpleNamespace(game=g, app=SimpleNamespace(push=pushed.append, games=[g], toast=lambda *a, **k: None,
                                                       client=None),
                           _open_mod=lambda *a, **k: pushed.append(("mod",) + a),
                           open_collection_ref=lambda t: pushed.append(("col", t)),
                           _probe_collection=lambda slug, t: pushed.append(("probe", slug)))
    so = lambda t: gamescreen.GameScreen.smart_open(fake, t)       # noqa: E731
    assert so("1496") and pushed[-1] == ("mod", 1496)
    assert so("https://www.nexusmods.com/residentevil42023/mods/467?tab=files") and pushed[-1] == ("mod", 467,
                                                                                                    "residentevil42023")
    assert so("https://www.nexusmods.com/games/residentevil42023/collections/cdj7fh") and pushed[-1][0] == "col"
    assert so("cdj7fh") and pushed[-1] == ("probe", "cdj7fh")
    assert not so("outfit") and not so("hair mod")


def test_install_script_shows_key_preview():
    src = open(os.path.join(os.path.dirname(__file__), "..", "packaging", "install.sh"), encoding="utf-8").read()
    assert "read -r -s" not in src                                   # the key is visible while pasting
    assert 'API_KEY="${API_KEY//[[:space:]]/}"' in src and "Received $n characters" in src


# ------------------------------------------------------------------ v0.5.1
def test_mod_profiles_switch_state_and_order(env):
    _, config, games, mm = env
    from decknxmods.modmanager import InstalledMod
    g = _pak_game(games)
    m = mm.ModManager(config.Settings.load())
    m._save(g, [InstalledMod(key=k, name=k.upper(), enabled=on) for k, on in
                (("a", True), ("b", True), ("c", False))])
    m.save_profile(g, "Full")
    m.save_profile(g, "  Lite ")
    assert set(m.profiles(g)) == {"Full", "Lite"}
    m._save(g, [InstalledMod(key=k, name=k.upper(), enabled=on) for k, on in
                (("c", True), ("a", False), ("b", False))])     # user changed everything
    m.enable = lambda game, key: m._save(game, [InstalledMod(**{**x.__dict__, "enabled": True if x.key == key else x.enabled})
                                                for x in m.list(game)])
    m.disable = lambda game, key: m._save(game, [InstalledMod(**{**x.__dict__, "enabled": False if x.key == key else x.enabled})
                                                 for x in m.list(game)])
    assert m.apply_profile(g, "Full") == (2, 1)
    assert [(x.key, x.enabled) for x in m.list(g)] == [("a", True), ("b", True), ("c", False)]
    assert "Full" in m.profiles(g)                                   # profiles survive later saves
    m.delete_profile(g, "Lite")
    assert set(m.profiles(g)) == {"Full"}
    with pytest.raises(KeyError):
        m.apply_profile(g, "Missing")
    with pytest.raises(ValueError):
        m.save_profile(g, "  ")


def test_export_mod_list(env, tmp_path):
    _, config, games, mm = env
    from decknxmods.modmanager import InstalledMod
    g = _pak_game(games)
    m = mm.ModManager(config.Settings.load())
    m._save(g, [InstalledMod(key="1", name="First", mod_id=12, version="v1.2", enabled=True),
                InstalledMod(key="2", name="Hand made", enabled=False, external=True)])
    path = m.export_list(g, str(tmp_path), engine="Unreal Engine")
    assert os.path.basename(path) == "stellarblade_modlist.txt"
    text = open(path, encoding="utf-8").read()
    assert "Mods: 2 (1 enabled, 1 disabled)" in text and "Unreal Engine" in text
    assert "1. [Enabled ] First  -  v1.2  -  Nexus ID 12 (https://www.nexusmods.com/stellarblade/mods/12)" in text
    assert "2. [Disabled] Hand made  -  not from Nexus (added by hand)" in text


def test_engine_detection(tmp_path):
    from decknxmods import engine
    ue = tmp_path / "ue"
    (ue / "Proj" / "Content" / "Paks" / "LogicMods").mkdir(parents=True)
    (ue / "Proj" / "Content" / "Paks" / "game.pak").write_text("x")
    d = engine.detect(str(ue))
    assert d["engine"] == "unreal" and d["mod_path"] == "Proj/Content/Paks/~mods"
    assert d["load_order"] == "pak_prefix" and d["logic_mods"] == "Proj/Content/Paks/LogicMods"
    un = tmp_path / "unity"
    (un / "Game_Data" / "Managed").mkdir(parents=True)
    assert engine.detect(str(un))["mod_path"] == "BepInEx/plugins"
    re_ = tmp_path / "re"
    re_.mkdir()
    (re_ / "re_chunk_000.pak").write_text("x")
    d = engine.detect(str(re_))
    assert d["engine"] == "re_engine" and d["mod_path"] == "natives/STM" and d["install_mode"] == "root"
    assert engine.detect(str(tmp_path / "nothing")) is None


def test_engine_refine_keeps_working_setups(env, tmp_path):
    _, _, games, _ = env
    from decknxmods import engine
    root = tmp_path / "g"
    (root / "Proj" / "Content" / "Paks").mkdir(parents=True)
    g = games.GameProfile.from_dict({"id": "x", "name": "X", "mod_path": "mods"})
    assert engine.refine(g, str(root)) and g.mod_path == "Proj/Content/Paks/~mods" and g.engine == "unreal"
    g2 = games.GameProfile.from_dict({"id": "y", "name": "Y", "mod_path": "Custom"})
    (root / "Custom").mkdir()
    assert not engine.refine(g2, str(root)) and g2.mod_path == "Custom" and g2.engine == "unreal"
    assert "engine" not in g.to_dict()


def test_file_picker_listing_and_navigation(tmp_path):
    pygame = pytest.importorskip("pygame")
    from types import SimpleNamespace
    from decknxmods.ui import extra, input as inp
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.zip").write_text("x")
    (tmp_path / "b.7z").write_text("x")
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / ".hidden.zip").write_text("x")
    rows, err = extra.list_folder(str(tmp_path))
    assert not err and [r["name"] for r in rows] == ["sub", "a.zip", "b.7z"]
    assert "notes.txt" in [r["name"] for r in extra.list_folder(str(tmp_path), archives_only=False)[0]]
    picked = []
    app = SimpleNamespace(pop=lambda s: None, inputs=SimpleNamespace(text_mode=False))
    fp = extra.FilePicker(app, str(tmp_path), picked.append)
    fp.handle_action(inp.A)                                         # first row is the folder
    assert fp.path.endswith("sub")
    fp.handle_action(inp.X)                                         # up again, selection returns to "sub"
    assert fp.path == str(tmp_path) and fp.rows[fp.sel]["name"] == "sub"
    fp.handle_action(inp.DOWN)
    fp.handle_action(inp.A)
    assert picked == [str(tmp_path / "a.zip")]


# ------------------------------------------------------------------ v0.5.2
def test_backup_roundtrip_and_secrets(env, tmp_path):
    _, config, _, _ = env
    import json
    import zipfile
    from decknxmods import backup
    importlib.reload(backup)
    os.makedirs(config.INSTALLED_DIR, exist_ok=True)
    s = config.Settings.load()
    s.api_key, s.parallel_downloads = "SECRET-KEY-1234567890", 3
    s.save()
    config.atomic_write_json(os.path.join(config.CONFIG_DIR, "games.json"), {"games": [{"id": "g"}]})
    config.atomic_write_json(os.path.join(config.INSTALLED_DIR, "stellarblade.json"),
                             {"mods": [], "profiles": {"Lite": {"enabled": [], "order": []}}})
    safe = backup.export_backup(str(tmp_path / "safe.zip"))
    full = backup.export_backup(str(tmp_path / "full.zip"), include_secrets=True)
    names = zipfile.ZipFile(safe).namelist()
    assert {"config/settings.json", "config/games.json", "installed/stellarblade.json", "backup.json"} <= set(names)
    assert json.loads(zipfile.ZipFile(safe).read("config/settings.json"))["api_key"] == ""
    assert json.loads(zipfile.ZipFile(full).read("config/settings.json"))["api_key"] == "SECRET-KEY-1234567890"
    s.parallel_downloads, s.api_key = 1, "NEW-KEY-0987654321XYZ"
    s.save()
    os.remove(os.path.join(config.CONFIG_DIR, "games.json"))
    assert backup.import_backup(safe, keep_current_secrets=True) >= 3
    got = config.Settings.load()
    assert got.parallel_downloads == 3 and got.api_key == "NEW-KEY-0987654321XYZ"      # key kept
    assert os.path.exists(os.path.join(config.CONFIG_DIR, "games.json"))
    backup.import_backup(full, keep_current_secrets=False)
    assert config.Settings.load().api_key == "SECRET-KEY-1234567890"


def test_backup_rejects_bad_files_and_traversal(env, tmp_path):
    import zipfile
    from decknxmods import backup
    importlib.reload(backup)
    junk = tmp_path / "x.zip"
    junk.write_text("not a zip")
    with pytest.raises(ValueError):
        backup.import_backup(str(junk))
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("backup.json", "{}")
        z.writestr("config/../../escaped.txt", "x")
    backup.import_backup(str(evil))
    assert not (tmp_path / "escaped.txt").exists()
    assert not os.path.exists(os.path.join(os.path.dirname(env[1].CONFIG_DIR), "escaped.txt"))


def test_nxm_registration_files(env, monkeypatch, tmp_path):
    from decknxmods import nxm_register
    entry = nxm_register.desktop_entry("/opt/DeckNxMods/DeckNxMods")
    assert 'Exec="/opt/DeckNxMods/DeckNxMods" --nxm %u' in entry
    assert "MimeType=x-scheme-handler/nxm;" in entry
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    calls = []
    monkeypatch.setattr(nxm_register.shutil, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(nxm_register.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    path = nxm_register.register("/x/DeckNxMods")
    assert path == str(tmp_path / "applications" / "decknxmods.desktop") and os.path.isfile(path)
    assert ["xdg-mime", "default", "decknxmods.desktop", "x-scheme-handler/nxm"] in calls


def test_cli_nxm_flag_queues_link(env, monkeypatch):
    import decknxmods.app as app_mod
    from decknxmods import nxm
    queued = []
    monkeypatch.setattr(nxm, "enqueue", queued.append)
    monkeypatch.setattr(nxm, "acquire_instance_lock", lambda: False)     # "already running": hand over and exit
    assert app_mod.main(["--nxm", "nxm://stellarblade/mods/5/files/9?key=a&expires=1"]) == 0
    assert queued == ["nxm://stellarblade/mods/5/files/9?key=a&expires=1"]


def test_install_script_registers_nxm():
    src = open(os.path.join(os.path.dirname(__file__), "..", "packaging", "install.sh"), encoding="utf-8").read()
    assert 'Exec="$BIN" --nxm %u' in src and "x-scheme-handler/nxm;" in src


# ------------------------------------------------------------------ v0.5.3
def test_make_winner_reorders_for_pak_and_witcher(env):
    _, config, games, mm = env
    from decknxmods.modmanager import InstalledMod
    g = _pak_game(games)
    m = mm.ModManager(config.Settings.load())
    m.apply_order = lambda game: ""
    m._save(g, [InstalledMod(key=k, name=k) for k in "abcd"])
    assert m.make_winner(g, "a", ["b", "c"]) == 2                  # .pak: later wins -> after c
    assert [x.key for x in m.list(g)] == ["b", "c", "a", "d"]
    assert m.make_winner(g, "a", ["b", "c"]) == 0                  # already wins
    w3 = games.GameProfile.from_dict({"id": "w", "name": "W", "load_order": "witcher3", "mod_path": "mods"})
    m._save(w3, [InstalledMod(key=k, name=k) for k in "abc"])
    assert m.make_winner(w3, "c", ["a", "b"]) == 2                 # Witcher 3: higher in the list wins
    assert [x.key for x in m.list(w3)] == ["c", "a", "b"]


def test_triggers_page_and_right_stick_scrolls():
    pygame = pytest.importorskip("pygame")
    from decknxmods.ui import input as inp
    im = inp.InputMapper()
    ev = pygame.event.Event(pygame.CONTROLLERAXISMOTION, instance_id=1, axis=pygame.CONTROLLER_AXIS_TRIGGERRIGHT,
                            value=32000)
    assert im.handle(ev) == [inp.PGDN]
    ev = pygame.event.Event(pygame.CONTROLLERAXISMOTION, instance_id=1, axis=pygame.CONTROLLER_AXIS_TRIGGERLEFT,
                            value=32000)
    assert im.handle(ev) == [inp.PGUP]
    ev = pygame.event.Event(pygame.CONTROLLERAXISMOTION, instance_id=1, axis=pygame.CONTROLLER_AXIS_RIGHTY,
                            value=30000)
    assert im.handle(ev) == [] and im.stick_y() > 0.9
    ev.value = 2000
    im.handle(ev)
    assert im.stick_y() == 0.0                                      # dead zone


def test_list_screen_pages_and_choose_winner_menu(env):
    pytest.importorskip("pygame")
    from types import SimpleNamespace
    from decknxmods.ui import gamescreen, input as inp
    pushed = []
    mods = [SimpleNamespace(key=k, name=k.upper(), enabled=True) for k in "ab"]
    fake = SimpleNamespace(
        focus_tabs=False, list_sel=0, grid=SimpleNamespace(view_h=480), tab_id="mine",
        is_list_tab=lambda: True, _list_rows=lambda: list(range(300)),
        game=SimpleNamespace(), app=SimpleNamespace(push=pushed.append, mods=SimpleNamespace(
            list=lambda g: mods, orderable=lambda g: True)))
    gamescreen.GameScreen.page(fake, 1)
    assert fake.list_sel == 4
    gamescreen.GameScreen.page(fake, -1)
    assert fake.list_sel == 0
    issue = SimpleNamespace(data={"mods": ["A", "B"]})
    gamescreen.GameScreen.choose_winner(fake, issue)
    labels = [i[0] for i in pushed[0].items]
    assert labels[:2] == ["Keep: A", "Keep: B"] and "Show them in Load Order" in labels


# ------------------------------------------------------------------ v0.5.4
def _fake_release(tmp_path, version="9.9.9", payload=b"NEW BINARY"):
    import hashlib
    import tarfile
    pkg = tmp_path / "pkg" / f"DeckNxMods-{version}-steamos-x86_64"
    (pkg / "DeckNxMods" / "bin").mkdir(parents=True)
    (pkg / "DeckNxMods" / "DeckNxMods").write_bytes(payload)
    (pkg / "DeckNxMods" / "bin" / "7zz").write_bytes(b"7z")
    (pkg / "install.sh").write_text("#!/bin/sh\n")
    tar = tmp_path / f"{pkg.name}.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        t.add(pkg, arcname=pkg.name)
    digest = hashlib.sha256(tar.read_bytes()).hexdigest()
    sha = tmp_path / (tar.name + ".sha256")
    sha.write_text(f"{digest}  {tar.name}\n")
    return tar, sha, digest


def test_sha256_helpers(tmp_path):
    from decknxmods import selfupdate
    f = tmp_path / "x.bin"
    f.write_bytes(b"hello")
    good = "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
    assert selfupdate.sha256_of(str(f)) == good
    assert selfupdate.parse_sha_text(f"{good.upper()}  DeckNxMods-1.tar.gz\n") == good
    assert selfupdate.parse_sha_text(f"{'0' * 64}  other.tar.gz\n{good}  mine.tar.gz\n", "mine.tar.gz") == good
    selfupdate.verify(str(f), good)
    with pytest.raises(selfupdate.UpdateError):
        selfupdate.verify(str(f), "0" * 64)
    with pytest.raises(selfupdate.UpdateError):
        selfupdate.parse_sha_text("not a checksum")


def test_self_update_replaces_app_but_keeps_user_data(env, tmp_path, monkeypatch):
    _, config, _, _ = env
    from decknxmods import selfupdate
    importlib.reload(selfupdate)
    tar, sha, digest = _fake_release(tmp_path)
    s = config.Settings.load()
    s.api_key, s.github_token = "KEEP-ME-1234567890-ABCDEF", "ghp_token"
    s.save()
    os.makedirs(config.INSTALLED_DIR, exist_ok=True)
    reg = os.path.join(config.INSTALLED_DIR, "stellarblade.json")
    open(reg, "w").write('{"mods": [], "profiles": {"Lite": {}}}')
    app = tmp_path / "data" / "app"
    app.mkdir(parents=True)
    (app / "DeckNxMods").write_bytes(b"OLD")
    (app / "stale.so").write_bytes(b"old lib")
    before_cfg = open(config.SETTINGS_FILE).read()
    files = {"u1": tar, "u2": sha}
    monkeypatch.setattr(selfupdate, "download", lambda asset, dest, token="", progress=None:
                        (open(dest, "wb").write(open(files[asset["url"]], "rb").read()), dest)[1])
    info = {"latest": "9.9.9", "asset": {"name": tar.name, "url": "u1"}, "sha_asset": {"name": sha.name, "url": "u2"}}
    selfupdate.perform(info, target=str(app))
    assert (app / "DeckNxMods").read_bytes() == b"NEW BINARY" and (app / "bin" / "7zz").exists()
    assert not (app / "stale.so").exists() and not os.path.exists(str(app) + ".old")
    assert open(config.SETTINGS_FILE).read() == before_cfg                       # API key / token untouched
    assert open(reg).read() == '{"mods": [], "profiles": {"Lite": {}}}'
    assert config.Settings.load().api_key == "KEEP-ME-1234567890-ABCDEF"


def test_self_update_rejects_bad_checksum_and_changes_nothing(env, tmp_path, monkeypatch):
    from decknxmods import selfupdate
    importlib.reload(selfupdate)
    tar, sha, _ = _fake_release(tmp_path)
    sha.write_text(f"{'1' * 64}  {tar.name}\n")                                  # wrong digest
    app = tmp_path / "app"
    app.mkdir()
    (app / "DeckNxMods").write_bytes(b"OLD")
    files = {"u1": tar, "u2": sha}
    monkeypatch.setattr(selfupdate, "download", lambda asset, dest, token="", progress=None:
                        (open(dest, "wb").write(open(files[asset["url"]], "rb").read()), dest)[1])
    info = {"latest": "9.9.9", "asset": {"name": tar.name, "url": "u1"}, "sha_asset": {"name": sha.name, "url": "u2"}}
    with pytest.raises(selfupdate.UpdateError, match="SHA-256"):
        selfupdate.perform(info, target=str(app))
    assert (app / "DeckNxMods").read_bytes() == b"OLD"
    with pytest.raises(selfupdate.UpdateError, match=".sha256"):
        selfupdate.perform({"latest": "9", "asset": info["asset"], "sha_asset": None}, target=str(app))


def test_self_update_refuses_data_folders_and_unsafe_tar(env, tmp_path):
    _, config, _, _ = env
    import tarfile
    from decknxmods import selfupdate
    importlib.reload(selfupdate)
    payload = tmp_path / "p"
    payload.mkdir()
    (payload / "DeckNxMods").write_bytes(b"x")
    with pytest.raises(selfupdate.UpdateError):
        selfupdate.install_payload(str(payload), config.CONFIG_DIR)             # would overwrite the user's config
    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as t:
        info = tarfile.TarInfo("../escape.txt")
        info.size = 1
        import io
        t.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(selfupdate.UpdateError):
        selfupdate._safe_extract(str(evil), str(tmp_path / "out"))


def test_release_check_finds_sha_asset(monkeypatch):
    from decknxmods import updates
    class R:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"tag_name": "v9.9.9", "html_url": "u", "body": "notes", "assets": [
            {"name": "DeckNxMods-9.9.9-steamos-x86_64.tar.gz", "url": "a"},
            {"name": "DeckNxMods-9.9.9-steamos-x86_64.tar.gz.sha256", "url": "b"}]}
    monkeypatch.setattr(updates.requests, "get", lambda *a, **k: R())
    info = updates.check_app_update("o/r")
    assert info["newer"] and info["asset"]["url"] == "a" and info["sha_asset"]["url"] == "b"


def test_install_script_preserves_existing_key():
    src = open(os.path.join(os.path.dirname(__file__), "..", "packaging", "install.sh"), encoding="utf-8").read()
    assert "Existing API key preserved" in src and "--ask-key" in src
    assert "rm -rf" in src and "CONFIG" not in src.split("rm -rf")[1].split("\n")[0]   # only the app folder is replaced


# ------------------------------------------------------------------ v0.5.5
def test_search_tokens_and_local_matching():
    from decknxmods import nexus
    assert nexus.search_tokens("Sana - The Healing Sign") == ["sana", "the", "healing", "sign"]
    mod = {"name": "Sana - The Healing Sign", "summary": "heals Geralt"}
    assert nexus.mod_matches(mod, nexus.search_tokens("sana the healing sign"))
    assert nexus.mod_matches(mod, nexus.search_tokens("SIGN healing"))            # any order, any case
    assert nexus.mod_matches(mod, ["geralt"])                                      # summary counts too
    assert not nexus.mod_matches(mod, ["killable"])


def test_search_mods_falls_back_to_local_scan(monkeypatch):
    from decknxmods import nexus
    c = nexus.NexusClient("")
    calls = []
    pool = [{"name": "Sana - The Healing Sign", "summary": ""}, {"name": "Other", "summary": ""}]

    def fake_browse(domain, sort, search, show_adult, offset, count, language, extra=None):
        calls.append(extra)
        if extra is None:
            return pool, len(pool)                    # the plain listing used by the local scan
        if "name" in extra:
            raise nexus.NexusError("boom")                # the wildcard filter errors out
        return [], 0                                      # the other GraphQL attempts find nothing

    monkeypatch.setattr(c, "browse", fake_browse)
    mods, total = c.search_mods("witcher3", "sana the healing sign")
    assert [m["name"] for m in mods] == ["Sana - The Healing Sign"] and total == 1
    assert any(e and "nameStemmed" in e for e in calls) and any(e and "name" in e for e in calls)


def test_search_mods_uses_graphql_when_it_answers(monkeypatch):
    from decknxmods import nexus
    c = nexus.NexusClient("")
    seen = []
    monkeypatch.setattr(c, "browse", lambda *a, extra=None, **k: (seen.append(extra), ([{"name": "x"}], 1))[1])
    assert c.search_mods("witcher3", "killable guards")[1] == 1 and len(seen) == 1


def test_history_log_is_per_game_and_seeded_once(env):
    _, config, games, mm = env
    from decknxmods import history
    importlib.reload(history)
    from types import SimpleNamespace
    from decknxmods.modmanager import InstalledMod
    w3 = SimpleNamespace(id="witcher3", nexus_domain="witcher3")
    sb = SimpleNamespace(id="stellarblade", nexus_domain="stellarblade")
    mods = [InstalledMod(key="a", name="Sana", mod_id=14041, file_id=1, version="1.0", installed_at=100.0),
            InstalledMod(key="b", name="Manual", external=True)]
    arch = [{"meta": {"name": "Killable Guards", "mod_id": 13156, "version": "2.0"}, "path": "/d/x.zip",
             "mtime": 50.0, "installed": False}]
    assert history.seed(w3, mods, arch) == 2
    assert history.seed(w3, mods, arch) == 0                                   # only on the first run
    history.record(w3, "New mod", 9, 2, "1.1", "Installed")
    assert [e["name"] for e in history.load(w3)][0] == "New mod"
    assert history.load(sb) == []                                              # other game: separate log
    assert {e["status"] for e in history.load(w3)} >= {"Installed", "Downloaded"}
    history.clear(w3)
    assert history.load(w3) == [] and history.seed(w3, mods, arch) == 0


def _rule_game(games, order="pak_prefix"):
    return games.GameProfile.from_dict({"id": "g" + order, "name": "G", "load_order": order, "mod_path": "mods"})


def _shared(keys, t=0.0):
    from decknxmods.modmanager import InstalledMod
    return [InstalledMod(key=k, name=n, files=[f"mods/{k}/shared.txt", f"mods/{k}/own_{k}.txt"], installed_at=t + i)
            for i, (k, n) in enumerate(keys)]


def test_rules_topological_order_and_cycles():
    from decknxmods import rules
    order, cyc = rules.sequence_order(["a", "b", "c"], [("a", "c")], witcher=False)   # a loads after c
    assert order == ["b", "c", "a"] and not cyc                                       # stable: b stays first
    order, _ = rules.sequence_order(["a", "b", "c"], [("a", "c")], witcher=True)       # Witcher: winner higher up
    assert order.index("a") < order.index("c")
    loop = [("a", "b"), ("b", "c"), ("c", "a")]
    _, cyc = rules.sequence_order(["a", "b", "c"], loop, False)
    assert cyc and set(cyc[0]) == {"a", "b", "c"}
    assert rules.would_cycle([("b", "a")], "a", "b")                                   # a>b closes the loop with b>a
    assert not rules.would_cycle([("b", "a")], "b", "a")


def test_rules_conflict_states_suggest_and_fix_all(env):
    _, config, games, mm = env
    from decknxmods import rules, health
    importlib.reload(rules)
    importlib.reload(health)
    g = _rule_game(games)
    m = mm.ModManager(config.Settings.load())
    m.apply_order = lambda game: ""
    m._save(g, _shared([("a", "Alpha"), ("b", "Beta Compatibility Patch"), ("c", "Gamma")]))
    pairs = rules.shared_pairs(m, g)
    assert len(pairs) == 3                                                             # all share shared.txt
    assert set(rules.pair_state(m, g).values()) == {"unresolved"}
    by = {x.key: x for x in m.list(g)}
    w, l, why = rules.suggest(by["a"], by["b"])                                        # patch keyword wins
    assert (w, l) == ("b", "a") and "patch" in why
    w, l, _ = rules.suggest(by["a"], by["c"])                                          # newer install wins
    assert (w, l) == ("c", "a")
    by["a"].mod_id, by["c"].mod_id = 1, 2
    assert rules.suggest(by["a"], by["c"], {1: {2}})[:2] == ("a", "c")                 # a requires c -> a after c
    sugs = rules.unresolved_suggestions(m, g)
    assert len(sugs) == 3 and all(s_["text"].startswith("Suggested: ") for s_ in sugs)
    res = rules.apply_suggestions(m, g, sugs)                                          # Fix all
    assert res["left"] == 0 and res["applied"] == 3 and not res["cycles"]
    assert set(rules.pair_state(m, g).values()) == {"resolved"}
    assert rules.mod_status(m, g)["a"]["resolved"] and not rules.mod_status(m, g)["a"]["unresolved"]
    # a manual move that contradicts a rule makes the pair unresolved again
    m._save(g, list(reversed(m.list(g))))
    assert "unresolved" in rules.pair_state(m, g).values()
    assert all(v["unresolved"] for v in rules.mod_status(m, g).values())
    rules.set_rule(m, g, "a", "b", "none")
    assert rules.rule_between(rules.rules_of(m, g), "a", "b") == ""


def test_health_lists_only_unresolved_pairs(env, tmp_path):
    _, config, games, mm = env
    from decknxmods import rules, health
    importlib.reload(rules)
    importlib.reload(health)
    root = tmp_path / "game"
    (root / "mods").mkdir(parents=True)
    g = _rule_game(games)
    g.install_path = str(root)
    m = mm.ModManager(config.Settings.load())
    m.apply_order = lambda game: ""
    m._save(g, _shared([("a", "Alpha"), ("b", "Beta")]))
    g.game_dir = lambda extra=None: str(root)
    conflicts = [i for i in health.scan(m, g) if i.id.startswith("conflict:")]
    assert len(conflicts) == 1 and conflicts[0].data["keys"] == ["a", "b"]
    rules.apply_suggestions(m, g, rules.unresolved_suggestions(m, g))
    assert not [i for i in health.scan(m, g) if i.id.startswith("conflict:")]          # resolved: gone from Health


def test_rule_cycle_is_reported_reversed_and_broken(env):
    _, config, games, mm = env
    from decknxmods import rules
    importlib.reload(rules)
    g = _rule_game(games)
    m = mm.ModManager(config.Settings.load())
    m.apply_order = lambda game: ""
    m._save(g, _shared([("a", "A"), ("b", "B"), ("c", "C")]))
    assert rules.set_rule(m, g, "b", "a", "after") is None                             # b after a
    assert rules.set_rule(m, g, "c", "b", "after") is None                             # c after b
    cyc = rules.set_rule(m, g, "a", "c", "after")                                      # a after c would loop
    assert cyc and set(cyc) == {"a", "b", "c"}
    rules.reverse_conflicting(m, g, "a", "c", "after")
    assert not rules.find_cycles(rules.rules_of(m, g))
    assert rules.rule_between(rules.rules_of(m, g), "a", "c") == "after"
    # existing loops (e.g. from an old profile) can be broken automatically
    rules._store(m, g, [("a", "b"), ("b", "c"), ("c", "a")])
    assert rules.find_cycles(rules.rules_of(m, g))
    assert rules.break_cycles(m, g) == 1 and not rules.find_cycles(rules.rules_of(m, g))


def test_rules_survive_registry_saves(env):
    _, config, games, mm = env
    from decknxmods import rules
    importlib.reload(rules)
    g = _rule_game(games)
    m = mm.ModManager(config.Settings.load())
    m.apply_order = lambda game: ""
    m._save(g, _shared([("a", "A"), ("b", "B")]))
    rules.set_rule(m, g, "a", "b", "after")
    m._save(g, m.list(g))                                                              # any later save keeps the rules
    assert rules.rules_of(m, g) == [("a", "b")]


def test_dll_override_option_for_unreal_games(tmp_path):
    from types import SimpleNamespace
    from decknxmods import engine
    assert engine.WINE_DLL_OVERRIDE == 'WINEDLLOVERRIDES="dwmapi=n,b" %command%'
    assert "xinput1_3" not in engine.WINE_DLL_OVERRIDE
    assert engine.wants_dll_override(SimpleNamespace(id="stellarblade", engine=""), None)
    assert engine.wants_dll_override(SimpleNamespace(id="x", engine="unreal"), None)
    assert not engine.wants_dll_override(SimpleNamespace(id="x", engine="unity"), str(tmp_path))
    (tmp_path / "Game" / "Binaries" / "Win64").mkdir(parents=True)
    (tmp_path / "Game" / "Binaries" / "Win64" / "dwmapi.dll").write_bytes(b"x")
    assert engine.wants_dll_override(SimpleNamespace(id="x", engine="unity"), str(tmp_path))


def test_download_row_and_empty_search_logic(env):
    pytest.importorskip("pygame")
    from types import SimpleNamespace
    from decknxmods.ui import gamescreen
    fake = SimpleNamespace(search="zzz", cols=[], cols_loading=False, items=[], loading=False)
    fake._cols_hidden = lambda: gamescreen.GameScreen._cols_hidden(fake)
    assert gamescreen.GameScreen._cols_hidden(fake)                                    # searching, no collections
    assert gamescreen.GameScreen._nothing_found(fake)                                  # and no mods: one message
    fake.items = [1]
    assert not gamescreen.GameScreen._nothing_found(fake)
    fake.search = ""
    assert not gamescreen.GameScreen._cols_hidden(fake)                                # not searching: always shown
    task = SimpleNamespace(kind="task", task=SimpleNamespace(mod_id=5, name="N", thumbnail="t"))
    assert gamescreen.GameScreen._row_mod_ref(fake, {"kind": "task", "task": task.task}) == (5, "N", "t")
    assert gamescreen.GameScreen._row_mod_ref(fake, {"kind": "hist", "mod_id": 7, "name": "H"}) == (7, "H", "")
    assert gamescreen.GameScreen._row_mod_ref(
        fake, {"kind": "file", "meta": {"mod_id": 9, "name": "F"}}) == (9, "F", "")


def test_selfupdate_two_level_tarball(env, tmp_path):
    import tarfile
    from decknxmods import selfupdate
    src = tmp_path / "src"
    top = src / "DeckNxMods-0.5.7-steamos-x86_64"
    inner = top / "DeckNxMods"
    (inner / "_internal").mkdir(parents=True)
    (inner / "bin").mkdir()
    (inner / "DeckNxMods").write_text("new-binary")
    (inner / "_internal" / "lib.so").write_text("x")
    (inner / "bin" / "7zz").write_text("7z")
    (top / "install.sh").write_text("#!/bin/sh")
    (top / "README.md").write_text("r")
    tgz = tmp_path / "pkg.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        t.add(top, arcname=top.name)
    ex = tmp_path / "x"
    ex.mkdir()
    selfupdate._safe_extract(str(tgz), str(ex))
    payload = selfupdate.find_payload(str(ex))
    assert payload.endswith(os.path.join(top.name, "DeckNxMods"))
    target = tmp_path / "app"
    target.mkdir()
    (target / "DeckNxMods").write_text("old-binary")
    (target / "queue.json").write_text("{}")
    selfupdate.install_payload(payload, str(target))
    assert (target / "DeckNxMods").read_text() == "new-binary"
    assert (target / "_internal" / "lib.so").is_file() and (target / "bin" / "7zz").is_file()
    assert not (target / "install.sh").exists()
    assert (target / "queue.json").is_file()
    if os.name == "posix":
        assert os.access(target / "DeckNxMods", os.X_OK) and os.access(target / "bin" / "7zz", os.X_OK)


def test_settings_backup_and_fallback(env):
    _, config, _, _ = env
    s = config.Settings()
    s.extra_library_paths = ["/run/media/x/steamapps"]
    s.github_token = "tok"
    s.save()
    s.save()                                                  # second save creates the .bak
    assert os.path.isfile(config.SETTINGS_FILE + ".bak")
    with open(config.SETTINGS_FILE, "w") as fh:
        fh.write("{broken")
    again = config.Settings.load()
    assert again.extra_library_paths == ["/run/media/x/steamapps"] and again.github_token == "tok"


def test_recover_games_from_installed_registry(env):
    import json
    tmp, config, games, mm = env
    lib = tmp / "SD" / "steamapps"
    game_dir = lib / "common" / "Stellar Blade"
    game_dir.mkdir(parents=True)
    with open(os.path.join(config.INSTALLED_DIR, "stellarblade.json"), "w") as fh:
        json.dump({"mods": [], "game_path": str(game_dir)}, fh)
    with open(os.path.join(config.INSTALLED_DIR, "witcher3.json"), "w") as fh:
        json.dump({"mods": [], "game_path": str(tmp / "gone")}, fh)       # missing folder -> ignored
    loaded = games.load_games([])
    assert next(g for g in loaded if g.id == "stellarblade").install_dir([]) is None
    found, libs = games.recover_installed(loaded, [])
    assert [g.id for g in found] == ["stellarblade"]
    assert found[0].install_dir() == str(game_dir)
    assert libs == [str(lib)]
    again = games.load_games(libs)
    assert next(g for g in again if g.id == "stellarblade").install_dir(libs)
    assert games.recover_installed(again, libs)[0] == []


def test_registry_remembers_game_path(env):
    tmp, config, games, mm = env
    d = tmp / "G"
    d.mkdir()
    g = games.GameProfile.from_dict({"id": "zz", "name": "ZZ", "nexus_domain": "zz", "mod_path": "mods",
                                     "game_path": str(d)})
    m = mm.ModManager(config.Settings())
    m._save(g, [])
    assert config.read_json(os.path.join(config.INSTALLED_DIR, "zz.json"), {}).get("game_path") == str(d)


def test_game_screen_scroll_area_stays_below_fixed_tabs():
    import pygame
    from decknxmods.ui import gamescreen as gs, gfx
    tabs_bottom = gs.CONTENT_TOP + 10 + gfx.BTN_H
    manage_tabs_bottom = tabs_bottom + 8 + 40
    for top, tab_bottom in ((gs.CONTENT_TOP + 84, tabs_bottom), (gs.CONTENT_TOP + 84 + 46, manage_tabs_bottom)):
        area = pygame.Rect(32, top + gs.SCROLL_GAP, gfx.W - 64 - 14, 400)
        clip = gs.scroll_clip(area)
        assert clip.top >= tab_bottom and clip.top >= gs.CONTENT_TOP + gfx.BTN_H   # nothing bleeds onto the tab bar
        assert clip.left >= 0 and clip.right <= gfx.W and clip.bottom <= gs.CONTENT_BOTTOM


def test_footer_hints_fit_in_screen_width():
    from decknxmods.ui import gfx
    from decknxmods.ui.base import Screen
    import pygame
    pygame.font.init()
    longest = [("A", "Resolve / Fix"), ("X", "Enable / disable all"), ("Y", "View Mod / more")]
    for hints in (longest, [("A", "Open"), ("X", "Search"), ("Y", "Sort")]):
        pills, total = Screen.footer_layout(hints, 1280)
        assert total + 24 <= 1280 - 24 + 12
        assert sum(p[3] + 12 for p in pills) <= 1280 - 48


# ------------------------------------------------------------------ v0.5.8
def _acf(lib, appid, name, installdir, make_dir=True):
    (lib / "common").mkdir(parents=True, exist_ok=True)
    if make_dir:
        (lib / "common" / installdir).mkdir(exist_ok=True)
    (lib / f"appmanifest_{appid}.acf").write_text(
        '"AppState"\n{\n "appid" "%s"\n "name" "%s"\n "installdir" "%s"\n}\n' % (appid, name, installdir),
        encoding="utf-8")


def test_steam_discovery_filters_tooling_and_reads_libraryfolders(env):
    tmp, config, games, _ = env
    from decknxmods import discovery
    internal = tmp / ".local" / "share" / "Steam" / "steamapps"
    sd = tmp / "sdcard" / "steamapps"
    _acf(internal, "1245620", "ELDEN RING", "ELDEN RING")
    _acf(internal, "1493710", "Proton Experimental", "Proton - Experimental")
    _acf(internal, "1628350", "Steam Linux Runtime 3.0 (sniper)", "SteamLinuxRuntime_sniper")
    _acf(internal, "228980", "Steamworks Common Redistributables", "Steamworks Shared")
    _acf(sd, "1091500", "Cyberpunk 2077", "Cyberpunk 2077")
    _acf(sd, "999", "Ghost Game", "Ghost", make_dir=False)                 # manifest without a folder
    (internal / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n "0"\n {\n  "path" "%s"\n }\n "1"\n {\n  "path" "%s"\n }\n}\n'
        % (str(tmp / ".local" / "share" / "Steam").replace("\\", "\\\\"), str(tmp / "sdcard").replace("\\", "\\\\")),
        encoding="utf-8")
    found = discovery.scan_steam()
    assert [g["name"] for g in found] == ["Cyberpunk 2077", "ELDEN RING"]
    assert all(g["appid"] not in discovery.SKIP_APPIDS for g in found)
    assert discovery.is_tooling("Proton 9.0-4") and discovery.is_tooling("Steam Linux Runtime 1.0 (scout)")


def test_load_games_adds_discovered_games_with_and_without_layout(env):
    tmp, config, games, _ = env
    lib = tmp / "SD" / "steamapps"
    _acf(lib, "31337", "Zorblax Quest", "Zorblax Quest")
    _acf(lib, "31338", "Pal Quest", "PalQuest")
    (lib / "common" / "PalQuest" / "Pal" / "Content" / "Paks").mkdir(parents=True)
    ids = {g.id: g for g in games.load_games([str(lib)])}
    er, pal = ids["zorblax-quest"], ids["pal-quest"]
    assert er.discovered and not er.managed and er.nexus_url == ""        # no layout, not in the Nexus cache
    assert pal.managed and pal.mod_path == "Pal/Content/Paks/~mods" and pal.engine == "unreal"
    assert not any(g.discovered for g in games.load_games([str(lib)], discover=False))
    d = pal.to_dict()
    assert "discovered" not in d


def test_identify_folder_from_appid_exe_and_name(env, tmp_path):
    tmp, config, games, _ = env
    from decknxmods import discovery
    g1 = tmp_path / "SomeGame"
    g1.mkdir()
    (g1 / "steam_appid.txt").write_text("12345\n")
    (g1 / "CoolGame.exe").write_bytes(b"x" * 100)
    (g1 / "unins000.exe").write_bytes(b"x" * 900)                         # installers never win
    info = discovery.identify_folder(str(g1), steam_games=[])
    assert info["steam_appid"] == "12345" and info["name"] == "Cool Game"
    g2 = tmp_path / "the_last_stand"
    g2.mkdir()
    assert discovery.identify_folder(str(g2), steam_games=[])["name"] == "The Last Stand"
    ue = tmp_path / "ue"
    (ue / "ABC" / "Content" / "Paks").mkdir(parents=True)
    assert discovery.identify_folder(str(ue), steam_games=[])["layout"]["engine"] == "unreal"
    p = games.profile_from_folder(str(ue), nexus_games=[])
    assert p.managed and p.game_path == str(ue) and p.mod_path == "ABC/Content/Paks/~mods"
    steam = [{"appid": "7", "name": "Real Name", "path": str(g2), "installdir": "x", "library": ""}]
    assert discovery.identify_folder(str(g2), steam_games=steam)["name"] == "Real Name"


def test_nexus_games_cache_and_resolution(env, monkeypatch):
    tmp, config, games, _ = env
    import time
    from decknxmods import discovery
    nexus = [{"id": 952, "name": "The Witcher 3", "domain_name": "witcher3"},
             {"id": 4333, "name": "Cyberpunk 2077", "domain_name": "cyberpunk2077"},
             {"id": 1, "name": "Skyrim Special Edition", "domain_name": "skyrimspecialedition"}]
    assert discovery.resolve_nexus("The Witcher 3: Wild Hunt", nexus)["domain_name"] == "witcher3"
    assert discovery.resolve_nexus("CYBERPUNK 2077", nexus)["domain_name"] == "cyberpunk2077"
    assert discovery.resolve_nexus("Skyrim", nexus, hint_domain="skyrimspecialedition")["id"] == 1
    assert discovery.resolve_nexus("Totally Unknown Game", nexus) is None
    assert discovery.nexus_url("witcher3") == "https://www.nexusmods.com/witcher3" and discovery.nexus_url("") == ""

    calls = []

    class FakeClient:
        def _v1(self, path):
            calls.append(path)
            return nexus

    assert discovery.nexus_cache_stale()
    discovery.refresh_nexus_games(FakeClient())
    assert calls == ["/games.json"] and os.path.basename(discovery.nexus_cache_file()) == "nexus_games_cache.json"
    discovery.refresh_nexus_games(FakeClient())                       # fresh cache: no second request
    assert len(calls) == 1 and not discovery.nexus_cache_stale()
    raw = config.read_json(discovery.nexus_cache_file(), {})
    raw["fetched"] = time.time() - 8 * 24 * 3600                      # older than the 7-day TTL
    config.atomic_write_json(discovery.nexus_cache_file(), raw)
    assert discovery.nexus_cache_stale()
    discovery.refresh_nexus_games(FakeClient())
    assert len(calls) == 2

    lib = tmp / "SD" / "steamapps"
    _acf(lib, "292030", "The Witcher 3: Wild Hunt - Extra", "W3x")       # unknown profile id -> resolved by name
    found = next(g for g in games.load_games([str(lib)]) if g.steam_appid == "292030")
    assert found.nexus_url.endswith("/witcher3") or found.nexus_domain == "witcher3"


def test_supersampled_white_glyphs_and_centred_footer_text():
    pygame = pytest.importorskip("pygame")
    pygame.font.init()
    from decknxmods.ui import gfx
    assert set(gfx.BTN_COLORS.values()) == {(255, 255, 255)}
    for label in ("A", "B", "X", "Y", "LB", "RB", "MENU", "VIEW"):
        img = gfx.glyph_surface(label, 30)
        assert img.get_flags() & pygame.SRCALPHA
        w, h = img.get_size()
        if label in gfx.BTN_COLORS:
            assert (w, h) == (gfx.S(30), gfx.S(30))
        alphas = {img.get_at((x, y)).a for x in range(w) for y in range(h)}
        assert 0 in alphas and 255 in alphas and len(alphas) > 4         # smooth anti-aliased edge
        assert img.get_at((0, 0)).a == 0                                  # corner transparent
        pix = [img.get_at((x, y)) for x in range(w) for y in range(h)]
        assert any(p.a == 255 and p[:3] == (255, 255, 255) for p in pix)  # pure white face
        assert any(p.a > 200 and p.r < 60 and p.b < 90 for p in pix)       # dark cut-out letter
    assert gfx.glyph_surface("A", 30) is gfx.glyph_surface("A", 30)       # cached
    surf = pygame.Surface((300, 100))
    surf.fill((0, 0, 0))
    gfx.text_ink(surf, "Hmx", (40, 50), 19, (255, 255, 255), bold=True, anchor="midleft")
    bb = pygame.mask.from_threshold(surf, (255, 255, 255), (40, 40, 40, 255)).get_bounding_rects()
    top = min(r.top for r in bb)
    bottom = max(r.bottom for r in bb)
    assert abs((top + bottom) / 2 - 50) <= 1.5
    assert min(r.left for r in bb) in (39, 40, 41)


def test_footer_pill_text_is_centred_in_compact_mode():
    pygame = pytest.importorskip("pygame")
    pygame.font.init()
    from decknxmods.ui import gfx
    from decknxmods.ui.base import Screen
    hints = [("A", "Resolve / Fix"), ("X", "Enable / disable all"), ("Y", "View Mod / more"), ("MENU", "Options")]
    full_total = Screen.footer_layout(hints, 10 ** 6)[1]
    smallest = Screen.footer_layout(hints, 0)[1]                      # nothing fits: the most compact layout
    assert smallest < full_total
    width = smallest + 48 + 5                                         # font independent: only compact mode fits
    pills, total = Screen.footer_layout(hints, width)
    assert total <= width - 48 and total < full_total and all(len(p) == 7 for p in pills)
    for btn, label, gw, pw, fs, pad, gap in pills:                     # equal padding left and right of the content
        assert pw == pad + gw + gap + gfx.ink_size(label, fs, True)[0] + pad


def test_locate_folder_profile_and_info_screen(env, tmp_path, monkeypatch):
    tmp, config, games, _ = env
    pygame = pytest.importorskip("pygame")
    from types import SimpleNamespace
    from decknxmods.ui import extra, input as inp
    importlib.reload(importlib.import_module("decknxmods.ui.screens"))
    from decknxmods.ui import screens
    folder = tmp_path / "Weird Game"
    folder.mkdir()
    (folder / "steam_appid.txt").write_text("5555")
    app = SimpleNamespace(games=[], settings=SimpleNamespace(extra_library_paths=[]))
    g = screens._profile_for(app, str(folder), None)
    assert g.steam_appid == "5555" and not g.managed and g.game_path == str(folder)
    opened = []
    info_app = SimpleNamespace(settings=SimpleNamespace(extra_library_paths=[]), call_soon=lambda f: f(),
                               open_url=opened.append, open_path=opened.append, pop=lambda s: None,
                               inputs=SimpleNamespace(text_mode=False))
    monkeypatch.setattr(screens, "run_async", lambda app, fn, ok, err=None: ok(fn()))
    g.nexus_domain = "weirdgame"
    scr = screens.GameInfoScreen(info_app, g)
    assert scr.path == str(folder)
    scr.handle_action(inp.A)
    assert opened == ["https://www.nexusmods.com/weirdgame"]
    assert not any("Folder" in label and "Locate" not in label for label, _ in scr.buttons())   # no Open Game Folder
    picker = extra.FilePicker(info_app, str(tmp_path), lambda p: opened.append(p), "Locate Game Folder", pick_dir=True)
    assert all(r["dir"] for r in picker.rows) and picker.title == "Locate Game Folder"
    picker.handle_action(inp.Y)
    assert opened[-1] == str(tmp_path)


# ------------------------------------------------------------------ v0.5.9 discovery refinements
NEXUS_SAMPLE = [{"id": 952, "name": "The Witcher 3", "domain_name": "witcher3"},
                {"id": 1, "name": "Resident Evil 2", "domain_name": "residentevil22019"},
                {"id": 2, "name": "Saints Row: The Third", "domain_name": "saintsrow3remaster"},
                {"id": 3, "name": "Warframe", "domain_name": "warframe"}]


def _seed_nexus(config, games=NEXUS_SAMPLE):
    from decknxmods import discovery
    discovery.save_nexus_cache(games)
    return discovery


def test_witcher3_goty_binds_to_builtin_profile(env):
    tmp, config, games, _ = env
    _seed_nexus(config)
    lib = tmp / "SD" / "steamapps"
    _acf(lib, "499450", "The Witcher 3: Wild Hunt - Game of the Year Edition", "The Witcher 3 Wild Hunt GOTY")
    loaded = games.load_games([str(lib)])
    w3 = [g for g in loaded if g.nexus_domain == "witcher3"]
    assert len(w3) == 1 and w3[0].id == "witcher3" and w3[0].managed and not w3[0].discovered
    assert w3[0].install_dir([str(lib)]).endswith("The Witcher 3 Wild Hunt GOTY")
    from decknxmods import discovery
    prof = {g.id: g for g in games.catalog_games()}
    prof["witcher3"] = w3[0]
    entry = {"appid": "292030", "name": "Anything at all"}
    assert discovery.match_profile(entry, prof.values(), []).id == "witcher3"            # by AppID
    assert discovery.match_profile({"appid": "1", "name": "The Witcher 3: Wild Hunt"}, prof.values(),
                                   NEXUS_SAMPLE).id == "witcher3"                         # by domain / title


def test_any_nexus_game_gets_full_layout_and_info_only_without_match(env):
    tmp, config, games, _ = env
    _seed_nexus(config)
    lib = tmp / "SD" / "steamapps"
    _acf(lib, "883710", "Resident Evil 2", "RESIDENT EVIL 2  BIOHAZARD RE2")
    (lib / "common" / "RESIDENT EVIL 2  BIOHAZARD RE2" / "re_chunk_000.pak").write_text("x")
    _acf(lib, "55230", "Saints Row: The Third", "Saints Row The Third")                # unknown engine
    _acf(lib, "993090", "Lossless Scaling", "Lossless Scaling")
    by = {g.steam_appid: g for g in games.load_games([str(lib)])}
    re2, sr3, ls = by["883710"], by["55230"], by["993090"]
    assert re2.managed and re2.nexus_domain == "residentevil22019" and re2.engine == "re_engine"
    assert sr3.managed and sr3.nexus_domain == "saintsrow3remaster"
    assert sr3.mod_path == "mods" and sr3.install_mode == "root" and sr3.game_root_markers      # default layout
    assert not ls.managed and ls.nexus_url == ""                                        # only these are info-only
    from decknxmods import engine
    ue = tmp / "ue"
    (ue / "ABC" / "Content" / "Paks").mkdir(parents=True)
    assert engine.detect(str(ue))["mod_path"] == "ABC/Content/Paks/~mods"
    red = tmp / "red"
    (red / "r6").mkdir(parents=True)
    (red / "archive").mkdir()
    assert engine.detect(str(red))["mod_path"] == "archive/pc/mod"


def test_hidden_games_unlisted_apps_and_restore(env):
    tmp, config, games, _ = env
    _seed_nexus(config)
    lib = tmp / "SD" / "steamapps"
    _acf(lib, "883710", "Resident Evil 2", "RE2")
    _acf(lib, "993090", "Lossless Scaling", "Lossless Scaling")
    _acf(lib, "230410", "Warframe", "Warframe")
    loaded = games.load_games([str(lib)])
    st = config.Settings()
    assert "steam:230410" in st.hidden_games                                       # pre-seeded ignore list
    shown = {g.steam_appid for g in games.visible_games(loaded, st.hidden_games, st.show_unlisted_apps)}
    assert "883710" in shown and "993090" not in shown and "230410" not in shown
    with_unlisted = {g.steam_appid for g in games.visible_games(loaded, st.hidden_games, True)}
    assert "993090" in with_unlisted and "230410" not in with_unlisted
    restored = {g.steam_appid for g in games.visible_games(loaded, [], False)}
    assert "230410" in restored and "993090" not in restored
    re2 = next(g for g in loaded if g.steam_appid == "883710")
    hidden = [games.game_token(re2)]
    assert "883710" not in {g.steam_appid for g in games.visible_games(loaded, hidden)}
    # without a Nexus list nothing can be judged "unlisted", so nothing is hidden for that reason
    assert "993090" in {g.steam_appid for g in games.visible_games(loaded, [], False, nexus_loaded=False)}
    st.hidden_games = []
    st.save()
    assert config.Settings.load().hidden_games == []                                # persisted restore


def test_app_hide_and_restore_and_gaming_mode(env, monkeypatch):
    tmp, config, games, _ = env
    from types import SimpleNamespace
    from decknxmods.app import App
    reloads = []
    app = SimpleNamespace(settings=config.Settings(), reload_games=lambda: reloads.append(1))
    g = games.GameProfile.from_dict({"id": "zz", "name": "ZZ", "nexus_domain": "zz", "steam_appid": "4242"})
    App.hide_game(app, g)
    assert "steam:4242" in app.settings.hidden_games and "steam:4242" in config.Settings.load().hidden_games
    assert App.restore_hidden_games(app) >= 1 and app.settings.hidden_games == [] and len(reloads) == 2
    for k in ("SteamAppId", "SteamGameId", "GAMESCOPE_WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP"):
        monkeypatch.delenv(k, raising=False)
    assert not App.gaming_mode()
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "gamescope")
    assert App.gaming_mode()


# ------------------------------------------------------------------ home counter + mod page pill
def test_home_counter_counts_only_local_mods(env):
    tmp, config, games, mm = env
    import json
    # an unmodded game with a guessed layout: its "mods" folder holds base-game content, a stale registry holds
    # entries adopted from it, and the Nexus catalog says the game has thousands of mods
    gdir = tmp / "SaintsRow"
    (gdir / "mods").mkdir(parents=True)
    for i in range(25):
        (gdir / "mods" / f"basegame{i}.dat").write_text("x")
    g = games.GameProfile.from_dict({"id": "saintsrow", "name": "Saints Row", "nexus_domain": "saintsrow3remaster",
                                     "mod_path": "mods", "install_mode": "root", "game_path": str(gdir),
                                     "layout_guess": True})
    stale = [{"key": f"ext-b{i}", "name": f"b{i}", "external": True, "files": [f"mods/basegame{i}.dat"]}
             for i in range(25)]
    with open(os.path.join(config.INSTALLED_DIR, "saintsrow.json"), "w") as fh:
        json.dump({"mods": stale}, fh)
    m = mm.ModManager(config.Settings())
    assert m.installed_count(g) == 0 and m.scan_unmanaged(g) == []
    assert "layout_guess" in g.to_dict() and "layout_guess" not in games.GameProfile.from_dict(
        {"id": "x", "name": "x"}).to_dict()
    from decknxmods.ui import screens
    import inspect
    assert '"{n} installed"' in inspect.getsource(screens.HomeScreen._draw_game).replace("f\"{n} installed\"",
                                                                                          '"{n} installed"')


def test_witcher3_counts_mods_and_dlc_but_not_vanilla(env):
    tmp, config, games, mm = env
    import json
    gdir = tmp / "W3"
    for d in ("mods/modA", "mods/modB", "dlc/dlcMyMod", "dlc/dlcOther", "dlc/dlc1", "dlc/dlc16", "dlc/bob", "dlc/ep1"):
        (gdir / d).mkdir(parents=True)
        (gdir / d / "f.bundle").write_text("x")
    w3 = games.GameProfile.from_dict(next(g for g in games.load_games(discover=False) if g.id == "witcher3").to_dict())
    w3.game_path = str(gdir)
    assert w3.load_order == "witcher3" and not w3.layout_guess
    with open(os.path.join(config.INSTALLED_DIR, "witcher3.json"), "w") as fh:     # one managed mod in mods/, one in dlc/
        json.dump({"mods": [{"key": "a", "name": "A", "files": ["mods/modA/f.bundle"]},
                            {"key": "d", "name": "D", "files": ["dlc/dlcMyMod/f.bundle"]}]}, fh)
    m = mm.ModManager(config.Settings())
    # registry 2 + unadopted modB + unadopted dlcOther; vanilla dlc1 / dlc16 / bob / ep1 never counted
    assert m.installed_count(w3) == 4
    assert m.installed_count(games.GameProfile.from_dict(
        {**w3.to_dict(), "game_path": str(tmp / "nowhere")})) == 2


def _detail_screen(monkeypatch):
    from types import SimpleNamespace
    from decknxmods.ui import screens
    monkeypatch.setattr(screens, "run_async", lambda *a, **k: None)
    opened, pushed = [], []
    app = SimpleNamespace(client=None, open_url=opened.append, push=pushed.append, pop=lambda s: None,
                          inputs=SimpleNamespace(text_mode=False))
    g = screens.GameProfile.from_dict({"id": "w3", "name": "W3", "nexus_domain": "witcher3"})
    return screens.ModDetailScreen(app, g, {"mod_id": 77, "name": "M"}), opened, pushed, screens


def test_mod_page_pill_opens_nexus_tabs(env, monkeypatch):
    scr, opened, pushed, screens = _detail_screen(monkeypatch)
    from decknxmods.ui import input as inp
    assert scr.TABS == ("Description",) and screens.ModDetailScreen.PILL == "Posts · Bugs · Logs · Stats"
    scr.handle_action(inp.RB)                                            # LB / RB walk the tab row
    assert scr.focus == "desc" and scr.tab == 0
    scr.handle_action(inp.RB)
    assert scr.focus == "sections"
    scr.handle_action(inp.LB)
    assert scr.focus == "desc"
    was = scr.show_old
    scr.handle_action(inp.Y)                                             # Y keeps toggling "Show old files"
    assert scr.show_old is (not was) and not pushed
    scr.handle_action(inp.LB)
    assert scr.focus == "sections"
    scr.handle_action(inp.A)                                             # A on the focused pill opens the menu
    labels = [label for label, _ in pushed[-1].items]
    assert labels == ["Posts", "Bugs", "Logs", "Stats"]
    for _, fn in pushed[-1].items:
        fn()
    base = "https://www.nexusmods.com/witcher3/mods/77?tab="
    assert opened == [base + t for t in ("posts", "bugs", "logs", "stats")]
    opened.clear()
    scr.handle_action(inp.X)
    assert opened == [base + "files"]
    assert pushed[-1].title == "Mod page on Nexus Mods"
    assert ("Y", "Old files") in scr.hints()


# ------------------------------------------------------------------ v0.5.11 Fix all
MODS_REL = "SB/Content/Paks/~mods"


def _mk_mod(man, sb, game_dir, key, folder, fname, content, enabled=True, staged=True, installed_at=0.0):
    from decknxmods.modmanager import InstalledMod
    rel = f"{MODS_REL}/{folder}/{fname}"
    bases = [game_dir] if enabled else []
    if staged:
        bases.append(__import__("pathlib").Path(man.staging_dir(sb, key)))
    for b in bases:
        p = b / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return InstalledMod(key=key, name=key, files=[rel], enabled=enabled, installed_at=installed_at)


def _tree(game_dir):
    return {str(p.relative_to(game_dir)).replace(os.sep, "/"): p.read_text()
            for p in (game_dir / MODS_REL).rglob("*") if p.is_file()} if (game_dir / MODS_REL).exists() else {}


def test_reorder_swaps_same_named_mods_without_losing_a_file(env):
    tmp, config, games, mm = env
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    a = _mk_mod(man, sb, gd, "a", "001_Same", "x_P.pak", "AAA")
    b = _mk_mod(man, sb, gd, "b", "002_Same", "x_P.pak", "BBB")
    man._save(sb, [a, b])
    man.move(sb, "b", -1)                                           # swap: both folders share one base name
    assert [m.key for m in man.list(sb)] == ["b", "a"]
    t = _tree(gd)
    assert t == {f"{MODS_REL}/001_Same/x_P.pak": "BBB", f"{MODS_REL}/002_Same/x_P.pak": "AAA"}
    assert man.get(sb, "b").files == [f"{MODS_REL}/001_Same/x_P.pak"]
    assert not os.path.exists(man._journal_path(sb))


def test_reorder_failure_rolls_everything_back(env, monkeypatch):
    tmp, config, games, mm = env
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    mods = [_mk_mod(man, sb, gd, k, f"{i:03d}_{k}", f"{k}_P.pak", k.upper()) for i, k in enumerate("abc", 1)]
    man._save(sb, mods)
    before = _tree(gd)
    real, calls = os.replace, []

    def flaky(src, dst):
        calls.append(1)
        if len(calls) == 5:                                           # fails in the middle of the renames
            raise PermissionError("read-only file system")
        return real(src, dst)

    monkeypatch.setattr(mm.os, "replace", flaky)
    with pytest.raises(PermissionError):
        man.move(sb, "c", -2)
    monkeypatch.setattr(mm.os, "replace", real)
    assert [m.key for m in man.list(sb)] == ["a", "b", "c"]          # registry rolled back
    assert _tree(gd) == before                                        # every file back where it was
    assert not os.path.exists(man._journal_path(sb))
    assert not [p for p in gd.rglob("*") if ".reorder" in p.name]     # no temporary leftovers


def test_interrupted_reorder_is_healed_on_next_start(env, monkeypatch):
    tmp, config, games, mm = env
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    a = _mk_mod(man, sb, gd, "a", "001_Same", "x_P.pak", "AAA")
    b = _mk_mod(man, sb, gd, "b", "002_Same", "x_P.pak", "BBB")
    man._save(sb, [b, a])                                              # new order stored, files not renamed yet

    class Crash(BaseException):                                        # power loss / kill -9: nothing is rolled back
        pass

    real, n = mm.ModManager._mv, []

    def dying(base, s, d):
        n.append(1)
        if len(n) == 4:
            raise Crash()
        return real(base, s, d)

    monkeypatch.setattr(mm.ModManager, "_mv", staticmethod(dying))
    with pytest.raises(Crash):
        man._apply_pak_order(sb)
    monkeypatch.setattr(mm.ModManager, "_mv", staticmethod(real))
    assert os.path.exists(man._journal_path(sb))
    fresh = mm.ModManager(config.Settings())                           # "next start"
    notes = fresh.heal(sb)
    assert any("interrupted" in x for x in notes)
    assert _tree(gd) == {f"{MODS_REL}/001_Same/x_P.pak": "BBB", f"{MODS_REL}/002_Same/x_P.pak": "AAA"}
    assert fresh.get(sb, "b").files == [f"{MODS_REL}/001_Same/x_P.pak"]
    assert not os.path.exists(fresh._journal_path(sb)) and fresh.heal(sb) == []


def test_heal_relinks_registry_paths_after_a_partial_rename(env):
    tmp, config, games, mm = env
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    a = _mk_mod(man, sb, gd, "a", "001_Alpha", "Alpha_P.pak", "A")
    man._save(sb, [a])
    os.rename(gd / MODS_REL / "001_Alpha", gd / MODS_REL / "004_Alpha")        # disk moved on, registry did not
    os.rename(man.staging_dir(sb, "a") + "/" + MODS_REL + "/001_Alpha",
              man.staging_dir(sb, "a") + "/" + MODS_REL + "/004_Alpha")
    assert any("re-linked" in x for x in man.heal(sb))
    assert man.get(sb, "a").files == [f"{MODS_REL}/004_Alpha/Alpha_P.pak"]
    assert man.heal(sb) == []


def _fix_all_harness(monkeypatch, man, game, issues):
    from types import SimpleNamespace
    from decknxmods.ui import gamescreen as gs
    shown, toasts = [], []
    monkeypatch.setattr(gs, "run_async", lambda app, fn, ok, err=None: ok(fn()) if err is None else _run(fn, ok, err))
    monkeypatch.setattr(gs, "message", lambda app, title, text: shown.append(text))

    def _run(fn, ok, err):
        try:
            res = fn()
        except Exception as e:  # noqa: BLE001
            return err(e)
        return ok(res)

    scr = SimpleNamespace(busy=False, items=issues, requires={}, game=game, load=lambda: None,
                          app=SimpleNamespace(mods=man, toast=lambda *a, **k: toasts.append(a[0])))
    return gs, scr, shown, toasts


def test_fix_all_resolves_overlapping_conflicts_with_hand_dropped_mods(env, monkeypatch):
    tmp, config, games, mm = env
    from decknxmods import health, rules
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    a = _mk_mod(man, sb, gd, "a", "001_Alpha", "shared_P.pak", "A", installed_at=1)
    b = _mk_mod(man, sb, gd, "b", "002_Beta", "shared_P.pak", "B", installed_at=2)
    c = _mk_mod(man, sb, gd, "c", "003_Gamma", "shared_P.pak", "C", installed_at=3)
    hand = _mk_mod(man, sb, gd, "ext-hand", "004_Hand", "shared_P.pak", "H", staged=False, installed_at=4)
    hand.external = True                                                # dropped in by hand: no staging copy
    man._save(sb, [a, b, c, hand])
    issues = [health.Issue("conflict:a|b", "warn", "x", data={"keys": ["a", "b"]}),
              health.Issue("conflict:b|c", "warn", "y", data={"keys": ["b", "c"]})]
    gs, scr, shown, toasts = _fix_all_harness(monkeypatch, man, sb, issues)
    gs.GameScreen.fix_all_health(scr)
    assert scr.busy is False and shown and "Applied" in shown[-1] and not toasts
    assert all(st == "resolved" for st in rules.pair_state(man, sb).values())
    files = _tree(gd)
    assert sorted(files.values()) == ["A", "B", "C", "H"]               # nothing lost, nothing duplicated
    assert len(files) == 4 and not [k for k in files if ".reorder" in k]


def test_fix_all_failure_is_undone_and_reported_not_raised(env, monkeypatch):
    tmp, config, games, mm = env
    from decknxmods import health, rules
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    a = _mk_mod(man, sb, gd, "a", "001_Alpha", "shared_P.pak", "A", installed_at=2)    # newer one loses nothing...
    b = _mk_mod(man, sb, gd, "b", "002_Beta", "shared_P.pak", "B", installed_at=1)     # ...but must load after: swap
    man._save(sb, [a, b])
    before_files, before_reg = _tree(gd), man.snapshot(sb)
    real = os.replace
    calls = []

    def boom(src, dst):
        if "~mods" in str(dst):                                        # only the mod files fail, not the registry
            calls.append(1)
            if len(calls) >= 2:
                raise OSError(13, "Permission denied")
        return real(src, dst)

    monkeypatch.setattr(mm.os, "replace", boom)
    issues = [health.Issue("conflict:a|b", "warn", "x", data={"keys": ["a", "b"]})]
    gs, scr, shown, toasts = _fix_all_harness(monkeypatch, man, sb, issues)
    gs.GameScreen.fix_all_health(scr)                                   # must not raise
    monkeypatch.setattr(mm.os, "replace", real)
    assert scr.busy is False and shown and "undone" in shown[-1]
    assert _tree(gd) == before_files and not [p for p in gd.rglob("*") if ".reorder" in p.name]
    assert [m.key for m in man.list(sb)] == ["a", "b"] and not rules.rules_of(man, sb)
    assert man.snapshot(sb) is not None and not os.path.exists(man._journal_path(sb))


def test_fix_all_keeps_going_when_one_fix_fails_and_info_only_games_do_not_crash(env, monkeypatch, tmp_path):
    tmp, config, games, mm = env
    from decknxmods import health
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    good = tmp_path / "newmods"
    out = health.fix_all(man, sb, [
        health.Issue("a", "warn", "t", fix="flatten", data={"path": str(tmp_path / "does-not-exist")}),
        health.Issue("b", "warn", "t", fix="make_mods_dir", data={"path": str(good)})])
    assert good.is_dir() and len(out) == 2 and "Mods folder created" in out[1]      # first failed, second still ran
    # an auto-discovered game with no known load order: conflicts are manual, Fix all only explains
    g = games.GameProfile.from_dict({"id": "zz", "name": "ZZ", "nexus_domain": "zz", "mod_path": "mods",
                                     "layout_guess": True, "game_path": str(tmp_path)})
    gs, scr, shown, toasts = _fix_all_harness(monkeypatch, man, g,
                                              [health.Issue("conflict:a|b", "warn", "c", data={"keys": ["a", "b"]})])
    gs.GameScreen.fix_all_health(scr)
    assert shown and not toasts


def test_ui_loop_guard_survives_a_failing_frame(env):
    from types import SimpleNamespace
    from decknxmods.app import App
    app = SimpleNamespace(errors=0, toast=lambda *a, **k: toasts.append(a[0]))
    toasts = []
    ok = App._guard(app, lambda: None, "draw")
    bad1 = App._guard(app, lambda: 1 / 0, "draw")
    bad2 = App._guard(app, lambda: {}["k"], "update")
    assert ok is True and bad1 is False and bad2 is False and app.errors == 2
    assert len(toasts) == 1                                              # rate-limited, never a toast per frame


# ------------------------------------------------------------------ bulk removal, API headers, compliance
def test_remove_all_mods_unmounts_enabled_and_tolerates_missing_files(env):
    tmp, config, games, mm = env
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    keys = []
    for i, n in enumerate(("Alpha", "Beta", "Gamma", "Delta"), 1):
        arc = tmp / f"{n}.zip"
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr(f"{n}_P.pak", n)
        keys.append(man.install_archive(sb, str(arc), n, mod_id=i, file_id=1).key)
    man.disable(sb, keys[1])                                            # Beta is disabled
    mods = {m.key: m for m in man.list(sb)}
    os.unlink(gd / mods[keys[0]].files[0])                              # enabled mod whose game file is already gone
    shutil.rmtree(man.staging_dir(sb, keys[1]))                         # disabled mod whose staging copy is gone
    assert man.get(sb, keys[2]).enabled and man.get(sb, keys[3]).enabled
    removed, failed = man.remove_mods(sb)
    assert sorted(removed) == ["Alpha", "Beta", "Delta", "Gamma"] and failed == []
    assert man.list(sb) == [] and man.installed_count(sb) == 0
    md = gd / "SB" / "Content" / "Paks" / "~mods"
    assert not md.exists() or not any(md.iterdir())                     # unmounted, empty folders pruned
    assert not os.path.exists(os.path.join(config.STAGING_DIR, sb.id, keys[2]))
    assert man.remove_mods(sb) == ([], [])                              # nothing left: no error


def test_remove_all_keeps_going_when_one_mod_cannot_be_unmounted(env, monkeypatch):
    tmp, config, games, mm = env
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    keys = []
    for i, n in enumerate(("Alpha", "Beta", "Gamma"), 1):
        arc = tmp / f"{n}.zip"
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr(f"{n}_P.pak", n)
        keys.append(man.install_archive(sb, str(arc), n, mod_id=i, file_id=1).key)
    real = mm.os.unlink

    def locked(path, *a, **k):
        if "Beta_P.pak" in str(path):
            raise PermissionError(13, "Operation not permitted")
        return real(path, *a, **k)

    monkeypatch.setattr(mm.os, "unlink", locked)
    monkeypatch.setattr(mm.os, "chmod", lambda *a, **k: None)
    removed, failed = man.remove_mods(sb)
    monkeypatch.setattr(mm.os, "unlink", real)
    assert sorted(removed) == ["Alpha", "Gamma"] and [f[0] for f in failed] == ["Beta"]
    assert [m.name for m in man.list(sb)] == ["Beta"]                   # kept: its file is still in the game
    assert man.remove_mods(sb)[1] == []                                  # works once the file is not locked


def test_remove_all_works_when_the_game_folder_is_gone_and_uninstall_of_enabled_mod(env):
    tmp, config, games, mm = env
    sb, gd = _sb_game(env, tmp)
    man = mm.ModManager(config.Settings())
    arc = tmp / "Solo.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("Solo_P.pak", "S")
    k = man.install_archive(sb, str(arc), "Solo", mod_id=9, file_id=1).key
    man.uninstall(sb, k)                                                 # an enabled mod, one call, no toggling first
    assert man.list(sb) == []
    k = man.install_archive(sb, str(arc), "Solo", mod_id=9, file_id=1).key
    shutil.rmtree(gd)                                                    # SD card pulled: the game folder is gone
    removed, failed = man.remove_mods(sb)
    assert removed == ["Solo"] and failed == [] and man.list(sb) == []


def test_home_counter_refreshes_after_removal(env):
    tmp, config, games, mm = env
    from types import SimpleNamespace
    from decknxmods.app import App
    from decknxmods.ui import screens
    calls = []
    home = SimpleNamespace(refresh_counts=lambda: calls.append(1))
    app = SimpleNamespace(stack=[home, SimpleNamespace()])
    App.refresh_home_counts(app)
    assert calls == [1]
    assert hasattr(screens.HomeScreen, "refresh_counts")


def test_every_nexus_api_request_carries_application_headers(monkeypatch):
    import requests
    from decknxmods import APP_NAME, __version__, nexus
    seen = []

    class Resp:
        status_code = 200
        headers = {}
        text = "{}"

        def json(self):
            return {"data": {}}

        def raise_for_status(self):
            pass

        def close(self):
            pass

    def fake_send(self, request, **kw):
        seen.append(request)
        return Resp()

    monkeypatch.setattr(requests.Session, "send", fake_send)
    c = nexus.NexusClient("test-key-not-real")
    c._v1("/users/validate.json")
    c._gql("query { x }")
    c.session.get("https://api.nexusmods.com/v1/games.json", headers={"apikey": "k"})
    anon = nexus.NexusClient("")
    anon._gql("query { x }")
    assert len(seen) == 4
    for req in seen:
        assert req.url.startswith("https://api.nexusmods.com/")
        assert req.headers["Application-Name"] == APP_NAME == "DeckNxMods"
        assert req.headers["Application-Version"] == __version__
        assert req.headers["User-Agent"].startswith(f"{APP_NAME}/{__version__}")


def test_no_secrets_committed_and_disclaimer_present():
    import pathlib, re, subprocess
    root = pathlib.Path(__file__).resolve().parent.parent
    files = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True).stdout.splitlines()
    leak = re.compile(r"(?i)(apikey|api_key|token|password|secret)[\"']?\s*[:=]\s*[\"'][A-Za-z0-9+/=_\-]{24,}[\"']"
                      r"|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")
    bad = []
    for f in files:
        if f.startswith("graphify-out") or not f.endswith((".py", ".sh", ".md", ".json", ".yml", ".txt", ".desktop")):
            continue
        if not (root / f).is_file():
            continue
        text = (root / f).read_text(encoding="utf-8", errors="replace")
        if f != "tests/test_core.py" and leak.search(text):
            bad.append(f)
    assert not bad, f"possible hard-coded credentials in {bad}"
    from decknxmods import DISCLAIMER
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert DISCLAIMER in readme.replace("\n> ", " ").replace("\r", "") or "not\n> affiliated" in readme
    assert "unofficial, community-made open-source mod manager" in DISCLAIMER
    lic = (root / "LICENSE").read_text(encoding="utf-8")
    assert "GNU GENERAL PUBLIC LICENSE" in lic[:200] and "Version 3, 29 June 2007" in lic[:200]
    assert len(lic) > 30000                                              # the full official text, not a stub
    assert "GNU General Public License v3.0" in readme and "Trademark & Naming Notice" in readme
    assert "MIT" not in readme.split("## License")[1].split("## Trademark")[0].replace("remit", "")
    from decknxmods.ui import screens
    import inspect
    src = inspect.getsource(screens.SettingsScreen)
    assert "DISCLAIMER" in src


# ------------------------------------------------------------------ Witcher 3 layout flattening
def _w3(env, tmp):
    _, config, games, mm = env
    gd = tmp / "Steam" / "steamapps" / "common" / "The Witcher 3"
    gd.mkdir(parents=True)
    w3 = _games(games)["witcher3"]
    w3.game_path = str(gd)
    return w3, gd


def _put(base, rel, text="x"):
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def test_layout_candidates_normalise_paths(env):
    from decknxmods import layout
    tmp, config, games, mm = env
    w3, _ = _w3(env, tmp)
    assert layout.norm_rel(w3, "Mods/modA/content/x.bin") == "mods/modA/content/x.bin"
    assert layout.norm_rel(w3, "mods/mods/modA/content/x.bin") == "mods/modA/content/x.bin"
    assert layout.norm_rel(w3, "mods/Mods/modA/content/x.bin") == "mods/modA/content/x.bin"
    assert layout.norm_rel(w3, "Cool_Mod-1234-1-0/bin/config/r4game/x.xml") == "bin/config/r4game/x.xml"
    assert layout.norm_rel(w3, "Cool_Mod-1234-1-0/Mods/modA/content/x.bin") == "mods/modA/content/x.bin"
    assert layout.norm_rel(w3, "mods/Cool-12-1/modA/content/x.bin") == "mods/modA/content/x.bin"
    assert layout.norm_rel(w3, "mods/modA/content/x.bin") == "mods/modA/content/x.bin"   # already fine
    assert layout.candidates(w3, "dlc/dlcX/a.w3strings") == []


def test_install_flattens_wrapper_and_mods_casing(env):
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    arc = tmp / "wrap.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("Better Hud-1234-1-0/Mods/modHud/content/a.bin", "a")
        z.writestr("Better Hud-1234-1-0/bin/config/r4game/user_config_matrix/pc/hud.xml", "h")
    mod = man.install_archive(w3, str(arc), "Better Hud", mod_id=1234, file_id=1)
    assert "mods/modHud/content/a.bin" in mod.files
    assert "bin/config/r4game/user_config_matrix/pc/hud.xml" in mod.files
    assert (gd / "mods" / "modHud" / "content" / "a.bin").is_file()
    assert not any("Better Hud" in f or f.startswith("Mods/") for f in mod.files)


def test_flatten_wrapper_dirs_in_game_root_and_nested_mods(env):
    from decknxmods import layout
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    _put(gd, "Cool-12-1-0/bin/config/c.xml", "c")
    _put(gd, "Cool-12-1-0/dlc/dlcCool/d.bin", "d")
    _put(gd, "Cool-12-1-0/mods/modCool/content/m.bin", "m")
    _put(gd, "mods/mods/modNest/content/n.bin", "n")
    _put(gd, "mods/Mods/modNest2/content/n2.bin", "n2")
    _put(gd, "mods/Arch-77-2-0/modInArch/content/i.bin", "i")
    rep = layout.normalize_layout(w3, str(gd))
    assert (gd / "bin/config/c.xml").is_file() and (gd / "dlc/dlcCool/d.bin").is_file()
    for rel in ("mods/modCool/content/m.bin", "mods/modNest/content/n.bin", "mods/modNest2/content/n2.bin",
                "mods/modInArch/content/i.bin"):
        assert (gd / rel).is_file(), rel
    assert not (gd / "Cool-12-1-0").exists() and not (gd / "mods/mods").exists() and not (gd / "mods/Mods").exists()
    assert not (gd / "mods/Arch-77-2-0").exists()
    assert rep["moved"] >= 6
    again = layout.normalize_layout(w3, str(gd))
    assert again["moved"] == again["cleaned"] == again["dupes"] == 0 and layout.find_problems(w3, str(gd)) == []


def test_flatten_mods_vs_Mods_casing_and_duplicates(env):
    from decknxmods import layout
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    _put(gd, "mods/modA/content/a.bin", "same")
    _put(gd, "mods/mods/modA/content/a.bin", "same")           # duplicate of the top-level copy
    _put(gd, "mods/mods/modA/content/b.bin", "b")
    _put(gd, "mods/mods/modB/content/z.bin", "one")
    _put(gd, "mods/modB/content/z.bin", "different!")           # differs: keep both, say so
    rep = layout.normalize_layout(w3, str(gd))
    assert rep["dupes"] == 1 and rep["moved"] == 1 and rep["kept"] == 1
    assert (gd / "mods/modA/content/b.bin").read_text() == "b"
    assert (gd / "mods/modB/content/z.bin").read_text() == "different!"
    assert "left 1 differing" in layout.describe(rep)
    # real case-folding folders in the game root (Linux is case sensitive)
    _put(gd, "Mods/modC/content/c.bin", "c")
    if (gd / "Mods").is_dir() and "Mods" in os.listdir(gd):
        layout.normalize_layout(w3, str(gd))
        assert "Mods" not in os.listdir(gd) and (gd / "mods/modC/content/c.bin").is_file()


def test_reconcile_tracked_paths_and_idempotent_fix_all_and_rescan(env):
    from decknxmods import health, layout
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    arc = tmp / "plain.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("mods/modA/content/a.bin", "a")
        z.writestr("mods/modA/content/b.bin", "b")
    mod = man.install_archive(w3, str(arc), "Mod A", mod_id=5, file_id=1)
    # something (another tool / old DeckNxMods) nested the files and the registry still points to the old place
    man.disable(w3, mod.key)
    reg = man.list(w3)
    for m in reg:
        m.files = ["mods/mods/" + f[len("mods/"):] for f in m.files]
    man._save(w3, reg)
    shutil.rmtree(man.staging_dir(w3, mod.key))
    _put(gd, "mods/modA/content/a.bin", "a")                      # the files really live at the top level
    _put(gd, "mods/modA/content/b.bin", "b")
    _put(gd, "mods/mods/modZ/content/z.bin", "z")                 # plus a genuinely nested folder
    man.get(w3, mod.key).enabled = True
    reg = man.list(w3)
    reg[0].enabled = True
    man._save(w3, reg)
    issues = health.scan(man, w3)
    assert not any(i.id.startswith("missing:") for i in issues)    # reconciled, not "missing from the game"
    assert sorted(man.get(w3, mod.key).files) == ["mods/modA/content/a.bin", "mods/modA/content/b.bin"]
    assert any(i.id == "nested" for i in issues)
    msgs = health.fix_all(man, w3, issues)
    assert any("moved" in m.lower() or "flattened" in m.lower() for m in msgs)
    assert not (gd / "mods/mods").exists() and (gd / "mods/modZ/content/z.bin").is_file()
    for _ in range(2):                                             # Rescan / Fix all again: nothing to do, nothing new
        again = health.scan(man, w3)
        assert not any(i.id in ("nested",) or i.id.startswith("missing:") for i in again)
        assert not (gd / "mods/mods").exists()
        health.fix_all(man, w3, [i for i in again if i.fix and i.id != "unmanaged"])
        assert not (gd / "mods/mods").exists()
    assert sorted(man.get(w3, mod.key).files) == ["mods/modA/content/a.bin", "mods/modA/content/b.bin"]


def test_reconcile_moves_staging_copy_along(env):
    from decknxmods import layout
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    arc = tmp / "s.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("mods/modQ/content/s.bin", "s")
    mod = man.install_archive(w3, str(arc), "S", mod_id=6, file_id=1)
    reg = man.list(w3)
    reg[0].files = ["mods/Mods/modQ/content/s.bin"]
    man._save(w3, reg)
    stage = man.staging_dir(w3, mod.key)
    old = os.path.join(stage, "mods", "Mods", "modQ", "content", "s.bin")
    os.makedirs(os.path.dirname(old), exist_ok=True)
    open(old, "w").write("s")
    assert layout.reconcile_tracked(man, w3, str(gd)) == 1
    assert layout.reconcile_tracked(man, w3, str(gd)) == 0         # idempotent
    assert man.get(w3, mod.key).files == ["mods/modQ/content/s.bin"]
    assert os.path.isfile(os.path.join(stage, "mods", "modQ", "content", "s.bin"))


def test_zero_item_messages_explain_why(env):
    from decknxmods import health, layout
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    (gd / "mods" / "mods" / "empty").mkdir(parents=True)           # only an empty nested folder
    issue = next(i for i in health.scan(man, w3) if i.id == "nested")
    msg = health.apply_fix(man, w3, issue)
    assert msg.startswith("Moved 0 items") and "empty nested folder" in msg
    assert not (gd / "mods" / "mods").exists()
    assert "Nothing needed moving" in layout.describe({"moved": 0, "dupes": 0, "kept": 0, "cleaned": 0})
    dup = {"moved": 0, "dupes": 2, "kept": 0, "cleaned": 1}
    assert "already exist" in layout.describe(dup)
    # Unmanaged mods fix that adds nothing says why
    msg = health.apply_fix(man, w3, health.Issue("unmanaged", "info", "x", fix="adopt"))
    assert msg.startswith("Added 0 mods: ") and len(msg) > 30
    assert "already tracked" in msg or "no eligible" in msg


# ------------------------------------------------------------------ brand artwork
def test_brand_assets_exist_with_expected_sizes_and_are_exported(tmp_path, monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    import pathlib, pygame
    from decknxmods import art
    root = pathlib.Path(__file__).resolve().parent.parent
    for src in ("DNXM", "DECKNXMODS", "DNXMDECKNXMODS"):
        assert (root / "assets" / "brand" / f"{src}.png").is_file()
    pygame.init()
    sizes = {"icon.png": (256, 256), "icon-64.png": (64, 64), "cover.png": (600, 900), "header.png": (920, 430),
             "hero.png": (1920, 620)}
    for name, size in sizes.items():
        assert pygame.image.load(art.brand_path(name)).get_size() == size, name
    for name in ("logo.png", "wordmark.png"):
        img = pygame.image.load(art.brand_path(name))
        assert img.get_width() >= 300 and img.get_flags() & pygame.SRCALPHA
    assert pygame.image.load(str(root / "docs" / "banner.png")).get_size() == (1280, 400)
    out = art.export_art(str(tmp_path / "art"))
    assert set(out) == set(art.EXPORTS) and all(os.path.getsize(p) > 1000 for p in out.values())


def test_no_broken_image_references_and_no_placeholder_art():
    import pathlib, re
    root = pathlib.Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text(encoding="utf-8")
    for ref in re.findall(r'src="([^"]+)"|\]\((?!https?:|#)([^)\s]+)\)', readme):
        path = ref[0] or ref[1]
        assert (root / path).exists(), f"README references a missing file: {path}"
    src = (root / "decknxmods" / "art.py").read_text(encoding="utf-8")
    assert "_emblem" not in src and "draw.polygon" not in src                # the procedural placeholder is gone


def test_home_header_draws_wordmark_and_icon_loads(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    import pygame
    from decknxmods.ui import gfx
    pygame.init()
    pygame.display.set_mode((64, 64))
    img = gfx.brand_image("wordmark.png", gfx.HEADER_H - 14)
    assert img is not None and img.get_height() <= gfx.HEADER_H - 14 and img.get_width() > img.get_height() * 3
    assert gfx.brand_image("nope.png", 40) is None                            # missing file: cosmetic, no crash


# ------------------------------------------------------------------ startup update check + header button
def test_release_version_comparison():
    from decknxmods.updates import is_newer_release as n, parse_version
    assert n("v0.5.13", "0.5.12") and n("0.10.0", "0.9.9") and n("1.0", "0.99.99") and n("0.5.12.1", "0.5.12")
    assert not n("0.5.12", "0.5.12") and not n("v0.5.12", "0.5.12") and not n("0.5.12.0", "0.5.12")   # equal
    assert not n("0.5.11", "0.5.12") and not n("0.4.99", "0.5.0")                                       # older
    assert n("0.6.0-rc1", "0.5.12")                                                                     # newer number
    assert not n("0.5.12-rc1", "0.5.12") and n("0.5.12", "0.5.12-rc1")                                  # pre-release rules
    assert not n("", "0.5.12") and not n("latest", "0.5.12") and not n("0.5.13", "")                    # garbage: never newer
    assert parse_version("v1.2.3") == ((1, 2, 3), False) and parse_version("x") == ((), False)


class _FakeResp:
    def __init__(self, status=200, data=None):
        self.status_code, self._d = status, data or {}

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_app_update_check_newer_equal_and_uses_short_timeout(monkeypatch):
    import requests
    from decknxmods import __version__, updates
    seen = {}

    def fake_get(url, headers=None, timeout=None, **kw):
        seen.update(url=url, timeout=timeout, headers=headers)
        return _FakeResp(200, {"tag_name": "v99.0.0", "html_url": "https://github.com/x/y/releases/tag/v99.0.0",
                               "assets": [], "body": "notes"})

    monkeypatch.setattr(requests, "get", fake_get)
    info = updates.check_app_update("x/y", timeout=6)
    assert info["newer"] is True and info["latest"] == "99.0.0" and seen["timeout"] == 6
    assert seen["headers"]["User-Agent"].startswith("DeckNxMods/")
    monkeypatch.setattr(requests, "get", lambda *a, **k: _FakeResp(200, {"tag_name": "v" + __version__, "assets": []}))
    assert updates.check_app_update("x/y")["newer"] is False


@pytest.mark.parametrize("failure", ["timeout", "connection", "ratelimit", "notfound"])
def test_startup_update_check_fails_silently(monkeypatch, failure):
    import requests
    from types import SimpleNamespace
    from decknxmods import updates
    from decknxmods.app import App, STARTUP_UPDATE_TIMEOUT
    assert STARTUP_UPDATE_TIMEOUT <= 8

    def fake_get(*a, **k):
        if failure == "timeout":
            raise requests.Timeout("slow")
        if failure == "connection":
            raise requests.ConnectionError("offline")
        return _FakeResp(403 if failure == "ratelimit" else 404)

    monkeypatch.setattr(requests, "get", fake_get)
    with pytest.raises(RuntimeError):
        updates.check_app_update("x/y", timeout=STARTUP_UPDATE_TIMEOUT)
    from decknxmods.ui import screens
    toasts, popups = [], []
    app = SimpleNamespace(update_busy=False, update_state="", update_info=None, toast=lambda *a, **k: toasts.append(a),
                          settings=SimpleNamespace(update_repo="x/y", github_token=""))
    monkeypatch.setattr(screens, "run_async", lambda a, work, ok=None, err=None: _run_sync(work, ok, err))
    monkeypatch.setattr("decknxmods.ui.base.message", lambda *a, **k: popups.append(a))
    App.check_update(app, silent=True, timeout=STARTUP_UPDATE_TIMEOUT)
    assert toasts == [] and popups == [] and app.update_info is None and app.update_state == ""
    assert App.update_available.fget(app) is False


def _run_sync(work, ok, err):
    try:
        res = work()
    except Exception as e:  # noqa: BLE001
        err and err(e)
    else:
        ok and ok(res)


def test_update_button_visibility_label_and_gamepad(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    import pygame
    from types import SimpleNamespace
    from decknxmods.ui import gfx, screens
    from decknxmods.ui import input as inp
    pygame.init()
    pygame.display.set_mode((1280, 800))
    opened = []
    app = SimpleNamespace(
        update_info=None, games=[], settings=SimpleNamespace(api_key="", nexus_user="", nexus_premium=False,
                                                              show_hints=True, extra_library_paths=[]),
        downloads=SimpleNamespace(active_count=lambda: 0), status_line=lambda: "", stack=[],
        confirm_update=lambda: opened.append("update"), push=lambda s: None, toast=lambda *a, **k: None)
    app.update_available = False
    home = screens.HomeScreen.__new__(screens.HomeScreen)
    home.app, home.t, home.hits, home.hdr_focus, home.counts, home.detected = app, 0.0, [], False, {}, {}
    home.grid = screens.ScrollGrid(3, 292, 24, 500)
    home.add_hit = lambda r, fn: home.hits.append((r, fn))
    home.draw_header = lambda *a, **k: None
    surf = pygame.Surface((1280, 800))
    home.draw(surf)
    assert home.update_rect is None                                  # up to date / offline: no button
    home.handle_action(inp.UP)
    assert home.hdr_focus is False                                   # nothing to focus either
    app.update_available = True
    app.update_info = {"newer": True, "latest": "0.9.1"}
    assert home.update_label() == "Update v0.9.1"
    home.draw(surf)
    assert home.update_rect is not None and home.update_rect.y < 100  # in the top bar
    assert any(fn is app.confirm_update for _, fn in home.hits)       # touch / click
    home.handle_action(inp.UP)                                        # gamepad: up from the first row
    assert home.hdr_focus is True and home.hints()[0] == ("A", "Update v0.9.1")
    home.handle_action(inp.A)
    assert opened == ["update"]
    home.handle_action(inp.DOWN)
    assert home.hdr_focus is False
    app.update_available = False
    home.hdr_focus = True
    home.handle_action(inp.A)                                         # button vanished meanwhile: no phantom action
    assert opened == ["update"] and home.hdr_focus is False


def test_confirm_update_opens_release_page_when_not_installed(monkeypatch):
    from types import SimpleNamespace
    from decknxmods import selfupdate
    from decknxmods.app import App
    monkeypatch.setattr(selfupdate, "app_dir", lambda: None)
    urls = []
    app = SimpleNamespace(update_info={"newer": True, "latest": "9.9.9", "url": "https://github.com/x/y/releases/tag/v9.9.9"},
                          toast=lambda *a, **k: None, open_url=urls.append,
                          settings=SimpleNamespace(update_repo="x/y"))
    App.confirm_update(app)
    assert urls == ["https://github.com/x/y/releases/tag/v9.9.9"]


def test_install_grid_art_replaces_old_artwork_and_other_extensions(tmp_path):
    from decknxmods import art, steam_shortcuts as sc
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    cfg, sid = tmp_path / "cfg", 2147483777
    grid = cfg / "grid"
    grid.mkdir(parents=True)
    (grid / f"{sid}p.png").write_bytes(b"OLD")
    (grid / f"{sid}.jpg").write_bytes(b"OLD-JPG")                       # an older header saved as .jpg would win
    (grid / "someone-elses-game.png").write_bytes(b"KEEP")
    art_dir = tmp_path / "art"
    art.export_art(str(art_dir))
    assert sc.install_grid_art(str(cfg), sid, str(art_dir)) == 5
    assert (grid / f"{sid}p.png").read_bytes() == (art_dir / "cover.png").read_bytes()
    assert (grid / f"{sid}.png").read_bytes() == (art_dir / "header.png").read_bytes()
    assert not (grid / f"{sid}.jpg").exists() and (grid / "someone-elses-game.png").read_bytes() == b"KEEP"
    assert not list(grid.glob("*.tmp"))
    assert sc.install_grid_art(str(cfg), sid, str(art_dir)) == 5      # idempotent


def test_refresh_art_only_touches_existing_shortcuts(tmp_path, monkeypatch):
    from decknxmods import art, steam_shortcuts as sc
    cfg = tmp_path / "userdata" / "1" / "config"
    cfg.mkdir(parents=True)
    monkeypatch.setattr(sc, "userdata_config_dirs", lambda: [str(cfg)])
    art_dir = tmp_path / "art"
    art.export_art(str(art_dir))
    assert sc.refresh_art("/x/DeckNxMods", str(art_dir)) == 0          # no shortcuts.vdf: nothing is created
    (cfg / "shortcuts.vdf").write_bytes(sc.dumps({"shortcuts": {}}))
    assert sc.refresh_art("/x/DeckNxMods", str(art_dir)) == 5
    sid = sc.shortcut_id('"/x/DeckNxMods"', "DeckNxMods")
    assert (cfg / "grid" / f"{sid}_hero.png").is_file()


def test_build_config_bundles_brand_assets():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    wf = (root / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    assert '--add-data "decknxmods/data:decknxmods/data"' in wf        # the whole data dir, brand/ included
    assert "decknxmods/data/brand" in wf and "--refresh-steam-art" in wf
    assert "refresh-steam-art" in (root / "packaging" / "install.sh").read_text(encoding="utf-8")
    ignore = (root / ".gitignore").read_text(encoding="utf-8")
    assert "brand" not in ignore and "*.png" not in ignore              # the assets are tracked, not ignored
    for n in ("icon", "icon-64", "cover", "header", "hero", "logo", "wordmark"):
        assert (root / "decknxmods" / "data" / "brand" / f"{n}.png").is_file()


# ------------------------------------------------------------------ in-app update refreshes the artwork
def _perform_with_fake_release(env, tmp_path, monkeypatch):
    _, config, _, _ = env
    from decknxmods import selfupdate
    importlib.reload(selfupdate)
    tar, sha, _digest = _fake_release(tmp_path)
    app = tmp_path / "data" / "app"
    app.mkdir(parents=True)
    (app / "DeckNxMods").write_bytes(b"OLD")
    files = {"u1": tar, "u2": sha}
    monkeypatch.setattr(selfupdate, "download", lambda asset, dest, token="", progress=None:
                        (open(dest, "wb").write(open(files[asset["url"]], "rb").read()), dest)[1])
    info = {"latest": "9.9.9", "asset": {"name": tar.name, "url": "u1"}, "sha_asset": {"name": sha.name, "url": "u2"}}
    return selfupdate, info, app


def test_perform_runs_the_new_app_to_refresh_steam_art_after_the_swap(env, tmp_path, monkeypatch):
    selfupdate, info, app = _perform_with_fake_release(env, tmp_path, monkeypatch)
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw, (app / "DeckNxMods").read_bytes()))     # what is on disk at that moment
        return type("R", (), {"returncode": 0, "stdout": "Steam artwork refreshed (5 file(s))"})()

    monkeypatch.setattr(selfupdate.subprocess, "run", fake_run)
    assert selfupdate.perform(info, target=str(app)) == str(app)
    assert len(calls) == 1
    cmd, kw, exe_bytes = calls[0]
    assert cmd == [str(app / "DeckNxMods"), "--refresh-steam-art"]
    assert exe_bytes == b"NEW BINARY"                                  # runs AFTER the new files are in place
    assert kw["timeout"] <= 60 and kw["env"]["SDL_VIDEODRIVER"] == "dummy"


@pytest.mark.parametrize("failure", ["oserror", "timeout", "exit1"])
def test_artwork_refresh_failure_never_aborts_the_update(env, tmp_path, monkeypatch, failure):
    import subprocess
    selfupdate, info, app = _perform_with_fake_release(env, tmp_path, monkeypatch)

    def fake_run(cmd, **kw):
        if failure == "oserror":
            raise FileNotFoundError("no such executable")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(cmd, 45)
        return type("R", (), {"returncode": 1, "stdout": "Steam userdata folder not found"})()

    monkeypatch.setattr(selfupdate.subprocess, "run", fake_run)
    assert selfupdate.perform(info, target=str(app)) == str(app)         # update still succeeds
    assert (app / "DeckNxMods").read_bytes() == b"NEW BINARY"
    assert selfupdate.refresh_branding(str(app)) is False


def test_refresh_steam_art_cli_handles_missing_steam_and_refreshes_desktop_icon(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    from decknxmods import art, steam_shortcuts as sc
    monkeypatch.setattr(sc, "userdata_config_dirs", lambda: [])          # Steam not installed
    out = tmp_path / "art"
    art.export_art(str(out))
    assert sc.refresh_art("/x/DeckNxMods", str(out)) == 0                # nothing to do, no exception
    assert art.refresh_desktop_icon(str(out)) is False                   # no menu entry: nothing is created
    assert not os.path.exists(art.desktop_icon_path())
    icon = tmp_path / "xdg" / "icons" / "hicolor" / "256x256" / "apps" / "decknxmods.png"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(b"OLD ICON")
    assert art.refresh_desktop_icon(str(out)) is True
    assert icon.read_bytes() == (out / "icon.png").read_bytes() and not list(icon.parent.glob("*.tmp"))


# ------------------------------------------------------------------ 0.5.13.1: home header layout, 4-part versions
def test_four_part_release_versions_compare_correctly():
    from decknxmods.updates import is_newer_release as n
    assert n("0.5.13.1", "0.5.13") and n("v0.5.13.1", "0.5.13") and n("V0.5.13.1", "v0.5.13")
    assert n("0.5.14", "0.5.13.1") and n("0.5.13.2", "0.5.13.1") and n("0.5.13.10", "0.5.13.9")
    assert not n("0.5.13", "0.5.13.1") and not n("0.5.13.1", "0.5.13.1") and not n("v0.5.13.0", "0.5.13")


def test_version_is_0_5_13_13():
    from decknxmods import __version__, updates
    assert __version__ == "0.5.13.13"
    assert updates.is_newer_release("v0.5.13.13", "0.5.13.12") and not updates.is_newer_release("0.5.13.12", "0.5.13.13")


def _home_for_layout(update: bool, scale: float = 1.0):
    import pygame
    from types import SimpleNamespace
    from decknxmods.ui import gfx, screens
    pygame.init()
    pygame.display.set_mode((int(1280 * scale), int(800 * scale)))
    gfx.set_scale(scale)
    app = SimpleNamespace(update_info={"newer": True, "latest": "0.5.14"} if update else None, games=[],
                          update_available=update,
                          settings=SimpleNamespace(api_key="", nexus_user="", nexus_premium=False, show_hints=True,
                                                   extra_library_paths=[]),
                          downloads=SimpleNamespace(active_count=lambda: 0), status_line=lambda: "", stack=[],
                          confirm_update=lambda: None)
    home = screens.HomeScreen.__new__(screens.HomeScreen)
    home.app, home.t, home.hits, home.hdr_focus, home.counts, home.detected = app, 0.0, [], False, {}, {}
    home.grid = screens.ScrollGrid(3, 292, 24, 500)
    home.add_hit = lambda r, fn: home.hits.append((r, fn))
    home.draw(pygame.Surface((int(1280 * scale), int(800 * scale))))
    return home


@pytest.mark.parametrize("scale", [1.0, 1.5, 1.25])
def test_home_header_wordmark_is_truly_centred_at_any_window_size(monkeypatch, scale):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    from decknxmods.ui import base, gfx
    try:
        for update in (True, False):
            home = _home_for_layout(update=update, scale=scale)
            m = home.mark_rect                                              # physical px
            assert m is not None
            cx, cy = m.centerx / scale, m.centery / scale                   # back to logical 1280x800
            assert abs(cx - 640) <= 2, f"wordmark centre x {cx} (update={update}, scale={scale})"
            assert 40 <= m.height / scale <= 44.5                           # large, readable
            exit_btn = min((r for r, _ in home.hits if r.x < 40), key=lambda r: r.x)
            down = max((r for r, _ in home.hits if r.y < gfx.HEADER_H), key=lambda r: r.x)
            assert abs(cy - exit_btn.centery) <= 2 and abs(cy - down.centery) <= 2     # shared vertical midline
            assert m.top / scale >= 12                                       # comfortable padding from the window edge
            assert exit_btn.right < m.left / scale - 8 and down.left > m.right / scale + 8
            if update:
                ub = home.update_rect
                assert down.left - ub.right == 12 and ub.left > m.right / scale + 10
                assert abs(ub.centery - cy) <= 2
    finally:
        gfx.set_scale(1.0)


def test_home_header_without_update_has_no_button_and_same_logo_position(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    home = _home_for_layout(update=False)
    assert home.update_rect is None


def test_hero_is_the_handmade_artwork_and_generator_never_overwrites_it():
    import pathlib, pygame
    root = pathlib.Path(__file__).resolve().parent.parent
    hero = root / "decknxmods" / "data" / "brand" / "hero.png"
    assert pygame.image.load(str(hero)).get_size() == (1920, 620)
    gen = (root / "tools" / "make_brand.py").read_text(encoding="utf-8")
    assert not any("hero.png" in l and "save(" in l for l in gen.splitlines())
    assert not (root / "arthero.jpeg").exists() and not (root / "assets" / "brand" / "arthero.jpeg").exists()
    for n in ("logo", "header", "cover", "icon", "icon-64", "wordmark"):
        assert (root / "decknxmods" / "data" / "brand" / f"{n}.png").is_file()


# ------------------------------------------------------------------ Witcher 3: deep content hoist, stubs, container noise
def test_deep_content_paths_normalise(env):
    from decknxmods import layout
    tmp, config, games, mm = env
    w3, _ = _w3(env, tmp)
    n = lambda p: layout.norm_rel(w3, p)                                                       # noqa: E731
    assert n("mods/modbrothersinarms/Mods/modbrothersinarms/content/blob0.bundle") == \
        "mods/modbrothersinarms/content/blob0.bundle"
    assert n("Mods/modfoo/Mods/modfoo/scripts/game/a.ws") == "mods/modfoo/scripts/game/a.ws"
    assert n("mods/modfoo/Archive-1-0/content/metadata.store") == "mods/modfoo/content/metadata.store"
    assert n("mods/modfoo/sub/modbar/content/x.bundle") == "mods/modbar/content/x.bundle"
    assert n("mods/modfoo/content/dlc/scripts/x.ws") == "mods/modfoo/content/dlc/scripts/x.ws"   # untouched
    assert n("mods/modfoo/bundles/x/content/y.bundle") == "mods/modfoo/bundles/x/content/y.bundle"


def test_install_flattens_deeply_nested_witcher_mod(env):
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    arc = tmp / "bia.zip"
    with zipfile.ZipFile(arc, "w") as z:
        z.writestr("Mods/modbrothersinarms/Mods/modbrothersinarms/content/blob0.bundle", "b")
        z.writestr("Mods/modbrothersinarms/Mods/modbrothersinarms/content/metadata.store", "m")
        z.writestr("Mods/modbrothersinarms/Readme.txt", "hi")
    mod = man.install_archive(w3, str(arc), "Brothers in Arms", mod_id=77, file_id=1)
    assert (gd / "mods/modbrothersinarms/content/blob0.bundle").is_file()
    assert not (gd / "mods/modbrothersinarms/Mods").exists()
    assert "mods/modbrothersinarms/content/metadata.store" in mod.files


def test_health_flags_and_fix_hoists_nested_mod_folders(env):
    from decknxmods import health, layout
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    _put(gd, "mods/modbrothersinarms/Mods/modbrothersinarms/content/blob0.bundle", "b")
    _put(gd, "mods/modbrothersinarms/Mods/modbrothersinarms/content/metadata.store", "m")
    _put(gd, "mods/modarchived/Some Archive-12-1/content/x.bundle", "x")          # anonymous archive subfolder
    _put(gd, "mods/modok/content/ok.bundle", "ok")                                   # a healthy mod, must not move
    _put(gd, "mods/modscripts/scripts/game/a.ws", "ws")                              # scripts-only mod is fine
    assert [k for _, k in layout.mod_dir_problems(w3, str(gd))] == ["nested", "nested"]
    issue = next(i for i in health.scan(man, w3) if i.id == "badmods")
    assert issue.severity == "error" and "Malformed mod folders (2)" in issue.title
    assert "modbrothersinarms" in issue.detail and issue.fix == "flatten"
    msg = health.apply_fix(man, w3, issue)
    assert "hoisted" in msg
    assert (gd / "mods/modbrothersinarms/content/blob0.bundle").is_file()
    assert (gd / "mods/modbrothersinarms/content/metadata.store").is_file()
    assert not (gd / "mods/modbrothersinarms/Mods").exists()
    assert (gd / "mods/modarchived/content/x.bundle").is_file() and not (gd / "mods/modarchived/Some Archive-12-1").exists()
    assert (gd / "mods/modok/content/ok.bundle").read_text() == "ok" and (gd / "mods/modscripts/scripts/game/a.ws").is_file()
    assert not any(i.id == "badmods" for i in health.scan(man, w3))                   # a rescan is clean
    assert "Nothing needed moving" in health.apply_fix(man, w3, issue)               # and the fix is idempotent


def test_empty_and_readme_only_mod_stubs_are_flagged_and_removed(env):
    from decknxmods import health, layout
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    (gd / "mods" / "modempty").mkdir(parents=True)
    (gd / "mods" / "modhollow" / "content").mkdir(parents=True)                        # content/ without any file
    _put(gd, "mods/modreadme/Readme.txt", "no mod in here")
    _put(gd, "mods/modreadme/screenshot.png", "img")
    _put(gd, "mods/modreal/content/r.bundle", "r")
    _put(gd, "mods/notamod/anything.txt", "only mod* folders are inspected")
    probs = dict((os.path.basename(p), k) for p, k in layout.mod_dir_problems(w3, str(gd)))
    assert probs == {"modempty": "stub", "modhollow": "stub", "modreadme": "stub"}
    issues = health.scan(man, w3)
    bad = next(i for i in issues if i.id == "badmods")
    assert bad.severity == "error" and "empty stub" in bad.detail
    msgs = health.fix_all(man, w3, issues)
    assert any("removed 3 empty mod folder(s)" in m for m in msgs)
    assert sorted(os.listdir(gd / "mods")) == ["modreal", "notamod"]
    assert not any(i.id == "badmods" for i in health.scan(man, w3))


def test_stub_with_real_unknown_files_is_kept_but_reported(env):
    from decknxmods import health, layout
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    _put(gd, "mods/mododd/thing.dll", "binary")
    issue = next(i for i in health.scan(man, w3) if i.id == "badmods")
    msg = health.apply_fix(man, w3, issue)
    assert (gd / "mods/mododd/thing.dll").is_file() and "left alone" in msg           # never deletes unknown files


def test_container_filenames_do_not_count_as_conflicts(env):
    from decknxmods import health
    tmp, config, games, mm = env
    w3, gd = _w3(env, tmp)
    man = mm.ModManager(config.Settings())
    for i, n in enumerate(("Alpha", "Beta"), 1):
        arc = tmp / f"{n}.zip"
        with zipfile.ZipFile(arc, "w") as z:
            z.writestr(f"mods/mod{n}/content/blob0.bundle", n)
            z.writestr(f"mods/mod{n}/content/metadata.store", n)
            z.writestr(f"mods/mod{n}/content/blob1.bundle", n)
        man.install_archive(w3, str(arc), n, mod_id=i, file_id=1)
    # same container names in different mod folders are different files: no conflict
    assert health.conflicts(man, w3) == {} and health.conflict_index(man, w3) == {}
    assert not [i for i in health.scan(man, w3) if i.id.startswith("conflict:")]
    # real shared files are still reported
    assert health.is_container_noise("mods/modX/content/Metadata.Store") and health.is_container_noise("blob0.bundle")
    assert not health.is_container_noise("mods/modX/scripts/game/blob0.ws")
    for n in ("Alpha", "Beta"):
        _put(gd, f"mods/mod{n}/scripts/local/shared.ws", n)
    reg = man.list(w3)
    for m in reg:
        m.files = list(m.files) + [f"mods/mod{m.name}/scripts/local/shared.ws"]
        m.files.append(f"mods/mod{m.name}/content/en.w3strings")
    man._save(w3, reg)
    keys = health.conflicts(man, w3)
    assert "scripts/local/shared.ws" in keys and "content/blob0.bundle" not in keys and "content/metadata.store" not in keys


class _RLResp:
    def __init__(self, status=200, headers=None, payload=None):
        self.status_code, self.headers, self._p = status, headers or {}, payload if payload is not None else {}
        self.text = ""

    def json(self):
        return self._p


def _rl_client(monkeypatch, responses):
    from decknxmods import nexus
    calls = []
    c = nexus.NexusClient("test-key-not-real")
    monkeypatch.setattr(nexus.time, "sleep", lambda s: calls.append(("sleep", s)))

    def fake(*a, **k):
        calls.append(("req", a[0] if a else ""))
        return responses.pop(0)

    monkeypatch.setattr(c.session, "get", fake)
    monkeypatch.setattr(c.session, "post", fake)
    return c, calls


def test_rate_limit_zero_remaining_pauses_further_requests(monkeypatch):
    from decknxmods import nexus
    c, calls = _rl_client(monkeypatch, [_RLResp(200, {"X-RL-Hourly-Remaining": "0", "X-RL-Daily-Remaining": "900"}, {})])
    c._v1("/users/validate.json")
    with pytest.raises(nexus.NexusError) as e:
        c._v1("/users/validate.json")
    assert e.value.status == 429 and "hourly" in str(e.value) and "Wait" in str(e.value)
    assert [x for x in calls if x[0] == "req"] == [("req", nexus.V1 + "/users/validate.json")]  # 2nd call never sent


def test_rate_limit_low_remaining_slows_down_and_429_in_graphql(monkeypatch):
    from decknxmods import nexus
    c, calls = _rl_client(monkeypatch, [_RLResp(200, {"X-RL-Hourly-Remaining": "3"}, {}),
                                        _RLResp(429, {"Retry-After": "30"}, {})])
    c._v1("/users/validate.json")
    with pytest.raises(nexus.NexusError) as e:
        c._gql("query { x }")                       # low quota: slept first, then Nexus answers 429
    assert ("sleep", nexus.RATE_SLOW_DELAY) in calls and e.value.status == 429
    with pytest.raises(nexus.NexusError) as e2:
        c._gql("query { x }")                       # now paused locally, no request is made
    assert "30" in str(e2.value) or "Wait" in str(e2.value)
    assert len([x for x in calls if x[0] == "req"]) == 2


def test_no_polish_ui_strings_left():
    import pathlib, re
    root = pathlib.Path(__file__).resolve().parent.parent / "decknxmods"
    pl = re.compile(r"[ąćęłńśźżĄĆĘŁŃŚŹŻ]|Anulowano|Zaktualizowano")
    bad = [f"{f.name}:{i}" for f in root.rglob("*.py") for i, ln in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
           if pl.search(ln) and not ln.lstrip().startswith("#")]
    assert not bad, bad


def _vdf_entry(**kw):
    base = {"AppName": "DeckNxMods", "Exe": '"/home/deck/.local/share/DeckNxMods/app/DeckNxMods"'}
    base.update(kw)
    return base


def test_refresh_art_uses_the_appid_stored_in_shortcuts_vdf(tmp_path, monkeypatch):
    """A shortcut added by hand / by an old version has an appid we would not compute: art must go to ITS id."""
    from decknxmods import art, steam_shortcuts as sc
    cfg = tmp_path / "userdata" / "1" / "config"
    cfg.mkdir(parents=True)
    monkeypatch.setattr(sc, "userdata_config_dirs", lambda: [str(cfg)])
    art_dir = tmp_path / "art"
    art.export_art(str(art_dir))
    stored = -1234567891                                        # Steam stores appid as signed 32-bit
    (cfg / "shortcuts.vdf").write_bytes(sc.dumps({"shortcuts": {
        "0": {"AppName": "Other game", "Exe": '"/x/other"', "appid": 5},
        "1": _vdf_entry(appid=stored)}}))
    assert sc.refresh_art("/somewhere/else/DeckNxMods", str(art_dir)) == 5
    uid = stored & 0xFFFFFFFF
    grid = cfg / "grid"
    assert (grid / f"{uid}_hero.png").is_file() and (grid / f"{uid}p.png").is_file()
    assert not (grid / "5p.png").exists()                       # other shortcuts are left alone
    computed = sc.shortcut_id('"/somewhere/else/DeckNxMods"', "DeckNxMods")
    assert not (grid / f"{computed}_hero.png").exists()


def test_refresh_art_matches_by_exe_and_falls_back_to_computed_id(tmp_path, monkeypatch):
    from decknxmods import art, steam_shortcuts as sc
    cfg = tmp_path / "userdata" / "1" / "config"
    cfg.mkdir(parents=True)
    monkeypatch.setattr(sc, "userdata_config_dirs", lambda: [str(cfg)])
    art_dir = tmp_path / "art"
    art.export_art(str(art_dir))
    exe = str(tmp_path / "app" / "DeckNxMods")
    # renamed shortcut, no stored appid: found through its Exe, id computed the way Steam does
    (cfg / "shortcuts.vdf").write_bytes(sc.dumps({"shortcuts": {"0": {"AppName": "Mod manager", "Exe": f'"{exe}"'}}}))
    assert sc.refresh_art(exe, str(art_dir)) == 5
    assert (cfg / "grid" / f"{sc.shortcut_id(chr(34) + exe + chr(34), 'Mod manager')}_hero.png").is_file()
    # unreadable shortcuts.vdf must not crash an update
    (cfg / "shortcuts.vdf").write_bytes(b"garbage")
    assert sc.refresh_art(exe, str(art_dir)) == 5               # falls back to the computed id


def test_install_script_always_refreshes_artwork_after_steam_step():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parent.parent / "packaging" / "install.sh").read_text(encoding="utf-8")
    tail = src[src.index("--add-to-steam"):]
    assert any(ln.startswith('"$BIN" --refresh-steam-art') for ln in tail.splitlines())   # top level, not inside an if


def test_update_from_old_v1_shortcut_replaces_every_old_image(tmp_path, monkeypatch):
    """Old shortcut (lower-case keys, other install path, unsigned/negative appid) on TWO accounts, with stale
    jpg/jpeg/webp images: all of them are replaced for the stored appid and only for it."""
    from decknxmods import art, steam_shortcuts as sc
    art_dir = tmp_path / "art"
    art.export_art(str(art_dir))
    new = (art_dir / "hero.png").read_bytes()
    cfgs = []
    for uid, appid in (("111", -1500000001), ("222", 2800000003)):      # signed and "already unsigned" forms
        cfg = tmp_path / "userdata" / uid / "config"
        (cfg / "grid").mkdir(parents=True)
        (cfg / "shortcuts.vdf").write_bytes(sc.dumps({"shortcuts": {
            "0": {"appname": "deckNxMods", "exe": '"/home/deck/DeckNxMods-1.0/DeckNxMods"', "appid": appid}}}))
        u = appid & 0xFFFFFFFF
        for fn in (f"{u}_hero.png", f"{u}p.jpg", f"{u}.jpeg", f"{u}_logo.webp", f"{u}_hero.jpg"):
            (cfg / "grid" / fn).write_bytes(b"OLD V1 ART")
        cfgs.append((cfg, u))
    monkeypatch.setattr(sc, "userdata_config_dirs", lambda: [str(c) for c, _ in cfgs])
    n = sc.refresh_art("/home/deck/.local/share/DeckNxMods/app/DeckNxMods", str(art_dir))
    assert n == 10                                                       # 5 images x 2 accounts
    for cfg, u in cfgs:
        grid = cfg / "grid"
        assert (grid / f"{u}_hero.png").read_bytes() == new
        assert {f.name for f in grid.iterdir()} == {f"{u}p.png", f"{u}.png", f"{u}_hero.png", f"{u}_logo.png",
                                                    f"{u}_icon.png"}   # stale jpg/jpeg/webp gone, nothing extra


def test_shortcut_matching_is_case_insensitive_and_unsigned(tmp_path):
    from decknxmods import steam_shortcuts as sc
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "shortcuts.vdf").write_bytes(sc.dumps({"Shortcuts": {
        "0": {"AppName": "Something else", "Exe": '"/usr/bin/other"', "appid": 7},
        "1": {"APPNAME": "Other name", "EXE": '"/opt/DeckNxMods.sh"', "AppId": -2},      # matched through the exe name
        "2": {"appname": "decknxmods", "exe": "/x/y/z", "appid": "-3"}}}))
    assert sc.existing_shortcut_ids(str(cfg), "/nowhere/DeckNxMods") == {(-2) & 0xFFFFFFFF, (-3) & 0xFFFFFFFF}


def test_refresh_logs_appids_and_files(tmp_path, monkeypatch):
    from decknxmods import art, log, steam_shortcuts as sc
    cfg = tmp_path / "userdata" / "1" / "config"
    cfg.mkdir(parents=True)
    (cfg / "shortcuts.vdf").write_bytes(sc.dumps({"shortcuts": {"0": _vdf_entry(appid=-5)}}))
    monkeypatch.setattr(sc, "userdata_config_dirs", lambda: [str(cfg)])
    art_dir = tmp_path / "art"
    art.export_art(str(art_dir))
    lines = []
    monkeypatch.setattr(log, "info", lambda msg, *a: lines.append(msg % a))
    sc.refresh_art("/x/DeckNxMods", str(art_dir))
    text = "\n".join(lines)
    assert str((-5) & 0xFFFFFFFF) in text and "_hero.png" in text and "5 file(s)" in text


def test_startup_art_check_runs_once_per_version(tmp_path, monkeypatch):
    """The NEW binary heals the artwork itself on its first start (an old updater never ran its refresh)."""
    from decknxmods import art, steam_shortcuts as sc
    cfg = tmp_path / "userdata" / "1" / "config"
    cfg.mkdir(parents=True)
    monkeypatch.setattr(sc, "userdata_config_dirs", lambda: [str(cfg)])
    art_dir = tmp_path / "art"
    art.export_art(str(art_dir))
    marker_dir = tmp_path / "data"
    marker_dir.mkdir()
    exe = "/x/DeckNxMods"
    assert sc.refresh_if_stale(exe, str(art_dir), str(marker_dir), "9.9") == 0      # no shortcut yet: retry next time
    assert not (marker_dir / sc.ART_MARKER).exists()
    (cfg / "shortcuts.vdf").write_bytes(sc.dumps({"shortcuts": {"0": _vdf_entry(appid=-9)}}))
    assert sc.refresh_if_stale(exe, str(art_dir), str(marker_dir), "9.9") == 5
    assert (marker_dir / sc.ART_MARKER).read_text() == "9.9"
    assert sc.refresh_if_stale(exe, str(art_dir), str(marker_dir), "9.9") == 0      # same version: nothing to do
    assert sc.refresh_if_stale(exe, str(art_dir), str(marker_dir), "10.0") == 5     # next version: refreshed again


def test_app_wires_startup_art_and_logged_refresh_flag():
    import inspect
    from decknxmods import app
    src = inspect.getsource(app)
    assert "_startup_art" in src and "refresh_if_stale" in src and "log.setup()" in src
    assert "import threading" in src


def test_changelog_split_from_readme():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text(encoding="utf-8")
    log = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "New in 0.4.0" in log and "New in 0.5.13.6" in log and log.index("0.5.13.6") < log.index("0.4.0")
    assert "New in 0." not in readme                                     # history lives in CHANGELOG.md only
    assert "(CHANGELOG.md)" in readme and "github.com/NaxsiuTv/deck-nx-mods/releases" in readme
    heads = [ln for ln in readme.splitlines() if ln.startswith("## ")]
    assert heads.index("## Installing on a Steam Deck") == heads.index("## Features") + 1
    assert "## Support the project" not in readme
    for must in ("Disclaimer:", "## License", "## Trademark & Naming Notice"):
        assert must in readme


NASTY = "\u200b"


def test_text_helpers_never_raise_on_empty_or_zero_width_strings():
    import pygame
    from decknxmods.ui import gfx
    pygame.font.init()
    surf = pygame.Surface((400, 200))
    for t in ("", " ", "   ", NASTY, NASTY * 5, "\r", "\r\n\t", "a" + NASTY + "b", None, "\ufeff\u2060", 0):
        r = gfx.text(surf, t, (10, 10), 20)
        gfx.text(surf, t, (10, 40), 20, max_w=50)
        gfx.text_ink(surf, t, (50, 80), 18, anchor="midleft")
        gfx.text_size(t, 20)
        assert isinstance(gfx.wrap(t, 20, 200), list) and r.w >= 0
    assert gfx.printable("a\u200bb\r\n") == "ab" and gfx.printable(None) == ""
    assert gfx.wrap("x\r\n\r\n" + NASTY + "\ny", 20, 300) == ["x", "", "", "y"]


def test_mod_detail_screen_draws_with_empty_zero_width_and_missing_fields(monkeypatch):
    """Regression: 'Text has zero width' aborted ModDetailScreen's frame on a real Deck."""
    from unittest.mock import MagicMock
    import pygame
    from decknxmods.ui import gfx, screens
    pygame.font.init()
    monkeypatch.setattr(screens, "run_async", lambda *a, **k: None)
    app = MagicMock()
    app.client = None
    app.status_line.return_value = ""
    app.images.get.return_value = None
    app.mods.find.return_value = None
    app.update_available = False
    app.inputs.text_mode = False
    g = screens.GameProfile.from_dict({"id": "w3", "name": "W3", "nexus_domain": "witcher3"})
    mods = [
        {"mod_id": 1, "name": NASTY, "summary": NASTY * 2, "author": "", "version": NASTY, "uploader": None,
         "description": "Line1\r\n\r\n" + NASTY + "\n\n   \n" + NASTY + " " + NASTY + "\nText" + NASTY + "here\n\n\n"},
        {"mod_id": 2},                                                         # nearly everything missing
        {"mod_id": 3, "name": "Ok", "description": None, "summary": None, "created": "", "updated": ""},
    ]
    old = gfx.SCALE
    try:
        for sc in (1.0, 1.5):
            gfx.set_scale(sc)
            surf = pygame.Surface((int(1280 * sc), int(800 * sc)))
            for m in mods:
                scr = screens.ModDetailScreen(app, g, m)
                scr.loading = scr.files_loading = False
                scr.files = [{"file_id": 1, "name": NASTY, "version": "", "category": "MAIN", "date": 0,
                              "primary": True, "size": 0}, {"file_id": 2, "name": "", "version": None,
                              "category": "OLD_VERSION", "date": 0, "primary": False, "size": 0}]
                scr._pick_default()
                for focus in ("gal", "dl", "sel", "page", "desc", "sections"):
                    scr.focus = focus
                    scr.render(surf, 0.0)
    finally:
        gfx.set_scale(old)


def _settings_screen(monkeypatch):
    from unittest.mock import MagicMock
    import pygame
    from decknxmods import config
    from decknxmods.ui import screens
    pygame.font.init()
    monkeypatch.setattr(screens, "run_async", lambda *a, **k: None)
    app = MagicMock()
    app.settings = config.Settings()
    app.status_line.return_value = ""
    app.update_info, app.update_available, app.update_state = {}, False, ""
    app.inputs.text_mode = False
    return screens, screens.SettingsScreen(app), app


def test_settings_has_no_github_token_ui_but_still_honours_a_saved_token(monkeypatch):
    from decknxmods import config
    screens, scr, app = _settings_screen(monkeypatch)
    labels = [o["label"] for _, opts in scr.categories() for o in opts]
    assert not any("token" in lb.lower() for lb in labels)
    assert "Where do I find my key?" in labels and "Update & Restart" in labels
    assert not any(hasattr(scr, n) for n in ("edit_token", "paste_token", "clear_token"))
    assert config.Settings().github_token == ""                           # the field still exists for dev use
    import pathlib
    readme = (pathlib.Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    assert "GitHub Token" not in readme and "private** repository" not in readme


def test_api_key_help_says_the_key_is_at_the_bottom_of_the_page(monkeypatch):
    import pathlib
    screens, scr, app = _settings_screen(monkeypatch)
    opt = next(o for _, opts in scr.categories() for o in opts if o["label"] == "Where do I find my key?")
    assert "very bottom" in opt["desc"] and "scroll" in opt["desc"]
    root = pathlib.Path(__file__).resolve().parent.parent
    assert "very\nbottom of that page" in (root / "README.md").read_text(encoding="utf-8").replace("\r", "") or \
        "very bottom of that page" in (root / "README.md").read_text(encoding="utf-8")
    sh = (root / "packaging" / "install.sh").read_text(encoding="utf-8")
    assert "VERY BOTTOM" in sh and "scroll all the way down" in sh
    assert 'xdg-open "$KEY_URL"' in sh and "https://next.nexusmods.com/settings/api-keys" in sh
    assert 'DISPLAY:-}${WAYLAND_DISPLAY:-}' in sh                         # only with a graphical session
    assert sh.index('xdg-open "$KEY_URL"') < sh.index('read -r -p "API key: "')   # opened before the prompt, interactive branch only


def test_settings_list_is_clipped_exactly_to_its_area(monkeypatch):
    import pygame
    from decknxmods.ui import gfx
    screens, scr, app = _settings_screen(monkeypatch)
    clips = []
    real = gfx.set_clip
    monkeypatch.setattr(gfx, "set_clip", lambda surf, rect: (clips.append(pygame.Rect(rect) if rect is not None else None),
                                                             real(surf, rect))[1])
    surf = pygame.Surface((1280, 800))
    for cat in range(len(scr.categories())):
        scr.cat, scr.col, scr.scroll = cat, 1, 40.0
        scr.render(surf, 0.0)
    panel = scr.panel
    list_clips = [c for c in clips if c is not None and c.x >= panel.x and c.w < panel.w]
    assert list_clips
    for c in list_clips:
        assert c.top == panel.y + 66 and c.left == panel.x + 14       # no inflate: nothing climbs over the title


# ------------------------------------------------------------------ v0.5.13.8
def _free_detail(monkeypatch, premium):
    from unittest.mock import MagicMock
    import pygame
    from decknxmods.ui import screens
    pygame.font.init()
    monkeypatch.setattr(screens, "run_async", lambda *a, **k: None)
    app = MagicMock()
    app.client = None
    app.status_line.return_value = ""
    app.images.get.return_value = None
    app.mods.find.return_value = None
    app.update_available = False
    app.inputs.text_mode = False
    app.settings.nexus_premium = premium
    g = screens.GameProfile.from_dict({"id": "w3", "name": "W3", "nexus_domain": "witcher3"})
    scr = screens.ModDetailScreen(app, g, {"mod_id": 77, "name": "Cool Mod"})
    scr.loading = scr.files_loading = False
    scr.files = [{"file_id": 5, "name": "Main", "version": "1.0", "category": "MAIN", "date": 0, "primary": True,
                  "size": 10}]
    scr._pick_default()
    return screens, scr, app, g


def _drawn_texts(monkeypatch, scr):
    import pygame
    from decknxmods.ui import gfx
    seen = []
    real = gfx.text
    monkeypatch.setattr(gfx, "text", lambda surf, s, *a, **k: (seen.append(str(s)), real(surf, s, *a, **k))[1])
    scr.render(pygame.Surface((1280, 800)), 0.0)
    return seen


def test_free_account_gets_download_from_mod_page_button_and_it_opens_the_files_tab(monkeypatch):
    screens, scr, app, g = _free_detail(monkeypatch, premium=False)
    texts = _drawn_texts(monkeypatch, scr)
    assert "Download from Mod Page" in texts and "Download & Install" not in texts
    scr.download_chosen()
    app.open_mod_files_page.assert_called_once_with(g, scr.mod)
    app.downloads.submit.assert_not_called()                              # no direct download, no "free account" error
    screens2, scr2, app2, _ = _free_detail(monkeypatch, premium=True)
    texts2 = _drawn_texts(monkeypatch, scr2)
    assert "Download & Install" in texts2 and "Download from Mod Page" not in texts2


def test_app_opens_files_tab_url_in_external_browser_and_starts_watching(monkeypatch):
    from types import SimpleNamespace
    from decknxmods import app as appmod
    opened, watched, pushed = [], [], []
    fake = SimpleNamespace(open_external=lambda u: opened.append(u) or True, wait_screen=None, stack=[],
                           watch_manual_downloads=lambda g, m: watched.append((g, m)), push=pushed.append)
    g = SimpleNamespace(nexus_domain="witcher3", id="witcher3")
    appmod.App.open_mod_files_page(fake, g, {"mod_id": 77, "name": "M"})
    assert opened == ["https://www.nexusmods.com/witcher3/mods/77?tab=files"] and watched
    assert len(pushed) == 1 and type(pushed[0]).__name__ == "BrowserWaitScreen" and fake.wait_screen is pushed[0]
    opened.clear(); watched.clear(); pushed.clear()
    fake.open_external = lambda u: False                                  # browser failed: do not watch / wait
    fake.wait_screen = None
    appmod.App.open_mod_files_page(fake, g, {"mod_id": 1})
    assert not watched and not pushed


def test_start_download_for_free_account_opens_mod_page(monkeypatch):
    from types import SimpleNamespace
    from decknxmods.ui import screens
    calls = []
    s = SimpleNamespace(api_key="k", nexus_premium=False, extra_library_paths=[])
    app = SimpleNamespace(settings=s, open_mod_files_page=lambda g, m: calls.append((g, m)),
                          downloads=SimpleNamespace(submit=lambda t: calls.append("SUBMIT")),
                          toast=lambda *a, **k: None)
    game = SimpleNamespace(game_dir=lambda extra: "/games/x", name="X")
    task = SimpleNamespace(mod_id=9, name="N", thumbnail="", file_name="f")
    screens.start_download(app, game, task)
    assert calls == [(game, {"mod_id": 9, "name": "N", "thumbnail": ""})]
    s.nexus_premium = True
    screens.start_download(app, game, task)
    assert calls[-1] == "SUBMIT"


def _fake_which(available):
    return lambda name: ("/usr/bin/" + name) if name in available else None


def test_browser_choice_order_and_clean_launch(monkeypatch):
    from decknxmods import browser
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"flatpak", "firefox", "brave", "xdg-open"}))
    inst = {"com.google.Chrome", "org.mozilla.firefox"}
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: a in inst)
    assert browser.browser_command("https://x")[0] == ["flatpak", "run", "--env=MOZ_USE_XINPUT2=1",
                                                       "org.mozilla.firefox", "https://x"]
    inst.discard("org.mozilla.firefox")
    assert browser.browser_command("https://x")[0] == ["flatpak", "run", "com.google.Chrome",
                                                       "--touch-events=enabled", "https://x"]
    inst.clear()
    inst.add("com.microsoft.Edge")
    inst.add("com.brave.Browser")
    assert browser.browser_command("https://x")[0][2] == "com.brave.Browser"
    inst.clear()
    assert browser.browser_command("https://x")[0] == ["firefox", "https://x"]          # system binary before xdg-open
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"xdg-open"}))
    assert browser.browser_command("https://x")[0] == ["xdg-open", "https://x"]
    # launched detached and without Steam's overlay variables
    monkeypatch.setenv("LD_PRELOAD", "gameoverlayrenderer.so")
    monkeypatch.setenv("SteamAppId", "123")
    got = {}
    monkeypatch.setattr(browser.subprocess, "Popen", lambda argv, **kw: got.update(argv=argv, **kw))
    monkeypatch.setattr(browser, "_activate_async", lambda name: got.update(activated=name))
    assert browser.open_external("https://www.nexusmods.com/x/mods/1?tab=files") == "xdg-open"
    assert got["activated"] == "xdg-open"
    assert got["start_new_session"] is True and "LD_PRELOAD" not in got["env"] and "SteamAppId" not in got["env"]
    with pytest.raises(ValueError):
        browser.open_external("file:///etc/passwd")
    with pytest.raises(ValueError):
        browser.open_external("steam://openurl/https://x")


def test_open_external_falls_back_to_xdg_open_when_the_browser_cannot_start(monkeypatch):
    from decknxmods import browser
    monkeypatch.setattr(browser, "browser_command", lambda url: (["nonexistent-browser", url], "nb"))
    monkeypatch.setattr(browser, "_activate_async", lambda name: None)
    runs = []

    def popen(argv, **kw):
        runs.append(argv[0])
        if argv[0] == "nonexistent-browser":
            raise FileNotFoundError(argv[0])
    monkeypatch.setattr(browser.subprocess, "Popen", popen)
    assert browser.open_external("https://x") == "xdg-open" and runs == ["nonexistent-browser", "xdg-open"]


def _nxm_dirs(monkeypatch, tmp_path):
    from decknxmods import config, nxm
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(config, "NXM_QUEUE_DIR", str(tmp_path / "data" / "q"))
    return nxm


LINK = "nxm://witcher3/mods/5/files/9?key=abcDEF&expires=1700000000&user_id=1"


def test_nxm_link_is_handed_to_the_running_instance_before_anything_heavy_starts(monkeypatch, tmp_path):
    nxm = _nxm_dirs(monkeypatch, tmp_path)
    assert nxm.link_from_argv(["--nxm", LINK]) == LINK and nxm.link_from_argv([LINK.upper()]) == LINK.upper()
    assert nxm.link_from_argv(["--windowed"]) is None
    monkeypatch.setattr(nxm, "instance_running", lambda: True)
    assert nxm.handoff_if_running(["--nxm", LINK]) is True
    assert nxm.drain() == [LINK]                                         # the running instance picks it up
    monkeypatch.setattr(nxm, "instance_running", lambda: False)
    assert nxm.handoff_if_running(["--nxm", LINK]) is False and nxm.drain() == []   # no instance: start normally
    monkeypatch.setattr(nxm, "instance_running", lambda: True)
    assert nxm.handoff_if_running(["--windowed"]) is False               # no link, nothing to hand over


def test_instance_probe_with_a_busy_and_a_free_lock(monkeypatch, tmp_path):
    import sys, types
    nxm = _nxm_dirs(monkeypatch, tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "instance.lock").write_text("1")
    state = {"busy": True, "unlocked": 0}
    fake = types.ModuleType("fcntl")
    fake.LOCK_EX, fake.LOCK_NB, fake.LOCK_UN = 2, 4, 8

    def flock(fd, op):
        if op & fake.LOCK_UN:
            state["unlocked"] += 1
        elif state["busy"]:
            raise BlockingIOError()
    fake.flock = flock
    monkeypatch.setitem(sys.modules, "fcntl", fake)
    assert nxm.instance_running() is True
    state["busy"] = False
    assert nxm.instance_running() is False and state["unlocked"] == 1     # probing never keeps the lock


def test_real_instance_lock_is_seen_by_the_probe(monkeypatch, tmp_path):
    pytest.importorskip("fcntl")                                         # POSIX only (the Deck / CI)
    nxm = _nxm_dirs(monkeypatch, tmp_path)
    assert nxm.instance_running() is False                               # nothing running yet
    assert nxm.acquire_instance_lock() is True
    try:
        assert nxm.instance_running() is True
        assert nxm.handoff_if_running(["--nxm", LINK]) is True and nxm.drain() == [LINK]
    finally:
        nxm._lock_handle.close()
        nxm._lock_handle = None
    assert nxm.instance_running() is False


def test_second_process_with_a_link_queues_it_and_exits_when_the_app_is_running(monkeypatch, tmp_path):
    from decknxmods import app as appmod
    nxm = _nxm_dirs(monkeypatch, tmp_path)
    monkeypatch.setattr(nxm, "acquire_instance_lock", lambda: False)
    assert appmod.main(["--nxm", LINK]) == 0
    assert nxm.drain() == [LINK]


def test_running_instance_turns_a_queued_link_into_a_download_with_the_link_key(monkeypatch):
    from types import SimpleNamespace
    from decknxmods import app as appmod
    from decknxmods.ui import screens
    submitted, toasts = [], []
    g = SimpleNamespace(id="w3", nexus_domain="witcher3")
    client = SimpleNamespace(mod=lambda d, i, quiet=False: {"name": "Mod", "thumbnail": "t"},
                             files=lambda d, i: [{"file_id": 9, "name": "f.zip", "version": "1"}])
    captured = []
    fake = SimpleNamespace(games=[g], settings=SimpleNamespace(api_key="K" * 30), client=client,
                           wait_captured=lambda g, m=None: captured.append(g),
                           toast=lambda t, *a, **k: toasts.append(t), pending_collection={},
                           downloads=SimpleNamespace(submit=lambda t: submitted.append(t)))
    monkeypatch.setattr(screens, "run_async", lambda app, fn, ok, err=None: ok(fn()))
    appmod.App.handle_nxm(fake, LINK)
    t = submitted[0]
    assert (t.mod_id, t.file_id, t.nxm_key, t.nxm_expires) == (5, 9, "abcDEF", "1700000000")
    assert t.game is g and not t.local_path
    assert captured == [g]                                                # the waiting screen is told to close


def test_nxm_registration_is_checked_at_startup_and_repaired(monkeypatch, tmp_path):
    import inspect
    from decknxmods import app as appmod, nxm_register as nr
    monkeypatch.setattr(nr, "apps_dir", lambda: str(tmp_path))
    exe = "/home/deck/.local/share/DeckNxMods/app/DeckNxMods"
    assert not nr.desktop_matches(exe)
    calls = []
    monkeypatch.setattr(nr, "register", lambda e=None: calls.append(e) or "p")
    monkeypatch.setattr(nr, "is_registered", lambda: True)
    assert nr.ensure_registered(exe) is True and calls == [exe]          # no .desktop yet -> registered
    (tmp_path / nr.DESKTOP_NAME).write_text(nr.desktop_entry(exe))
    assert nr.ensure_registered(exe) is False                            # correct and mapped -> left alone
    assert nr.ensure_registered("/other/DeckNxMods") is True             # points at another build -> repaired
    monkeypatch.setattr(nr, "is_registered", lambda: False)
    assert nr.ensure_registered(exe) is True                             # xdg-mime lost the mapping -> repaired
    src = inspect.getsource(appmod.App)
    assert "_startup_nxm" in src and "ensure_registered" in src
    import pathlib
    entry = (pathlib.Path(__file__).resolve().parent.parent / "packaging" / "entry.py").read_text(encoding="utf-8")
    assert "handoff_if_running" in entry and entry.index("handoff_if_running") < entry.index("decknxmods.app")


def test_watcher_picks_up_a_manual_download_and_ignores_the_rest(tmp_path):
    import os
    from decknxmods import dlwatch
    dl, dest = tmp_path / "Downloads", tmp_path / "mods" / "w3"
    dl.mkdir()
    (dl / "old.zip").write_bytes(b"x" * 10)                              # was there before: never touched
    clock = [os.stat(dl / "old.zip").st_mtime + 100.0]
    w = dlwatch.DownloadWatcher(str(dl), str(dest), "G", {"mod_id": 1}, 600, now=lambda: clock[0])
    (dl / "notes.txt").write_text("no")
    (dl / "mod.zip.part").write_bytes(b"x")
    (dl / "other.crdownload").write_bytes(b"x")
    (dl / ".hidden.zip").write_bytes(b"x")
    assert w.poll() == []
    new = dl / "Cool Mod-123-1-0.7z"
    new.write_bytes(b"A" * 100)
    clock[0] = os.stat(new).st_mtime + 5
    assert w.poll() == []                                                # first sighting: wait until it stops growing
    new.write_bytes(b"A" * 200)                                          # still growing
    clock[0] += 5
    assert w.poll() == []
    clock[0] += 5
    moved = w.poll()                                                     # size unchanged between polls -> complete
    assert moved == [str(dest / "Cool Mod-123-1-0.7z")] and (dest / "Cool Mod-123-1-0.7z").read_bytes() == b"A" * 200
    assert not new.exists() and (dl / "old.zip").exists() and (dl / "notes.txt").exists()
    assert w.poll() == []
    assert not w.expired
    clock[0] += 700
    assert w.expired
    assert dlwatch.is_archive("a.RAR") and not dlwatch.is_archive("a.rar.part") and not dlwatch.is_archive("a.exe")


def test_manual_download_is_offered_for_one_click_install_when_back_in_the_app(monkeypatch, tmp_path):
    import os
    from types import SimpleNamespace
    from decknxmods import app as appmod, dlwatch
    from decknxmods.ui import base
    dl = tmp_path / "Downloads"
    dl.mkdir()
    g = SimpleNamespace(id="w3", name="W3")
    clock = [1000.0]
    w = dlwatch.DownloadWatcher(str(dl), str(tmp_path / "dest"), g, {"mod_id": 7, "name": "Cool"}, 600, now=lambda: clock[0])
    (dl / "cool.zip").write_bytes(b"z" * 50)
    os.utime(dl / "cool.zip", (900, 900))
    toasts, offered, submitted, dialogs = [], [], [], []
    focused = [False]
    caught = []
    fake = SimpleNamespace(dl_watch=w, _watch_poll=0.0, pending_manual=[], toast=lambda t, *a, **k: toasts.append(t),
                           wait_captured=lambda g, m=None: caught.append(g),
                           stack=[SimpleNamespace(overlay=False)],
                           pg=SimpleNamespace(key=SimpleNamespace(get_focused=lambda: focused[0])),
                           downloads=SimpleNamespace(submit=lambda t: submitted.append(t)),
                           offer_install=lambda *a: offered.append(a))
    appmod.App._poll_manual_downloads(fake, 3.0)                         # first sighting
    clock[0] += 5
    appmod.App._poll_manual_downloads(fake, 3.0)                         # complete: moved, but the user is in the browser
    assert fake.pending_manual and not offered and any("cool.zip" in t for t in toasts)
    assert caught == [g]                                                 # waiting screen closes on the detected file
    focused[0] = True                                                    # back in DeckNxMods
    appmod.App._poll_manual_downloads(fake, 3.0)
    assert len(offered) == 1 and offered[0][2].endswith("cool.zip") and not fake.pending_manual
    monkeypatch.setattr(base, "confirm", lambda app, title, text, on_yes, yes="Yes", no="No": dialogs.append((title, yes, on_yes)))
    appmod.App.offer_install(fake, g, {"mod_id": 7, "name": "Cool"}, offered[0][2])
    assert dialogs[0][1] == "Install"
    dialogs[0][2]()                                                      # one click
    t = submitted[0]
    assert t.local_path.endswith("cool.zip") and t.mod_id == 7 and t.game is g and t.name == "Cool"


# ------------------------------------------------------------------ error reports
def test_sanitize_log_for_report_removes_every_private_value(monkeypatch):
    from decknxmods import log, report
    key = "Zk9xQ2xhbWVLZXlGb3JUZXN0aW5nT25seTEyMzQ1Njc4OTA=="
    monkeypatch.setattr(log, "_secrets", {key, "ghp_" + "a1B2" * 9})
    monkeypatch.setattr(log, "_identities", {"NaxsiuTv"})
    monkeypatch.setattr(report.os.path, "expanduser", lambda p: "/home/deck" if p == "~" else p)
    raw = "\n".join([
        f"GET /v1/users/validate.json apikey: {key}",
        f"Authorization: Bearer abcdef.ghijkl-mnop_qrst",
        "headers={'apikey': 'SomeOtherKeyValue123', 'Authorization': 'Basic dXNlcjpwYXNz'}",
        "token=shortTok123 password: hunter2 secret = s3cr3t",
        "unregistered long: A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0",
        "github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz and ghp_abcdefghijklmnopqrstuvwxyz012345",
        "nxm://skyrimspecialedition/mods/12/files/34?key=XyZ_-9aB&expires=1699999999&user_id=4242",
        "GET https://api.nexusmods.com/v1/games/x/mods/1/files/2/download_link.json?key=QQQ111&expires=1700000000",
        "/home/deck/.local/share/DeckNxMods/logs/decknxmods.log and /home/bob/Documents/x /var/home/amy/y",
        r"C:\Users\Naxsiu\AppData\Local\Temp\x and C:/Users/Jane Doe/Desktop",
        "/home/deck/.local/share/Steam/userdata/12345678/config/grid/1p.png",
        r"C:\Program Files (x86)\Steam\userdata\87654321\config\shortcuts.vdf",
        "steam id 76561198012345678 account NaxsiuTv logged in",
        "Updated /home/deck/Games/mods/some-fairly-long-mod-folder-name-here/file.dll (kept)",
    ])
    out = report.sanitize_log_for_report(raw)
    for leak in (key, "SomeOtherKeyValue123", "dXNlcjpwYXNz", "shortTok123", "hunter2", "s3cr3t",
                 "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0", "github_pat_11ABCDEFG", "ghp_abcdefgh",
                 "XyZ_-9aB", "1699999999", "4242", "QQQ111", "1700000000", "bob", "amy", "Naxsiu", "Jane Doe",
                 "12345678", "87654321", "76561198012345678", "NaxsiuTv", "/home/deck", "abcdef.ghijkl"):
        assert leak not in out, leak
    assert out.count("[REDACTED_KEY]") >= 8
    assert "key=[REDACTED]&expires=[REDACTED]&user_id=[REDACTED]" in out
    assert "?key=[REDACTED]&expires=[REDACTED]" in out
    assert "~/.local/share/DeckNxMods/logs/decknxmods.log" in out and "~/Documents/x" in out and "~/y" in out
    assert "~/AppData" in out and "~/Desktop" in out
    assert "userdata/[REDACTED_ID]/config/grid/1p.png" in out and "userdata/[REDACTED_ID]" in out
    assert "<account> logged in" in out
    assert "some-fairly-long-mod-folder-name-here/file.dll" in out         # ordinary paths are not mistaken for keys
    assert report.sanitize_log_for_report(out) == out                      # idempotent
    assert report.sanitize_log_for_report(None) == "" and report.sanitize_log_for_report("") == ""


def test_report_goes_to_clipboard_file_and_a_short_github_url(monkeypatch, tmp_path):
    from urllib.parse import urlparse, parse_qs
    from decknxmods import log, report
    key = "TopSecretKeyValueForTests1234567890AbCdEf=="
    monkeypatch.setattr(log, "_secrets", {key})
    lines = [f"2026-01-01 10:00:{i % 60:02d} INFO line {i} apikey: {key} /home/deck/x userdata/555/config" for i in range(300)]
    monkeypatch.setattr(log, "tail", lambda n=60: lines[-n:])
    clip = []
    info = report.prepare(f"Boom {key} in /home/deck/app", lambda t: clip.append(t) or True, str(tmp_path))
    assert clip == [info["text"]] and info["copied"] is True
    assert (tmp_path / "DeckNxMods-error-report.txt").read_text(encoding="utf-8") == info["text"]
    assert info["text"].count("INFO line") == report.LOG_LINES == 100
    assert key not in info["text"] and "555" not in info["text"] and "/home/deck" not in info["text"]
    assert "DeckNxMods 0.5." in info["text"] and "Python" in info["text"] and "Boom" in info["text"]
    url = info["url"]
    assert url.startswith("https://github.com/NaxsiuTv/deck-nx-mods/issues/new?title=") and len(url) <= 3800
    q = parse_qs(urlparse(url).query)
    body = q["body"][0]
    assert "clipboard" in body and "Ctrl+V" in body and "DeckNxMods-error-report.txt" in body
    assert "older lines cut" in body and "line 299" in body and "line 0 " not in body    # newest lines survive the cut
    assert key not in url and "TopSecret" not in url
    assert q["title"][0].startswith("Error report: Boom")
    # no clipboard available: the note says so instead of promising Ctrl+V
    info2 = report.prepare("x", lambda t: False, str(tmp_path))
    assert info2["copied"] is False and "Ctrl%2BV" not in info2["url"]


def test_app_report_error_flow_and_entry_points(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from decknxmods import app as appmod, log, report
    from decknxmods.ui import base
    monkeypatch.setattr(log, "_secrets", {"ReallySecretApiKeyValue1234567890"})
    monkeypatch.setattr(log, "tail", lambda n=60: ["ok line apikey: ReallySecretApiKeyValue1234567890"])
    monkeypatch.setattr(report, "save_report", lambda text, directory=None: str(tmp_path / "r.txt"))
    clip, opened, dialogs = [], [], []
    monkeypatch.setattr(base, "write_clipboard", lambda t: clip.append(t) or True)
    monkeypatch.setattr(base, "message", lambda app, title, text, then=None: dialogs.append((title, text)))
    fake = SimpleNamespace(last_error="Something went wrong (KeyError: 'x')", toast=lambda *a, **k: None,
                           open_external=lambda u: opened.append(u) or True)
    appmod.App.report_error(fake)
    assert clip and "ReallySecret" not in clip[0] and "KeyError" in clip[0]
    assert opened and opened[0].startswith("https://github.com/NaxsiuTv/deck-nx-mods/issues/new")
    assert dialogs[0][0] == "Report Error (Save Log & GitHub)" and "clipboard" in dialogs[0][1]
    assert "Already saved to" in dialogs[0][1] and "r.txt" in dialogs[0][1] and "do not need a GitHub account" in dialogs[0][1]
    # crash-type errors offer it (throttled), controller friendly
    shown = []
    monkeypatch.setattr(base, "confirm", lambda app, title, text, on_yes, yes="Yes", no="No": shown.append((yes, no)))
    fake2 = SimpleNamespace(_report_offered=0.0, report_error=lambda e: None)
    appmod.App.offer_report(fake2, "Closed a screen that failed to draw (X)")
    appmod.App.offer_report(fake2, "again")
    assert shown == [("Report Error to GitHub", "Dismiss")]
    # tapping an error toast reports it
    import pygame
    reported = []
    fake3 = SimpleNamespace(_toast_hits=[(pygame.Rect(10, 10, 100, 40), "boom")], toasts=[("boom", "error", 9e9)],
                            report_error=lambda t: reported.append(t))
    assert appmod.App._tap_error_toast(fake3, (20, 20)) is True and reported == ["boom"] and not fake3.toasts
    assert appmod.App._tap_error_toast(fake3, (500, 500)) is False
    fake4 = SimpleNamespace(toasts=[], last_error="")
    appmod.App.toast(fake4, "bad thing", "error")
    appmod.App.toast(fake4, "fine", "info")
    assert fake4.last_error == "bad thing"


def test_settings_diagnostics_has_report_error_to_github(monkeypatch):
    screens, scr, app = _settings_screen(monkeypatch)
    diag = dict(scr.categories())["Diagnostics"]
    opt = next(o for o in diag if o["label"] == "Report Error (Save Log & GitHub)")
    assert "DeckNxMods-error-report.txt" in opt["desc"] and "No GitHub account needed" in opt["desc"]
    opt["fn"]()
    app.report_error.assert_called_once_with()


# ------------------------------------------------------------------ v0.5.13.9
def test_touch_scrolling_flags_for_firefox_and_chromium_browsers(monkeypatch):
    from decknxmods import browser
    monkeypatch.setattr(browser, "_activate_async", lambda name: None)
    monkeypatch.setenv("LD_PRELOAD", "x")
    # Firefox as Flatpak: --env=MOZ_USE_XINPUT2=1 BEFORE the app id (flatpak options), plus the process env
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"flatpak", "xdg-open"}))
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: a == "org.mozilla.firefox")
    argv, name = browser.browser_command("https://x")
    assert argv.index("--env=MOZ_USE_XINPUT2=1") < argv.index("org.mozilla.firefox") and name == "org.mozilla.firefox"
    assert "--touch-events=enabled" not in argv
    assert browser._env(name)["MOZ_USE_XINPUT2"] == "1"
    # Firefox system binary: only the environment variable
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: False)
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"firefox"}))
    argv, name = browser.browser_command("https://x")
    assert argv == ["firefox", "https://x"] and browser._env(name)["MOZ_USE_XINPUT2"] == "1"
    got = {}
    monkeypatch.setattr(browser.subprocess, "Popen", lambda a, **kw: got.update(argv=a, **kw))
    browser.open_external("https://x")
    assert got["env"]["MOZ_USE_XINPUT2"] == "1"
    monkeypatch.setattr(browser, "is_wayland", lambda *a, **k: False)
    # every Chromium based browser gets --touch-events=enabled, flatpak (after the app id) and system binary
    for app_id in ("com.google.Chrome", "com.brave.Browser", "com.microsoft.Edge"):
        monkeypatch.setattr(browser, "flatpak_installed", lambda a, want=app_id: a == want)
        monkeypatch.setattr(browser.shutil, "which", _fake_which({"flatpak"}))
        argv, name = browser.browser_command("https://x")
        assert name == app_id and argv.index(app_id) < argv.index("--touch-events=enabled") < argv.index("https://x")
        assert "MOZ_USE_XINPUT2" not in browser._env(name)
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: False)
    for binary in ("google-chrome-stable", "brave-browser", "microsoft-edge-stable", "chromium"):
        monkeypatch.setattr(browser.shutil, "which", _fake_which({binary}))
        argv, name = browser.browser_command("https://x")
        assert argv == [binary, "--touch-events=enabled", "https://x"]


def test_browser_window_is_brought_to_the_front_with_retries(monkeypatch):
    from decknxmods import browser
    cmds, sleeps = [], []

    class R:
        def __init__(self, rc):
            self.returncode = rc
    results = iter([R(1), R(1), R(1), R(1), R(0)])                       # window appears after a few attempts
    run = lambda cmd, **kw: (cmds.append(cmd), next(results))[1]
    ok = browser.activate_window("org.mozilla.firefox", tries=5, delay=0.1, sleep=sleeps.append, run=run,
                                 which=lambda n: "/usr/bin/" + n, x11=lambda classes: False)
    assert ok is True
    assert cmds[0] == ["xdotool", "search", "--onlyvisible", "--class", "firefox", "windowactivate"]
    assert ["wmctrl", "-xa", "firefox"] in cmds and sleeps                # tried wmctrl too, and waited between rounds
    # no X tools at all: the raw X11 _NET_ACTIVE_WINDOW fallback is used
    seen = []
    assert browser.activate_window("com.google.Chrome", tries=3, sleep=lambda s: None, run=run,
                                   which=lambda n: None, x11=lambda classes: seen.append(classes) or True) is True
    assert seen == [("Google-chrome", "google-chrome")]
    # nothing works: gives up after `tries` and reports False instead of raising
    assert browser.activate_window("brave-browser", tries=2, sleep=lambda s: None, run=run, which=lambda n: None,
                                   x11=lambda c: (_ for _ in ()).throw(OSError("no display"))) is False
    assert browser.activate_window("unknown-browser", sleep=lambda s: None) is False
    # opening a URL starts the activation in the background
    started = []
    monkeypatch.setattr(browser.threading, "Thread", lambda target, args, daemon: type(
        "T", (), {"start": lambda self: started.append((target, args))})())
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"firefox"}))
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: False)
    monkeypatch.setattr(browser.subprocess, "Popen", lambda *a, **k: None)
    browser.open_external("https://www.nexusmods.com/x/mods/1?tab=files")
    assert started == [(browser.activate_window, ("firefox",))]


def _wait_screen(monkeypatch):
    from types import SimpleNamespace
    import pygame
    from decknxmods.ui import extra
    pygame.font.init()
    reopened = []
    app = SimpleNamespace(wait_screen=None, open_external=reopened.append, pop=lambda s: None,
                          status_line=lambda: "", inputs=SimpleNamespace(text_mode=False, has_pad=True),
                          settings=SimpleNamespace(show_hints=True), update_available=False)
    g = SimpleNamespace(id="w3", name="W3", nexus_domain="witcher3")
    scr = extra.BrowserWaitScreen(app, g, {"mod_id": 5, "name": "Cool Mod"}, "https://www.nexusmods.com/witcher3/mods/5?tab=files")
    app.wait_screen = scr
    return extra, scr, app, reopened


def test_waiting_screen_shows_the_three_steps_and_both_buttons(monkeypatch):
    import pygame
    from decknxmods.ui import gfx, input as inp
    extra, scr, app, reopened = _wait_screen(monkeypatch)
    seen = []
    real = gfx.text
    monkeypatch.setattr(gfx, "text", lambda surf, s, *a, **k: (seen.append(str(s)), real(surf, s, *a, **k))[1])
    real_button = gfx.button
    labels = []
    monkeypatch.setattr(gfx, "button", lambda surf, rect, label, *a, **k: (labels.append(label), real_button(surf, rect, label, *a, **k))[1])
    for sc in (1.0, 1.5):
        gfx.set_scale(sc)
        scr.render(pygame.Surface((int(1280 * sc), int(800 * sc))), 0.0)
    gfx.set_scale(1.0)
    text = " ".join(seen)
    for must in ("Waiting for Browser Download", "Scroll page", "Use Right Joystick (Up/Down) or Right Trackpad",
                 "Click / Select", "Tap screen with finger or press R2", "Download",
                 "Tap Mod Manager Download (or Manual Download) -> Slow Download - browser will close automatically "
                 "once download starts.", "Cool Mod"):
        assert must in text.replace("  ", " "), must
    assert "swipe" not in text and "Step 1" not in text                    # the old finger-scroll advice is gone
    assert "Bring Browser to Front" in labels and "Cancel / Back" in labels
    # controller: A on the first button reopens / raises the browser, then B or the second button cancels
    scr.handle_action(inp.A)
    assert reopened == [scr.url]
    scr.handle_action(inp.RIGHT)
    assert scr.focus == 1
    closed = []
    scr.close = lambda: closed.append(1)
    scr.handle_action(inp.A)
    assert closed == [1] and app.wait_screen is None
    # touch: the buttons are hit targets
    extra2, scr2, app2, reopened2 = _wait_screen(monkeypatch)
    scr2.render(pygame.Surface((1280, 800)), 0.0)
    (bring, f1), (cancel, f2) = [h for h in scr2.hits if (h[0].w, h[0].h) == (400, 72)]
    f1()
    assert reopened2 == [scr2.url]
    scr2.close = lambda: closed.append(2)
    f2()
    assert closed[-1] == 2


def test_waiting_screen_closes_and_shows_downloads_when_a_download_is_caught(monkeypatch):
    from types import SimpleNamespace
    from decknxmods import app as appmod
    from decknxmods.ui import gamescreen
    extra, scr, app, _ = _wait_screen(monkeypatch)

    class FakeGame:
        def __init__(self, game):
            self.game, self.tab, self.resumed = game, "browse", 0

        def set_tab(self, t):
            self.tab = t

        def on_resume(self):
            self.resumed += 1
    monkeypatch.setattr(gamescreen, "GameScreen", FakeGame)
    g = scr.game
    home, gs, detail = SimpleNamespace(on_resume=lambda: None), FakeGame(g), SimpleNamespace(on_resume=lambda: None)
    fake = SimpleNamespace(wait_screen=scr, wait_source=None, stack=[home, gs, detail, scr],
                           inputs=SimpleNamespace(reset=lambda: None),
                           after_browser_download=lambda name="": None)
    appmod.App.wait_captured(fake, g)
    assert fake.stack == [home, gs] and gs.tab == "local" and gs.resumed == 1 and fake.wait_screen is None
    appmod.App.wait_captured(fake, g)                                     # nothing waiting any more: harmless
    assert fake.stack == [home, gs]
    # wired to both triggers
    import inspect
    src = inspect.getsource(appmod.App)
    assert src.count("self.wait_captured(") == 2 and "BrowserWaitScreen" in src


def test_mod_page_free_flow_no_longer_relies_on_a_toast(monkeypatch):
    screens, scr, app, g = _free_detail(monkeypatch, premium=False)
    scr.download_chosen()
    app.open_mod_files_page.assert_called_once_with(g, scr.mod)
    app.toast.assert_not_called()                                         # the waiting screen replaces the small note


def test_install_script_restarts_steam_without_asking():
    import pathlib, shutil, subprocess
    path = pathlib.Path(__file__).resolve().parent.parent / "packaging" / "install.sh"
    sh = path.read_text(encoding="utf-8")
    block = sh[sh.index("if [[ $ADD_STEAM -eq 1 ]]; then\n  STEAM_WAS_RUNNING=0"):]
    block = block[:block.index("# Always (re)install the library artwork")]
    assert "[y/N]" not in sh and "read -r -p \"Close Steam" not in sh and "read " not in block   # no prompt around Steam
    assert ("Restarting Steam in 5 seconds to apply the DeckNxMods shortcut and artwork "
            "(press Ctrl+C to skip)...") in block
    assert "for n in 5 4 3 2 1" in block and "trap 'SKIP_RESTART=1' INT" in block      # countdown, Ctrl+C skips only the restart
    assert block.index("steam -shutdown") < block.index('"$BIN" --add-to-steam') < block.index("nohup steam")
    assert "seq 1 40" in block                                            # waits (with a timeout) for Steam to exit
    start = block[block.index("nohup steam") - 160:block.index("nohup steam")]
    assert 'DISPLAY:-}${WAYLAND_DISPLAY:-}' in start                      # only restarted with a graphical session
    assert "ASSUME_YES" not in block                                      # --yes and interactive runs behave the same
    if shutil.which("bash"):
        assert subprocess.run(["bash", "-n", str(path)], capture_output=True).returncode == 0


# ------------------------------------------------------------------ v0.5.13.10: After browser download
def _launch(browser, name="org.mozilla.firefox", ours=True, proc=None):
    browser._last = browser.Launch(name, ours, proc)
    return browser._last


def test_after_browser_setting_default_validation_and_tile(monkeypatch, tmp_path):
    import json
    from decknxmods import config
    assert config.Settings().after_browser == "close" and config.AFTER_BROWSER_MODES == ["close", "focus", "stay"]
    monkeypatch.setattr(config, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    (tmp_path / "settings.json").write_text(json.dumps({"after_browser": "focus"}))
    assert config.Settings.load().after_browser == "focus"                 # persisted in settings.json
    (tmp_path / "settings.json").write_text(json.dumps({"after_browser": "explode"}))
    assert config.Settings.load().after_browser == "close"                 # junk falls back to the default
    s = config.Settings()
    s.after_browser = "stay"
    s.save()
    assert json.loads((tmp_path / "settings.json").read_text())["after_browser"] == "stay"
    screens, scr, app = _settings_screen(monkeypatch)
    opt = next(o for o in dict(scr.categories())["Downloads & Storage"] if o["label"] == "After browser download")
    assert opt["values"] == ["close", "focus", "stay"] and opt["get"]() == "close"
    assert [opt["fmt"](v) for v in opt["values"]] == ["Close browser", "Switch to app", "Stay in browser"]
    opt["set"]("focus")
    assert app.settings.after_browser == "focus"


def test_after_download_modes_close_focus_and_stay(monkeypatch):
    from decknxmods import browser
    calls = []
    monkeypatch.setattr(browser, "close_launched", lambda *a, **k: calls.append("close") or True)
    monkeypatch.setattr(browser, "raise_window", lambda win, *a, **k: calls.append(("focus", win)) or True)
    monkeypatch.setattr(browser.time, "sleep", lambda s: None)
    _launch(browser)
    assert browser.after_download("close", 4242) == ["close", "focus"] and calls == ["close", ("focus", 4242)]
    calls.clear()
    assert browser.after_download("focus", 4242) == ["focus"] and calls == [("focus", 4242)]   # browser left running
    calls.clear()
    assert browser.after_download("stay", 4242) == [] and calls == []                        # nothing switched or closed
    assert browser.after_download("bogus", 4242) == ["close", "focus"]                       # unknown value = default
    browser._last = None                                                                      # no browser opened by the app
    calls.clear()
    assert browser.after_download("close", 4242) == [] and browser.after_download("focus", 4242) == [] and calls == []
    _launch(browser).at -= browser.LAUNCH_VALID_SECONDS + 5                                  # a stale launch is ignored
    assert browser.after_download("close", 4242) == [] and calls == []
    browser._last = None


def test_app_applies_the_setting_in_the_background_only_for_a_browser_it_opened(monkeypatch):
    from types import SimpleNamespace
    from decknxmods import app as appmod, browser
    seen = []
    monkeypatch.setattr(browser, "after_download", lambda mode, win, notice="": seen.append((mode, win, notice)) or ["x"])

    class Inline:
        def __init__(self, target, args=(), daemon=None):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)
    monkeypatch.setattr(appmod.threading, "Thread", Inline)
    pg = SimpleNamespace(display=SimpleNamespace(get_wm_info=lambda: {"window": 777}))

    def fake(mode):
        return SimpleNamespace(settings=SimpleNamespace(after_browser=mode), pg=pg,
                               _after_browser_work=appmod.App._after_browser_work)
    for mode in ("close", "focus"):
        _launch(browser)
        seen.clear()
        appmod.App.after_browser_download(fake(mode))
        assert seen == [(mode, 777, "Download started")], mode
    seen.clear()
    _launch(browser)
    appmod.App.after_browser_download(fake("stay"), "Cool Mod")
    assert seen == [("stay", 777, "Download started: Cool Mod")]            # stay: only the notification, no window moves
    browser._last = None
    seen.clear()
    appmod.App.after_browser_download(fake("close"))
    assert seen == []                                                       # no browser of ours: nothing to do


def test_all_three_modes_fire_when_a_download_is_caught(monkeypatch):
    """The capture paths (nxm link, file in ~/Downloads) call wait_captured, which applies the setting."""
    import inspect
    from types import SimpleNamespace
    from decknxmods import app as appmod
    src = inspect.getsource(appmod.App.wait_captured)
    assert src.index("self.after_browser_download(") < src.index("ws, self.wait_screen")
    assert inspect.getsource(appmod.App).count("self.wait_captured(") == 2     # nxm:// and ~/Downloads
    for mode in ("close", "focus", "stay"):
        fake = SimpleNamespace(wait_screen=None, wait_source=None, stack=[],
                               after_browser_download=lambda name="", m=mode: hits.append(m))
        hits = []
        appmod.App.wait_captured(fake, object())
        assert hits == [mode]


def test_close_launched_only_closes_a_browser_we_started(monkeypatch):
    from decknxmods import browser

    class R:
        def __init__(self, rc):
            self.returncode = rc

    def tools(rc):
        cmds = []

        def run(cmd, **kw):
            cmds.append(cmd)
            return R(rc)
        return cmds, run
    which_all = lambda n: "/usr/bin/" + n
    # a browser that was already running before DeckNxMods opened a page is never touched
    _launch(browser, ours=False)
    cmds, run = tools(0)
    assert browser.close_launched(run=run, which=which_all, x11=lambda *a: True) is False and cmds == []
    # polite close through xdotool first
    _launch(browser)
    cmds, run = tools(0)
    assert browser.close_launched(run=run, which=which_all, x11=lambda *a: False) is True
    assert cmds == [["xdotool", "search", "--onlyvisible", "--class", "firefox", "windowquit"]]
    assert browser.last_launch() is None                                    # ownership is consumed
    # xdotool fails -> wmctrl; both fail -> X11 message; all fail -> flatpak kill
    _launch(browser, name="com.google.Chrome")
    seq = iter([R(1), R(1), R(1), R(1), R(0)])
    cmds = []
    run2 = lambda cmd, **kw: (cmds.append(cmd), next(seq))[1]
    x11_calls = []
    assert browser.close_launched(run=run2, which=which_all, x11=lambda *a: x11_calls.append(a) or False) is True
    assert ["wmctrl", "-x", "-c", "Google-chrome"] in cmds and x11_calls == [("close", ("Google-chrome", "google-chrome"))]
    assert cmds[-1] == ["flatpak", "kill", "com.google.Chrome"]
    # system browser without any helper tool: the process we started is ended
    ended = []
    proc = type("P", (), {"poll": lambda self: None, "terminate": lambda self: ended.append("term"),
                          "kill": lambda self: ended.append("kill")})()
    _launch(browser, name="firefox", proc=proc)
    assert browser.close_launched(run=run, which=lambda n: None, x11=lambda *a: False,
                                  sleep=lambda s: None) is True and ended == ["term", "kill"]


def test_opening_a_page_remembers_whether_the_browser_was_ours(monkeypatch):
    from decknxmods import browser
    monkeypatch.setattr(browser, "_activate_async", lambda n: None)
    monkeypatch.setattr(browser.subprocess, "Popen", lambda *a, **k: "PROC")
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"firefox"}))
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: False)
    state = {"running": False}
    monkeypatch.setattr(browser, "window_exists", lambda name: state["running"])
    monkeypatch.setattr(browser, "process_running", lambda name, *a: None)        # never the real /proc of the machine
    browser._last = None
    browser._last_open = None
    browser.open_external("https://x")                                       # nothing was running: ours
    assert browser.last_launch().we_started is True and browser.last_launch().proc == "PROC"
    state["running"] = True
    browser._last_open = None
    browser.open_external("https://x")                                       # still the browser WE started: stays ours
    assert browser.last_launch().we_started is True
    browser._last = None
    browser._last_open = None
    browser.open_external("https://x")                                       # the user's own, already open browser
    assert browser.last_launch().we_started is False
    state["running"] = None                                                  # cannot tell: be careful, never close
    browser._last = None
    browser._last_open = None
    browser.open_external("https://x")
    assert browser.last_launch().we_started is False
    browser._last = None


def test_raise_window_tries_xdotool_wmctrl_then_x11(monkeypatch):
    from decknxmods import browser

    class R:
        def __init__(self, rc):
            self.returncode = rc
    cmds = []
    seq = iter([R(1), R(0)])
    run = lambda cmd, **kw: (cmds.append(cmd), next(seq))[1]
    assert browser.raise_window(31457280, run=run, which=lambda n: "/x/" + n, x11=lambda *a: False,
                                sleep=lambda s: None) is True
    assert cmds == [["xdotool", "windowactivate", "31457280"], ["wmctrl", "-i", "-a", hex(31457280)]]
    got = []
    assert browser.raise_window(99, run=run, which=lambda n: None, x11=lambda *a: got.append(a) or True) is True
    assert got == [("activate", (), 99)]
    assert browser.raise_window(None) is False and browser.raise_window(0) is False
    assert browser.raise_window(5, tries=2, run=run, which=lambda n: None, x11=lambda *a: False,
                                sleep=lambda s: None) is False


# ------------------------------------------------------------------ v0.5.13.11
def _which_only(*names):
    return lambda n: "/usr/bin/" + n if n in names else None


def test_wayland_detection_and_touch_flags_for_firefox(monkeypatch):
    from decknxmods import browser
    assert browser.is_wayland({"WAYLAND_DISPLAY": "wayland-0"}, gamescope=lambda: False)
    assert browser.is_wayland({"XDG_SESSION_TYPE": "wayland"}, gamescope=lambda: False)
    assert browser.is_wayland({}, gamescope=lambda: True)                                  # gamescope is running
    assert not browser.is_wayland({}, gamescope=lambda: False)
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: a == "org.mozilla.firefox")
    monkeypatch.setattr(browser.shutil, "which", _which_only("flatpak"))
    argv, name = browser.browser_command("https://x", wayland=True)
    assert name == "org.mozilla.firefox"
    assert argv == ["flatpak", "run", "--env=MOZ_USE_XINPUT2=1", "--env=MOZ_ENABLE_WAYLAND=1", "org.mozilla.firefox",
                    "--new-window", "https://x"]
    argv, _ = browser.browser_command("https://x", wayland=False)                          # X11: as before
    assert argv == ["flatpak", "run", "--env=MOZ_USE_XINPUT2=1", "org.mozilla.firefox", "https://x"]
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: False)
    monkeypatch.setattr(browser.shutil, "which", _which_only("firefox"))
    argv, name = browser.browser_command("https://x", wayland=True)
    assert argv == ["firefox", "--new-window", "https://x"] and name == "firefox"
    # the process environment carries the variables too
    monkeypatch.setattr(browser, "is_wayland", lambda *a, **k: True)
    env = browser._env("firefox")
    assert env["MOZ_ENABLE_WAYLAND"] == "1" and env["MOZ_USE_XINPUT2"] == "1"
    monkeypatch.setattr(browser, "is_wayland", lambda *a, **k: False)
    assert "MOZ_ENABLE_WAYLAND" not in browser._env("firefox")


def test_wayland_flags_for_chromium_family(monkeypatch):
    from decknxmods import browser
    want = ["--ozone-platform=wayland", "--enable-features=UseOzonePlatform", "--touch-events=enabled"]
    for app_id in ("com.google.Chrome", "com.brave.Browser", "com.microsoft.Edge"):
        monkeypatch.setattr(browser, "flatpak_installed", lambda a, app_id=app_id: a == app_id)
        monkeypatch.setattr(browser.shutil, "which", _which_only("flatpak"))
        argv, name = browser.browser_command("https://x", wayland=True)
        assert name == app_id and argv == ["flatpak", "run", app_id, *want, "https://x"]
        argv, _ = browser.browser_command("https://x", wayland=False)
        assert argv == ["flatpak", "run", app_id, "--touch-events=enabled", "https://x"]
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: False)
    for binary in ("google-chrome-stable", "brave-browser", "microsoft-edge-stable", "chromium"):
        monkeypatch.setattr(browser.shutil, "which", _which_only(binary))
        argv, name = browser.browser_command("https://x", wayland=True)
        assert name == binary and argv == [binary, *want, "https://x"]
    assert "MOZ_ENABLE_WAYLAND" not in browser._env("google-chrome-stable")


def _fake_proc(alive_for=0):
    """Process that stays alive for ``alive_for`` poll() calls (a stuck 'Close 2 tabs?' dialog = forever)."""
    class P:
        def __init__(self):
            self.calls, self.log = 0, []

        def poll(self):
            self.calls += 1
            return None if (alive_for is None or self.calls <= alive_for) else 0

        def terminate(self):
            self.log.append("term")

        def kill(self):
            self.log.append("kill")
    return P()


def _clock():
    t = {"now": 0.0}
    return (lambda: t["now"]), (lambda s: t.__setitem__("now", t["now"] + s))


def test_close_browser_force_kills_after_the_grace_period(monkeypatch):
    from decknxmods import browser
    assert browser.CLOSE_GRACE_SECONDS == 1.5

    class R:
        returncode = 0
    cmds = []
    run = lambda cmd, **kw: (cmds.append(cmd), R())[1]
    which = lambda n: "/usr/bin/" + n
    # Flatpak Firefox blocked by "Close 2 tabs?": polite close sent, still running after 1.5 s -> flatpak kill
    clock, sleep = _clock()
    proc = _fake_proc(alive_for=None)
    _launch(browser, proc=proc)
    assert browser.close_launched(run=run, which=which, x11=lambda *a: False, sleep=sleep, clock=clock) is True
    assert cmds[0][:2] == ["xdotool", "search"]                                            # polite first
    assert ["flatpak", "kill", "org.mozilla.firefox"] in cmds and proc.log[:1] == ["term"]  # then hard
    assert 1.5 <= clock() < 3                                                              # waited about the grace time
    # system browser (no flatpak id): SIGTERM, then SIGKILL when it ignores it
    cmds.clear()
    clock, sleep = _clock()
    proc = _fake_proc(alive_for=None)
    _launch(browser, name="firefox", proc=proc)
    assert browser.close_launched(run=run, which=which, x11=lambda *a: False, sleep=sleep, clock=clock) is True
    assert proc.log == ["term", "kill"] and not any(c[0] == "flatpak" for c in cmds)
    # the browser quits by itself during the grace period: nothing is killed
    cmds.clear()
    clock, sleep = _clock()
    proc = _fake_proc(alive_for=3)
    _launch(browser, name="firefox", proc=proc)
    assert browser.close_launched(run=run, which=which, x11=lambda *a: False, sleep=sleep, clock=clock) is True
    assert proc.log == [] and not any(c[0] == "flatpak" for c in cmds)
    # a browser the user already had open is never killed
    clock, sleep = _clock()
    proc = _fake_proc(alive_for=None)
    _launch(browser, ours=False, proc=proc)
    assert browser.close_launched(run=run, which=which, x11=lambda *a: False, sleep=sleep, clock=clock) is False
    assert proc.log == []
    browser._last = None


def test_running_browser_detection_uses_processes_too(tmp_path, monkeypatch):
    from decknxmods import browser
    for pid, comm in (("101", "bash"), ("202", "firefox"), ("x", "chrome")):
        d = tmp_path / pid
        d.mkdir()
        (d / "comm").write_text(comm + "\n")
    assert browser.process_running("org.mozilla.firefox", str(tmp_path)) is True
    assert browser.process_running("com.brave.Browser", str(tmp_path)) is False
    assert browser.process_running("firefox", str(tmp_path / "missing")) is None
    monkeypatch.setattr(browser, "window_exists", lambda n: False)                         # native Wayland: invisible to X11
    monkeypatch.setattr(browser, "process_running", lambda n, *a: True)
    assert browser.browser_running("firefox") is True                                       # so it is NOT ours to close
    monkeypatch.setattr(browser, "process_running", lambda n, *a: False)
    assert browser.browser_running("firefox") is False
    monkeypatch.setattr(browser, "window_exists", lambda n: None)
    monkeypatch.setattr(browser, "process_running", lambda n, *a: None)
    assert browser.browser_running("firefox") is None


def _collection_stack(monkeypatch):
    """home > GameScreen > CollectionScreen > ModDetailScreen > BrowserWaitScreen (Free account)."""
    from types import SimpleNamespace
    from decknxmods import app as appmod
    from decknxmods.ui.collection import CollectionScreen
    from decknxmods.ui.gamescreen import GameScreen
    from decknxmods.ui.screens import ModDetailScreen
    game = SimpleNamespace(id="witcher3", nexus_domain="witcher3")
    home = SimpleNamespace(on_resume=lambda: None)
    gs = GameScreen.__new__(GameScreen)
    gs.game, gs.set_tab, gs.on_resume = game, lambda t: gs.__dict__.setdefault("tabs", []).append(t), lambda: None
    coll = CollectionScreen.__new__(CollectionScreen)
    resumed = []
    coll.on_resume = lambda: resumed.append("collection")
    detail = ModDetailScreen.__new__(ModDetailScreen)
    detail.source_collection_screen = coll
    detail.on_resume = lambda: resumed.append("detail")
    wait = SimpleNamespace(mod={"mod_id": 5, "name": "Cool Mod"}, on_resume=lambda: resumed.append("wait"))
    toasts = []
    app = SimpleNamespace(wait_screen=wait, wait_source=None, stack=[home, gs, coll, detail, wait],
                          inputs=SimpleNamespace(reset=lambda: None), after_browser_download=lambda name="": None,
                          toast=lambda *a, **k: toasts.append(a), settings=SimpleNamespace(nexus_premium=False),
                          open_external=lambda u: True, watch_manual_downloads=lambda g, m: None,
                          push=lambda s: app.stack.append(s))
    return appmod, app, game, home, gs, coll, detail, wait, resumed, toasts


def test_free_download_from_a_collection_returns_to_the_collection(monkeypatch):
    appmod, app, game, home, gs, coll, detail, wait, resumed, toasts = _collection_stack(monkeypatch)
    app.wait_screen = None
    app.stack = [home, gs, coll, detail]
    appmod.App.open_mod_files_page(app, game, {"mod_id": 5, "name": "Cool Mod"})
    assert app.wait_source is coll and type(app.stack[-1]).__name__ == "BrowserWaitScreen"   # context remembered
    appmod.App.wait_captured(app, game)                                                      # nxm:// or ~/Downloads
    assert app.stack == [home, gs, coll]                                                     # not left on the mod page
    assert app.wait_source is None and app.wait_screen is None
    assert resumed == ["collection"]
    assert toasts and "Cool Mod" in toasts[-1][0] and "collection" in toasts[-1][0].lower()


def test_free_download_from_a_plain_mod_page_still_shows_the_downloads_tab(monkeypatch):
    appmod, app, game, home, gs, coll, detail, wait, resumed, toasts = _collection_stack(monkeypatch)
    detail.source_collection_screen = None                                                   # opened from a mod list
    app.stack = [home, gs, detail, wait]
    appmod.App.wait_captured(app, game)
    assert app.stack == [home, gs] and gs.tabs == ["local"] and toasts == []


def test_collection_opens_mod_pages_with_their_source(monkeypatch):
    import inspect
    from decknxmods.ui import collection
    from decknxmods.ui.screens import ModDetailScreen
    assert "source_collection_screen=self" in inspect.getsource(collection.CollectionScreen.open_mod)
    assert inspect.signature(ModDetailScreen.__init__).parameters["source_collection_screen"].default is None


@pytest.fixture(autouse=True)
def _no_real_release_page(monkeypatch, tmp_path_factory):
    """Tests never talk to github.com: the web "latest release" probe answers 404 (= inconclusive) unless a test
    installs its own fake."""
    import requests
    from decknxmods import browser, config
    monkeypatch.setattr(requests, "head", lambda *a, **k: _Redirect("", 404))
    monkeypatch.setattr(config, "CACHE_DIR", str(tmp_path_factory.mktemp("cache")))   # browser / cover state files
    monkeypatch.setattr(browser, "_last_open", None)
    monkeypatch.setattr(browser, "_last", None)
    real_dirs = browser.firefox_profile_dirs                                         # never touch the real profile:
    monkeypatch.setattr(browser, "firefox_profile_dirs", lambda home=None: [] if home is None else real_dirs(home))


# ---- update check through the github.com redirect (no API rate limit)
class _Redirect:
    def __init__(self, location="", status=302):
        self.status_code, self.headers = status, {"Location": location}
        self.closed = False

    def close(self):
        self.closed = True


def test_update_check_reads_the_tag_from_the_releases_latest_redirect(monkeypatch):
    import requests
    from decknxmods import __version__, updates
    seen = []

    def head(url, **kw):
        seen.append(("HEAD", url, kw.get("allow_redirects")))
        return _Redirect("https://github.com/NaxsiuTv/deck-nx-mods/releases/tag/v99.1.2.3")
    monkeypatch.setattr(requests, "head", head)
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("API must not be used")))
    info = updates.check_app_update("NaxsiuTv/deck-nx-mods")
    assert seen == [("HEAD", "https://github.com/NaxsiuTv/deck-nx-mods/releases/latest", False)]
    assert info["latest"] == "99.1.2.3" and info["newer"] is True
    base = "https://github.com/NaxsiuTv/deck-nx-mods/releases/download/v99.1.2.3/DeckNxMods-99.1.2.3-steamos-x86_64.tar.gz"
    assert info["asset"]["url"] == base and info["sha_asset"]["url"] == base + ".sha256"
    assert info["asset"]["name"] == "DeckNxMods-99.1.2.3-steamos-x86_64.tar.gz" and info["url"].endswith("/tag/v99.1.2.3")
    monkeypatch.setattr(requests, "head", lambda *a, **k: _Redirect(f".../releases/tag/v{__version__}"))
    assert updates.check_app_update("o/r")["newer"] is False


def test_update_check_falls_back_to_get_then_to_the_api(monkeypatch, tmp_path):
    import requests
    from decknxmods import config, updates
    monkeypatch.setattr(config, "CACHE_DIR", str(tmp_path))
    order = []
    monkeypatch.setattr(requests, "head", lambda *a, **k: order.append("head") or (_ for _ in ()).throw(requests.ConnectionError("x")))
    monkeypatch.setattr(requests, "get", lambda url, **k: order.append("get") or _Redirect("/o/r/releases/tag/v7.0.0"))
    assert updates.check_app_update("o/r")["latest"] == "7.0.0" and order == ["head", "get"]
    # both web requests inconclusive (404 = private repo): the API is the fallback, and it uses the ETag
    order.clear()

    class Api:
        def __init__(self, status, etag="", data=None):
            self.status_code, self.headers, self._d = status, ({"ETag": etag} if etag else {}), data

        def json(self):
            return self._d

        def raise_for_status(self):
            pass
    sent = []
    monkeypatch.setattr(requests, "head", lambda *a, **k: _Redirect("", 404))

    def get(url, headers=None, **k):
        if "api.github.com" not in url:
            return _Redirect("", 404)
        sent.append(headers.get("If-None-Match"))
        if headers.get("If-None-Match"):
            return Api(304)
        return Api(200, '"abc"', {"tag_name": "v8.0.0", "html_url": "u", "assets": [], "body": ""})
    monkeypatch.setattr(requests, "get", get)
    assert updates.check_app_update("o/r")["latest"] == "8.0.0"
    assert updates.check_app_update("o/r")["latest"] == "8.0.0"                              # 304 served from the cache
    assert sent == [None, '"abc"']


def test_update_check_errors_and_web_assets_are_downloadable(monkeypatch):
    import requests
    from decknxmods import selfupdate, updates
    monkeypatch.setattr(requests, "head", lambda *a, **k: _Redirect("https://github.com/o/r/releases"))   # no release yet
    with pytest.raises(RuntimeError, match="No releases"):
        updates.check_app_update("o/r")
    def boom(*a, **k):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(requests, "head", boom)
    monkeypatch.setattr(requests, "get", boom)
    with pytest.raises(RuntimeError, match="Network error"):
        updates.check_app_update("o/r")
    sent = {}

    class Dl:
        headers = {"Content-Length": "3"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            return [b"abc"]
    monkeypatch.setattr(requests, "get", lambda url, headers=None, **k: sent.update(h=headers) or Dl())
    asset = {"name": "a.tar.gz", "url": "https://github.com/o/r/releases/download/v1/a.tar.gz", "web": True}
    import tempfile, os
    with tempfile.TemporaryDirectory() as d:
        selfupdate.download(asset, os.path.join(d, "a"), token="SECRET")
        assert "Authorization" not in sent["h"] and "Accept" not in sent["h"]               # public URL: no token sent
        updates.download_app_asset(asset, "SECRET", directory=d)
        assert "Authorization" not in sent["h"]


# ------------------------------------------------------------------ v0.5.13.12
def test_one_click_never_opens_two_browser_windows(monkeypatch):
    import threading
    from decknxmods import browser
    started = []
    monkeypatch.setattr(browser.subprocess, "Popen", lambda argv, **kw: started.append(argv) or type("P", (), {"pid": 4242})())
    monkeypatch.setattr(browser, "_activate_async", lambda n: None)
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"firefox"}))
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: False)
    monkeypatch.setattr(browser, "browser_running", lambda n: False)
    url = "https://www.nexusmods.com/witcher3/mods/1?tab=files"
    assert browser.open_external(url) == "firefox" and browser.open_external(url) == "firefox"   # tap + A fired together
    assert len(started) == 1
    assert browser.last_launch().we_started is True                                              # still ours after the repeat
    # two threads at the same time: still one window
    browser._last_open = None
    started.clear()
    ts = [threading.Thread(target=browser.open_external, args=(url,)) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(started) == 1
    # another page, or the same page after the debounce time, opens normally
    browser.open_external(url + "&x=1")
    assert len(started) == 2
    t0 = browser._last_open[1]
    monkeypatch.setattr(browser.time, "time", lambda: t0 + browser.DEBOUNCE_SECONDS + 1)
    browser.open_external(url + "&x=1")
    assert len(started) == 3
    assert browser.DEBOUNCE_SECONDS >= 3


def test_a_browser_we_started_earlier_is_still_ours_after_a_failed_close_or_restart(tmp_path, monkeypatch):
    from decknxmods import browser
    monkeypatch.setattr(browser.subprocess, "Popen", lambda argv, **kw: type("P", (), {"pid": 777})())
    monkeypatch.setattr(browser, "_activate_async", lambda n: None)
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"firefox"}))
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: False)
    monkeypatch.setattr(browser, "browser_running", lambda n: False)
    browser.open_external("https://a")
    assert browser.last_launch().we_started and os.path.isfile(browser._state_path())          # persisted with the pid
    proc_dir = tmp_path / "proc"
    (proc_dir / "777").mkdir(parents=True)
    assert browser._owned_alive("firefox", str(proc_dir)) is True
    assert browser._owned_alive("com.google.Chrome", str(proc_dir)) is False
    assert browser._owned_alive("firefox", str(tmp_path / "other")) is False                   # that process is gone
    # app restarted (no in-memory launch), the old Firefox of ours still runs: the next page is still ours
    browser._last, browser._last_open = None, None
    monkeypatch.setattr(browser, "browser_running", lambda n: True)
    monkeypatch.setattr(browser, "_owned_alive", lambda n, *a: True)
    browser.open_external("https://b")
    assert browser.last_launch().we_started is True
    monkeypatch.setattr(browser, "_owned_alive", lambda n, *a: False)                          # a browser the user opened
    browser._last, browser._last_open = None, None
    browser.open_external("https://c")
    assert browser.last_launch().we_started is False
    # a successful close forgets it, a failed one keeps it
    browser._last = browser.Launch("firefox", True, type("P", (), {"pid": 5, "poll": lambda s: 0})())
    browser._remember_launch(browser._last)
    assert os.path.isfile(browser._state_path())
    class R:
        returncode = 0
    assert browser.close_launched(run=lambda *a, **k: R(), which=lambda n: "/x/" + n, x11=lambda *a: False,
                                  sleep=lambda s: None) is True
    assert browser.last_launch() is None and not os.path.exists(browser._state_path())
    browser._last = browser.Launch("firefox", True, type("P", (), {"pid": 5, "poll": lambda s: None,
                                                                    "terminate": lambda s: None, "kill": lambda s: None})())
    class Bad:
        returncode = 1
    assert browser.close_launched(run=lambda *a, **k: Bad(), which=lambda n: "/x/" + n, x11=lambda *a: False,
                                  sleep=lambda s: None) is True                                # killed the process
    browser._last = browser.Launch("firefox", True, None)
    assert browser.close_launched(run=lambda *a, **k: Bad(), which=lambda n: None, x11=lambda *a: False,
                                  sleep=lambda s: None) is False
    assert browser.last_launch() is not None                                                   # still ours: retried later


def test_notify_send_is_used_when_available():
    from decknxmods import browser
    sent = []
    popen = lambda argv, **kw: sent.append(argv)
    assert browser.notify("Download started: Cool\nMod", which=lambda n: "/usr/bin/" + n, popen=popen) is True
    assert sent == [["notify-send", "DeckNxMods", "Download started: Cool Mod"]]
    assert browser.notify("x", which=lambda n: None, popen=popen) is False and len(sent) == 1
    def boom(*a, **k):
        raise OSError("no")
    assert browser.notify("x", which=lambda n: "/x", popen=boom) is False
    # after_download: the notification goes out first and even in "stay" mode (no windows are touched)
    calls = []
    import pytest as _pt
    mp = _pt.MonkeyPatch()
    mp.setattr(browser, "notify", lambda body, *a, **k: calls.append(("notify", body)) or True)
    mp.setattr(browser, "close_launched", lambda *a, **k: calls.append("close") or True)
    mp.setattr(browser, "raise_window", lambda w, *a, **k: calls.append(("focus", w)) or True)
    mp.setattr(browser.time, "sleep", lambda s: None)
    try:
        browser._last = browser.Launch("org.mozilla.firefox", True)
        assert browser.after_download("stay", 9, "Download started: M") == ["notify"] and calls == [("notify", "Download started: M")]
        calls.clear()
        assert browser.after_download("close", 9, "Download started: M") == ["notify", "close", "focus"]
        assert calls == [("notify", "Download started: M"), "close", ("focus", 9)]
    finally:
        mp.undo()
        browser._last = None


def _capture_app(monkeypatch, mode):
    """A tiny stand-in App wired with the REAL capture methods, to follow nxm:// and ~/Downloads end to end."""
    from types import SimpleNamespace
    from decknxmods import app as appmod, browser
    from decknxmods.ui import screens
    done = []
    monkeypatch.setattr(browser, "after_download", lambda m, win, notice="": done.append((m, win, notice)) or ["close"])

    class Inline:
        def __init__(self, target, args=(), daemon=None):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)
    monkeypatch.setattr(appmod.threading, "Thread", Inline)
    monkeypatch.setattr(screens, "run_async", lambda app, fn, ok, err=None: ok(fn()))
    g = SimpleNamespace(id="w3", nexus_domain="witcher3", name="W3")
    wait = SimpleNamespace(mod={"mod_id": 5, "name": "Cool Mod"})
    app = SimpleNamespace(
        games=[g], settings=SimpleNamespace(api_key="K" * 30, after_browser=mode), wait_screen=wait, wait_source=None,
        stack=[], pg=SimpleNamespace(display=SimpleNamespace(get_wm_info=lambda: {"window": 31337}),
                                     key=SimpleNamespace(get_focused=lambda: False)),
        client=SimpleNamespace(mod=lambda d, i, quiet=False: {"name": "Cool Mod"},
                               files=lambda d, i: [{"file_id": 9, "name": "f.zip", "version": "1"}]),
        toast=lambda *a, **k: None, pending_collection={}, downloads=SimpleNamespace(submit=lambda t: None),
        _after_browser_work=appmod.App._after_browser_work, pending_manual=[], _watch_poll=0.0, offer_install=lambda *a: None)
    app.after_browser_download = lambda name="": appmod.App.after_browser_download(app, name)
    app.wait_captured = lambda game, mod=None: appmod.App.wait_captured(app, game, mod)
    return appmod, app, g, done


def test_close_browser_fires_when_the_nxm_link_arrives_through_the_queue(monkeypatch):
    from decknxmods import browser, nxm
    appmod, app, g, done = _capture_app(monkeypatch, "close")
    browser._last = browser.Launch("org.mozilla.firefox", True)
    appmod.App.handle_nxm(app, "nxm://witcher3/mods/5/files/9?key=abcDEF&expires=1700000000&user_id=1")
    assert done == [("close", 31337, "Download started: Cool Mod")]                 # closes + restores DeckNxMods
    # the real IPC queue: a link written by the hand-off process is delivered by drain() and reaches handle_nxm
    import inspect
    assert "nxm.drain()" in inspect.getsource(appmod.App.run) and "self.handle_nxm(url)" in inspect.getsource(appmod.App.run)
    browser._last = None


def test_close_browser_fires_when_a_file_shows_up_in_downloads(monkeypatch, tmp_path):
    from decknxmods import browser, dlwatch
    appmod, app, g, done = _capture_app(monkeypatch, "close")
    dl = tmp_path / "Downloads"
    dl.mkdir()
    clock = [1000.0]
    app.dl_watch = dlwatch.DownloadWatcher(str(dl), str(tmp_path / "dest"), g, {"mod_id": 5, "name": "Cool Mod"}, 600,
                                           now=lambda: clock[0])
    (dl / "cool.zip").write_bytes(b"z" * 50)
    os.utime(dl / "cool.zip", (900, 900))
    app.stack = [__import__("types").SimpleNamespace(overlay=False)]
    browser._last = browser.Launch("org.mozilla.firefox", True)
    appmod.App._poll_manual_downloads(app, 3.0)
    clock[0] += 5
    appmod.App._poll_manual_downloads(app, 3.0)                                      # Manual Download completed
    assert done == [("close", 31337, "Download started: Cool Mod")]
    browser._last = None


def test_nothing_is_closed_for_a_browser_the_app_did_not_open(monkeypatch):
    from decknxmods import browser
    appmod, app, g, done = _capture_app(monkeypatch, "close")
    browser._last = None
    appmod.App.handle_nxm(app, "nxm://witcher3/mods/5/files/9?key=abcDEF&expires=1700000000&user_id=1")
    assert done == []
    app.settings.after_browser = "stay"
    app.wait_screen = type("W", (), {"mod": {"mod_id": 5, "name": "Cool Mod"}})()
    browser._last = browser.Launch("org.mozilla.firefox", True)
    appmod.App.handle_nxm(app, "nxm://witcher3/mods/5/files/9?key=abcDEF&expires=1700000000&user_id=1")
    assert done == [("stay", 31337, "Download started: Cool Mod")]                   # notification only
    browser._last = None


def test_collection_get_uses_the_full_browser_and_returns_to_the_collection(monkeypatch):
    from types import SimpleNamespace
    from decknxmods.ui.collection import CollectionScreen
    scr = CollectionScreen.__new__(CollectionScreen)
    scr.game, scr.domain = SimpleNamespace(id="w3", nexus_domain="witcher3"), "witcher3"
    scr.col = {"slug": "abc", "mods": [{"mod_id": 5, "file_id": 9, "name": "Cool Mod", "thumbnail": "t"}]}
    opened, files, steam_overlay = [], [], []
    app = SimpleNamespace(settings=SimpleNamespace(nexus_premium=False), pending_collection={},
                          open_url=lambda u: steam_overlay.append(u),
                          open_mod_files_page=lambda g, m, source=None: files.append((g, m, source)))
    scr.app = app
    scr.get_mod(0)
    assert steam_overlay == []                                                       # never Steam's overlay browser
    assert len(files) == 1 and files[0][1]["mod_id"] == 5 and files[0][2] is scr    # same path as ModDetailScreen
    assert app.pending_collection[("w3", 5, 9)][0] == "abc"                          # the nxm:// download joins the collection
    # the page the browser gets is exactly the one ModDetailScreen uses
    from decknxmods import app as appmod
    started, pushed = [], []
    fake = SimpleNamespace(open_external=lambda u: started.append(u) or True, wait_screen=None, stack=[], wait_source=None,
                           watch_manual_downloads=lambda g, m: None, push=pushed.append)
    appmod.App.open_mod_files_page(fake, scr.game, files[0][1], source=scr)
    assert started == ["https://www.nexusmods.com/witcher3/mods/5?tab=files"]
    assert fake.wait_source is scr and type(pushed[0]).__name__ == "BrowserWaitScreen"
    toasts = []
    fake2 = SimpleNamespace(wait_screen=pushed[0], wait_source=scr, stack=[SimpleNamespace(on_resume=lambda: None), scr, pushed[0]],
                            inputs=SimpleNamespace(reset=lambda: None), after_browser_download=lambda name="": None,
                            toast=lambda *a, **k: toasts.append(a))
    scr.on_resume = lambda: None
    appmod.App.wait_captured(fake2, scr.game)
    assert fake2.stack[-1] is scr and toasts and "Cool Mod" in toasts[0][0]


# ---- game covers
SEARCH_ITEMS = [{"type": "app", "name": "Resident Evil Requiem Deluxe Edition Soundtrack", "id": 111},
                {"type": "app", "name": "Resident Evil Requiem", "id": 3764200,
                 "tiny_image": "https://cdn.example/capsule_231x87.jpg"},
                {"type": "app", "name": "Resident Evil 4", "id": 222}]
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


class _Web:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, params=None, **kw):
        self.calls.append((url, params))
        for key, val in self.routes.items():
            if key in url:
                if callable(val):
                    val = val(url, params)
                return val
        return type("R", (), {"status_code": 404, "content": b"", "json": lambda self: {}})()


def _resp(status=200, content=b"", data=None):
    return type("R", (), {"status_code": status, "content": content, "json": lambda self: data or {}})()


def test_cover_search_picks_the_game_itself_and_never_an_unrelated_result():
    from decknxmods import covers
    assert covers.pick_result("Resident Evil Requiem", SEARCH_ITEMS)["id"] == 3764200
    assert covers.pick_result("resident evil: requiem", SEARCH_ITEMS)["id"] == 3764200
    assert covers.pick_result("Resident Evil Requiem - Deluxe", SEARCH_ITEMS)["id"] == 3764200
    assert covers.pick_result("Totally Different Game", SEARCH_ITEMS) is None
    assert covers.pick_result("", SEARCH_ITEMS) is None


def test_missing_cover_is_fetched_from_the_steam_store_and_cached(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from decknxmods import covers, steam
    monkeypatch.setattr(steam, "local_header_image", lambda appid: None)                   # no librarycache entry
    web = _Web({
        "storesearch": lambda u, p: _resp(200, data={"items": SEARCH_ITEMS}),
        "appdetails": lambda u, p: _resp(200, data={"3764200": {"data": {"header_image": "https://cdn.example/hash/header_abc.jpg"}}}),
        "hash/header_abc.jpg": _resp(200, JPEG),
    })
    game = SimpleNamespace(id="residentevilrequiem", name="Resident Evil Requiem", steam_appid="")
    r = covers.CoverResolver(getter=web, spawn=lambda fn: fn())
    assert r.source(game) is None                                                           # lookup ran (inline here)
    path = covers.cover_path("residentevilrequiem")
    assert open(path, "rb").read() == JPEG and path.startswith(str(tmp_path)) or path.startswith(covers.covers_dir())
    storesearch = next(c for c in web.calls if "storesearch" in c[0])
    assert storesearch[1] == {"term": "Resident Evil Requiem", "l": "english", "cc": "US"}
    assert r.source(game) == path                                                           # next frame: the saved file
    n = len(web.calls)
    r.source(game)
    assert len(web.calls) == n                                                              # cached: no more requests


def test_cover_falls_back_to_library_art_and_other_images(monkeypatch):
    from decknxmods import covers
    # only the 600x900 poster exists on the CDN; header.jpg is a 404 (typical for a brand new release)
    web = _Web({"library_600x900.jpg": _resp(200, JPEG)})
    found = covers.find_cover("X", appid="123", get=web)
    assert found and found[0].endswith("/123/library_600x900.jpg") and found[1] == JPEG
    # nothing on the CDN: the store's tiny_image from the search is the last resort
    web = _Web({"storesearch": lambda u, p: _resp(200, data={"items": SEARCH_ITEMS}),
                "capsule_231x87": _resp(200, JPEG)})
    found = covers.find_cover("Resident Evil Requiem", get=web)
    assert found and found[0] == "https://cdn.example/capsule_231x87.jpg"
    # HTML error pages and giant files are never saved as a cover
    assert covers._download("https://x", get=lambda *a, **k: _resp(200, b"<html>nope</html>")) is None
    assert covers.find_cover("Nope", get=_Web({"storesearch": lambda u, p: _resp(200, data={"items": []})})) is None


def test_failed_cdn_header_triggers_the_lookup_and_failures_are_retried_later(monkeypatch):
    from types import SimpleNamespace
    from decknxmods import covers, steam
    monkeypatch.setattr(steam, "local_header_image", lambda appid: None)
    spawned = []
    web = _Web({})
    r = covers.CoverResolver(getter=web, spawn=lambda fn: spawned.append(fn))
    game = SimpleNamespace(id="g1", name="Brand New Game", steam_appid="999")
    assert r.source(game) == steam.header_image_url("999")                                  # first the normal CDN header
    assert spawned == []
    r.mark_failed(game)                                                                     # ... which did not load
    assert len(spawned) == 1 and r.source(game) is None
    r.mark_failed(game)
    assert len(spawned) == 1                                                                # one lookup at a time
    spawned[0]()                                                                            # nothing found anywhere
    assert r.lookup(game) is False                                                          # not retried straight away
    r._failed_at["g1"] -= covers.RETRY_AFTER + 1
    assert r.lookup(game) is True


def test_home_card_asks_for_a_fallback_cover_when_the_picture_does_not_load():
    import inspect
    from decknxmods.ui import gfx, screens
    src = inspect.getsource(screens.HomeScreen._draw_game) if hasattr(screens, "HomeScreen") else ""
    if not src:
        cls = next(c for c in vars(screens).values() if isinstance(c, type) and hasattr(c, "_draw_game"))
        src = inspect.getsource(cls._draw_game)
    assert "self.app.covers.source(g)" in src and "self.app.images.failed(src)" in src and "mark_failed(g)" in src
    cache = gfx.ImageCache.__new__(gfx.ImageCache)
    import threading
    cache._lock, cache._raw = threading.Lock(), {"bad.jpg": None, "ok.jpg": object()}
    assert cache.failed("bad.jpg") is True and cache.failed("ok.jpg") is False and cache.failed("new.jpg") is False


# ------------------------------------------------------------------ v0.5.13.13
def _make_firefox_profiles(home):
    made = {}
    for key, base in (("flatpak", home / ".var/app/org.mozilla.firefox/.mozilla/firefox"),
                      ("system", home / ".mozilla/firefox")):
        prof = base / "abcd.default-release"
        (prof / "sessionstore-backups").mkdir(parents=True)
        for f in ("prefs.js", "cookies.sqlite", "places.sqlite", "logins.json", "sessionstore.jsonlz4"):
            (prof / f).write_bytes(b"data")
        for f in ("recovery.jsonlz4", "recovery.baklz4", "previous.jsonlz4"):
            (prof / "sessionstore-backups" / f).write_bytes(b"tabs")
        junk = base / "Crash Reports"                                            # not a profile: left alone
        junk.mkdir()
        (junk / "sessionstore.jsonlz4").write_bytes(b"x")
        made[key] = prof
    return made


def test_firefox_session_files_are_removed_but_the_rest_of_the_profile_stays(tmp_path):
    from decknxmods import browser
    made = _make_firefox_profiles(tmp_path)
    removed = browser.clean_firefox_session(str(tmp_path))
    assert len(removed) == 6                                                        # 3 files in each of the 2 profiles
    for prof in made.values():
        assert not (prof / "sessionstore.jsonlz4").exists()
        assert not (prof / "sessionstore-backups" / "recovery.jsonlz4").exists()
        assert not (prof / "sessionstore-backups" / "recovery.baklz4").exists()
        for keep in ("cookies.sqlite", "prefs.js", "places.sqlite", "logins.json"):  # Nexus login survives
            assert (prof / keep).read_bytes() == b"data", keep
        assert (prof / "sessionstore-backups" / "previous.jsonlz4").exists()        # only what restores the tabs goes
    assert (tmp_path / ".mozilla/firefox/Crash Reports/sessionstore.jsonlz4").exists()   # not a profile
    assert browser.clean_firefox_session(str(tmp_path)) == []                        # nothing left, harmless
    assert browser.clean_firefox_session(str(tmp_path / "nohome")) == []


def test_session_is_only_cleared_for_a_fresh_firefox_started_by_the_app(monkeypatch):
    from decknxmods import browser
    cleaned = []
    monkeypatch.setattr(browser, "clean_firefox_session", lambda home=None: cleaned.append(1) or [])
    monkeypatch.setattr(browser.subprocess, "Popen", lambda argv, **kw: type("P", (), {"pid": 9})())
    monkeypatch.setattr(browser, "_activate_async", lambda n: None)
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: a == "org.mozilla.firefox")
    monkeypatch.setattr(browser.shutil, "which", _fake_which({"flatpak"}))
    state = {"running": False}
    monkeypatch.setattr(browser, "browser_running", lambda n: state["running"])
    browser.open_external("https://a")
    assert cleaned == [1]                                                           # nothing was running: ours, cleared
    for running in (True, None):                                                    # the user's own Firefox / unknown
        cleaned.clear()
        state["running"] = running
        browser._last, browser._last_open = None, None
        browser.open_external("https://b")
        assert cleaned == [], running
    cleaned.clear()
    state["running"] = False
    monkeypatch.setattr(browser, "flatpak_installed", lambda a: a == "com.google.Chrome")
    browser._last, browser._last_open = None, None
    browser.open_external("https://c")
    assert cleaned == []                                                            # other browsers have no such files


def _collection_for_refresh(monkeypatch):
    from types import SimpleNamespace
    from decknxmods.ui import collection
    from decknxmods.ui.collection import CollectionScreen
    scr = CollectionScreen.__new__(CollectionScreen)
    mods = [{"mod_id": 1, "file_id": 10, "name": "A", "size": 5}, {"mod_id": 2, "file_id": 20, "name": "B", "size": 5}]
    scr.game = SimpleNamespace(id="w3", name="W3", nexus_domain="witcher3")
    scr.col = {"slug": "abc", "name": "C", "mods": mods, "author": "me", "revision": 1}
    scr.domain, scr.focus, scr.tab, scr.sel, scr.scroll, scr.desc_scroll = "witcher3", "install", 0, 0, 0.0, 0.0
    scr.loading, scr.error, scr.busy, scr.desc_lines, scr.bug_total = False, "", False, None, None
    scr.status, scr.hits, scr.t = {}, [], 0.0
    installed = set()
    monkeypatch.setattr(collection.cols, "status", lambda m, g, c: {(x["mod_id"], x["file_id"]): ("installed" if x["mod_id"] in installed else "missing") for x in c["mods"]})
    toasts = []
    scr.app = SimpleNamespace(mods=None, toast=lambda *a, **k: toasts.append(a), settings=SimpleNamespace(nexus_premium=False, api_key="K"),
                              open_url=lambda u: None)
    return scr, installed, toasts


def test_collection_statuses_refresh_when_a_mod_finishes_installing(monkeypatch):
    from types import SimpleNamespace
    from decknxmods import app as appmod
    scr, installed, toasts = _collection_for_refresh(monkeypatch)
    scr._refresh()
    assert scr.counts() == (0, 2)
    installed.add(1)                                                                # finished in the background
    scr.on_task_done(SimpleNamespace(mod_id=1))                                     # what App._on_task_event calls
    assert scr.status[(1, 10)] == "installed" and scr.counts() == (1, 2)
    # wired through the real app event: every screen on the stack with on_task_done is told
    notified = []
    fake = SimpleNamespace(toast=lambda *a, **k: None, stack=[SimpleNamespace(), scr])
    scr.on_task_done = lambda t: notified.append(t)
    appmod.App._on_task_event(fake, "done", SimpleNamespace(name="A", error=""))
    assert len(notified) == 1
    # coming back to the collection after a browser download refreshes as well
    installed.add(2)
    scr.__dict__.pop("on_task_done")
    scr.on_resume()
    assert scr.counts() == (2, 2)


def test_collection_refresh_button_and_shortcut(monkeypatch):
    import pygame
    from decknxmods.ui import gfx, input as inp
    scr, installed, toasts = _collection_for_refresh(monkeypatch)
    scr._refresh()
    installed.add(2)
    scr.handle_action(inp.SELECT)                                                   # the View button
    assert scr.counts() == (1, 2) and toasts and "1 of 2" in toasts[-1][0]
    installed.add(1)
    scr.focus = "page"
    scr.handle_action(inp.DOWN)
    assert scr.focus == "refresh"
    scr.handle_action(inp.DOWN)
    assert scr.focus == "refresh"
    scr.handle_action(inp.A)
    assert scr.counts() == (2, 2)
    scr.handle_action(inp.UP)
    assert scr.focus == "page" and ("View", "Refresh") in scr.hints()
    # touch: the button is drawn and hit-testable at both scales, and the Free hint below it stays on screen
    seen = []
    real = gfx.text
    monkeypatch.setattr(gfx, "text", lambda surf, s, pos, *a, **k: (seen.append((str(s), pos)), real(surf, s, pos, *a, **k))[1])
    for sc in (1.0, 1.5):
        gfx.set_scale(sc)
        scr.hits = []
        scr.focus = "install"
        installed.clear()
        scr._refresh()
        scr.draw(pygame.Surface((int(1280 * sc), int(800 * sc))))
    gfx.set_scale(1.0)
    assert any(s == "Refresh" for s, _ in seen)
    gfx.set_scale(1.0)
    scr.hits = []
    scr.draw(pygame.Surface((1280, 800)))
    pos = next(p for s, p in seen if s == "Refresh")
    tap = next(fn for r, fn in scr.hits if r.collidepoint(pos) and r.w < 600 and r.h <= gfx.BTN_H)   # tap on the button
    toasts.clear()
    installed.update({1, 2})
    tap()
    assert scr.counts() == (2, 2) and scr.focus == "refresh" and toasts
    hint_ys = [p[1] for s, p in seen if s.startswith("Free account") or "Mod Manager Download" in s]
    assert all(y < gfx.H - gfx.FOOTER_H for y in hint_ys)


def test_update_in_gaming_mode_shows_the_close_message_instead_of_restarting(monkeypatch):
    from types import SimpleNamespace
    from decknxmods import app as appmod, selfupdate
    from decknxmods.ui import screens
    monkeypatch.setattr(selfupdate, "perform", lambda info, token, progress=None: "/app")
    monkeypatch.setattr(screens, "run_async", lambda app, fn, ok=None, err=None: ok(fn()))
    log_ = []

    def fake():
        return SimpleNamespace(update_busy=False, update_info={"latest": "9"}, settings=SimpleNamespace(github_token=""),
                               update_state="", toast=lambda *a, **k: log_.append(("toast",) + a), call_soon=lambda f: f(),
                               restart=lambda: log_.append("restart"), show_update_installed=lambda: log_.append("modal"),
                               in_gaming_mode=lambda: gaming[0])
    gaming = [True]
    appmod.App.run_update(fake())
    assert log_ == ["modal"]                                                        # no restart under Steam
    log_.clear()
    gaming[0] = False                                                               # desktop: the old behaviour
    appmod.App.run_update(fake())
    assert "restart" in log_ and "modal" not in log_
    for env, want in (({"SteamAppId": "1"}, True), ({"SteamGameId": "2"}, True), ({"GAMESCOPE_WAYLAND_DISPLAY": "g"}, True),
                      ({}, False)):
        for k in ("SteamAppId", "SteamGameId", "GAMESCOPE_WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        assert appmod.App.in_gaming_mode() is want


def test_update_installed_screen_text_countdown_and_close_button(monkeypatch):
    import pygame
    from types import SimpleNamespace
    from decknxmods.ui import gfx, input as inp
    from decknxmods.ui.extra import UpdateInstalledScreen
    quits = []
    app = SimpleNamespace(stack=[], settings=SimpleNamespace(touch_speed=1.0), quit=lambda: quits.append(1))
    scr = UpdateInstalledScreen(app)
    app.stack.append(scr)
    assert scr.TEXT == "Update installed! DeckNxMods will now close \u2014 please launch it again from Steam."
    seen = []
    real = gfx.text
    monkeypatch.setattr(gfx, "text", lambda surf, s, *a, **k: (seen.append(str(s)), real(surf, s, *a, **k))[1])
    for sc in (1.0, 1.5):
        gfx.set_scale(sc)
        scr.render(pygame.Surface((int(1280 * sc), int(800 * sc))), 0.0)
    gfx.set_scale(1.0)
    text = " ".join(seen)
    assert "Update installed!" in text and "DeckNxMods will now close" in text and "launch it again from Steam" in text
    assert "Closing in 3 s" in text
    # countdown: nothing for 2 s, then the app closes by itself (once)
    scr.update(1.0)
    scr.update(1.0)
    assert quits == []
    scr.update(1.5)
    scr.update(1.0)
    assert quits == [1]
    # A (and a tap on Close App) closes at once
    quits.clear()
    scr2 = UpdateInstalledScreen(app, seconds=3)
    scr2.render(pygame.Surface((1280, 800)), 0.0)
    scr2.handle_action(inp.A)
    assert quits == [1]
    scr3 = UpdateInstalledScreen(app)
    scr3.render(pygame.Surface((1280, 800)), 0.0)
    quits.clear()
    scr3.hits[-1][1]()
    assert quits == [1] and ("A", "Close App") in scr3.hints()
    import inspect
    from decknxmods import app as appmod
    assert "UpdateInstalledScreen" in inspect.getsource(appmod.App.show_update_installed)
