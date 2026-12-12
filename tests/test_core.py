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
        z.writeall(tmp_path / "src", arcname="")
    assert archives.detect_format(str(arc)) == "7z"
    assert archives.extract(str(arc), str(tmp_path / "out")) == ["Mod/a.pak"]

    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../../escape.txt", "x")
        z.writestr("ok/file.txt", "y")
    assert archives.extract(str(bad), str(tmp_path / "out2")) == ["ok/file.txt"]
    assert not (tmp_path / "escape.txt").exists()
