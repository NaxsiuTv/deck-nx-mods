import importlib
import os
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
