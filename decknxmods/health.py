"""Health & Fixes: conflicts, missing requirements, folder-structure and permission problems."""
from __future__ import annotations

import os
import re
import shutil
import stat
from dataclasses import dataclass, field

from . import layout, log
from .games import GameProfile
from .modmanager import ORDER_PREFIX, InstalledMod, ModManager, _prune_empty_dirs


@dataclass
class Issue:
    id: str
    severity: str            # error | warn | info
    title: str
    detail: str = ""
    fix: str = ""            # name of an automatic fix ("" = none)
    data: dict = field(default_factory=dict)


# Compiled Witcher 3 bundle containers: every packed mod ships a file with one of these names, so sharing one says
# nothing about a real conflict (the contents differ). Real conflicts are scripts, strings, speech, csv and xml.
CONTAINER_NOISE = re.compile(r"^(?:metadata\.store|blob\d*\.bundle)$", re.I)


def is_container_noise(path: str) -> bool:
    return bool(CONTAINER_NOISE.match(path.rsplit("/", 1)[-1]))


def _file_keys(m: InstalledMod, mp: str, n: int) -> set[str]:
    keys = set()
    for f in m.files:
        if is_container_noise(f):
            continue
        parts = f.split("/")
        if mp and f.startswith(mp + "/") and len(parts) > n + 1:
            k = "/".join(parts[n + 1:])              # path inside the mod folder
        elif mp and f.startswith(mp + "/") and len(parts) == n + 1:
            k = ORDER_PREFIX.sub("", parts[n])       # loose file in the mods folder
        else:
            k = f                                    # game-root file or loose file
        keys.add(k.lower())
    return keys


def conflicts(manager: ModManager, game: GameProfile) -> dict[str, list[str]]:
    """Files / scripts shipped by more than one enabled mod -> {key: [mod names in load order]}."""
    mp = game.mod_path.strip("/")
    n = len(mp.split("/")) if mp else 0
    seen: dict[str, list[str]] = {}
    for m in manager.list(game):
        if not m.enabled:
            continue
        for k in _file_keys(m, mp, n):
            seen.setdefault(k, []).append(m.name)
    return {k: v for k, v in seen.items() if len(v) > 1}


def conflict_index(manager: ModManager, game: GameProfile) -> dict[str, dict]:
    """Per mod key: {"files": n shared files, "with": [other mod names], "wins": n, "loses": n}.

    Used by the Load Order tab to flag the mods that take part in conflicts. Which side wins depends on the
    game's load order mode: .pak mods load later = wins, Witcher 3 priorities: higher in the list = wins.
    """
    mp = game.mod_path.strip("/")
    n = len(mp.split("/")) if mp else 0
    mods = [m for m in manager.list(game) if m.enabled]
    owners: dict[str, list[int]] = {}
    for i, m in enumerate(mods):
        for k in _file_keys(m, mp, n):
            owners.setdefault(k, []).append(i)
    first_wins = game.load_order == "witcher3"
    out: dict[str, dict] = {}
    for idxs in owners.values():
        if len(idxs) < 2:
            continue
        winner = idxs[0] if first_wins else idxs[-1]
        for i in idxs:
            e = out.setdefault(mods[i].key, {"files": 0, "with": [], "wins": 0, "loses": 0})
            e["files"] += 1
            e["wins" if i == winner else "loses"] += 1
            for j in idxs:
                if j != i and mods[j].name not in e["with"]:
                    e["with"].append(mods[j].name)
    return out


def _writable_problems(path: str, limit: int = 200) -> list[str]:
    bad = []
    for r, dirs, files in os.walk(path):
        for name in dirs + files:
            p = os.path.join(r, name)
            if not os.path.islink(p) and not os.access(p, os.W_OK):
                bad.append(p)
                if len(bad) >= limit:
                    return bad
    return bad


def _nested_dir(md: str, game: GameProfile) -> str | None:
    last = game.mod_path.strip("/").split("/")[-1]
    nested = os.path.join(md, last)
    return nested if os.path.isdir(nested) and not os.path.islink(nested) else None


def scan(manager: ModManager, game: GameProfile) -> list[Issue]:
    issues: list[Issue] = []
    extra = manager.settings.extra_library_paths
    root = game.game_dir(extra)
    if not root:
        issues.append(Issue("no_game", "error", "Game folder not found",
                            "Install the game in Steam, check the AppID or set the path in the game profile."))
        return issues
    md = os.path.join(root, *game.mod_path.strip("/").split("/"))
    layout.reconcile_tracked(manager, game, root)        # tracked paths follow files that were flattened / renamed
    mods = manager.list(game)
    if manager.is_vanilla(game):
        issues.append(Issue("vanilla", "info", "Vanilla mode is active",
                            "All mods are temporarily disabled.", fix="restore_vanilla"))
    if not os.path.isdir(md):
        issues.append(Issue("mods_dir", "warn", "Mods folder missing",
                            md, fix="make_mods_dir", data={"path": md}))
    else:
        problems = layout.find_problems(game, root)
        nested = _nested_dir(md, game) if not layout.applies(game) else None
        if problems:
            issues.append(Issue("nested", "warn", f"Nested or wrapped mod folders ({len(problems)})",
                                "\n".join(problems[:3]) + "\nThe game will not load mods in these places.",
                                fix="flatten", data={"path": md, "root": root}))
        elif nested:
            issues.append(Issue("nested", "warn", "Nested mods folder",
                                f"{nested}\nFiles inside it will not be loaded by the game.", fix="flatten",
                                data={"path": nested}))
        badmods = layout.mod_dir_problems(game, root)
        if badmods:
            lines = [f"{os.path.basename(p)}: " + ("empty stub - no content/ or scripts/ inside" if k == "stub" else
                                                    "content/ or scripts/ is buried deeper than the mod's root")
                     for p, k in badmods]
            issues.append(Issue("badmods", "error", f"Malformed mod folders ({len(badmods)})",
                                "\n".join(lines[:4]) + ("\n..." if len(lines) > 4 else "") +
                                "\nThe game reports \"Mod Verification: some of your mods failed to load\".",
                                fix="flatten", data={"path": md, "root": root}))
        bad = _writable_problems(md)
        if bad:
            issues.append(Issue("perm", "warn", f"Missing write permission ({len(bad)} files/folders)",
                                "\n".join(bad[:3]), fix="chmod", data={"path": md}))
        empties = [r for r, d, f in os.walk(md) if r != md and not d and not f]
        if empties:
            issues.append(Issue("empty", "info", f"Empty folders in the mods folder ({len(empties)})",
                                "\n".join(empties[:3]), fix="rm_empty", data={"path": md}))
    # enabled mods whose files vanished / disabled mods whose files linger
    owners_enabled = {f for m in mods if m.enabled for f in m.files}
    for m in mods:
        if m.enabled:
            missing = [f for f in m.files if not os.path.isfile(os.path.join(root, *f.split("/")))]
            if missing:
                staged = os.path.isdir(manager.staging_dir(game, m.key))
                issues.append(Issue(f"missing:{m.key}", "error", f"{m.name}: {len(missing)} file(s) missing from the game",
                                    missing[0], fix="redeploy" if staged else "",
                                    data={"key": m.key}))
        else:
            stale = [f for f in m.files if f not in owners_enabled
                     and os.path.isfile(os.path.join(root, *f.split("/")))]
            if stale and os.path.isdir(manager.staging_dir(game, m.key)):
                issues.append(Issue(f"stale:{m.key}", "warn", f"{m.name}: disabled but its files are still in the game",
                                    stale[0], fix="remove_stale", data={"key": m.key, "files": stale}))
    # hand-installed
    unmanaged = _count_unmanaged(manager, game, root, md, mods)
    if unmanaged:
        issues.append(Issue("unmanaged", "info", f"Unmanaged mods in the game folder ({unmanaged})",
                            "Add them to the manager so you can enable and disable them.", fix="adopt"))
    # conflicts
    if manager.orderable(game):
        issues += _rule_issues(manager, game, mods)
        return issues
    cf = conflicts(manager, game)
    if cf:
        by_pair: dict[tuple, int] = {}
        for names in cf.values():
            by_pair[tuple(names)] = by_pair.get(tuple(names), 0) + 1
        for names, count in sorted(by_pair.items(), key=lambda kv: -kv[1])[:12]:
            example = next(k for k, v in cf.items() if tuple(v) == names)
            issues.append(Issue("conflict:" + "|".join(names), "warn",
                                f"Conflict: {' <-> '.join(names)}", f"{count} shared file(s), e.g. {example}\n"
                                "The mod that loads later wins - see the Load Order tab.", data={"mods": list(names)}))
    return issues


def _rule_issues(manager: ModManager, game: GameProfile, mods) -> list[Issue]:
    """Vortex-style: only mod pairs that share files and have no (applied) Load After / Load Before rule, plus rule cycles."""
    from . import rules
    out: list[Issue] = []
    by = {m.key: m for m in mods}
    rl = rules.rules_of(manager, game)
    for cyc in rules.find_cycles(rl):
        names = [by[k].name for k in cyc if k in by]
        out.append(Issue("cycle:" + "|".join(cyc), "error", "Cyclic rules: " + " -> ".join(names + names[:1]),
                         "These Load After / Load Before rules contradict each other, so no order can satisfy them.",
                         fix="break_cycle", data={"keys": cyc}))
    pairs = rules.shared_pairs(manager, game)
    state = rules.pair_state(manager, game, pairs, rl)
    shown = 0
    for (a, b), st in sorted(state.items(), key=lambda kv: -pairs[kv[0]]["files"]):
        if st != "unresolved" or shown >= 60:
            continue
        shown += 1
        ma, mb = by[a], by[b]
        rel = rules.rule_between(rl, a, b)
        note = "A rule exists but the Load Order does not follow it - Fix all re-sorts it." if rel else \
            "No Load After / Load Before rule yet - press Suggest or Fix all."
        out.append(Issue(f"conflict:{a}|{b}", "warn", f"Conflict: {ma.name} <-> {mb.name}",
                         f"{pairs[(a, b)]['files']} shared file(s), e.g. {pairs[(a, b)]['example']}\n{note}",
                         data={"mods": [ma.name, mb.name], "keys": [a, b]}))
    return out


def _count_unmanaged(manager, game, root, md, mods) -> int:
    """Same rule as ModManager.scan_unmanaged, so the issue never promises mods that "Add" cannot adopt."""
    if not os.path.isdir(md):
        return 0
    return len(manager._unmanaged_units(game, mods)[1])


def adopt_reason(manager: ModManager, game: GameProfile) -> str:
    """Why the 'Unmanaged mods' fix found nothing to add (shown instead of a bare "Added 0 mod(s)")."""
    root = game.game_dir(manager.settings.extra_library_paths)
    if not root:
        return "the game folder was not found."
    md = os.path.join(root, *game.mod_path.strip("/").split("/"))
    if game.shared_mod_dir:
        return "this game's mods folder also holds base-game files, so nothing is adopted automatically."
    if game.layout_guess:
        return "this game's mods folder is only a guess, so its files are not adopted automatically."
    if not os.path.isdir(md):
        return "the mods folder does not exist yet."
    tracked = len(manager.list(game))
    return (f"no eligible unmanaged mods found - everything in the mods folder is already tracked ({tracked} mod(s)) "
            "or is not a mod file.")


def requirement_issues(manager: ModManager, game: GameProfile, reqs: dict[int, list[dict]],
                       game_id: int | None) -> list[Issue]:
    """Missing Nexus requirements: required mods that are not installed (by Nexus mod id)."""
    mods = manager.list(game)
    have = {m.mod_id for m in mods if m.mod_id}
    names = {m.mod_id: m.name for m in mods if m.mod_id}
    out = []
    for mod_id, rl in reqs.items():
        for r in rl:
            if r["external"] or not r["mod_id"] or (game_id and r.get("game_id") not in (None, game_id)):
                continue
            if r["mod_id"] in have:
                continue
            out.append(Issue(f"req:{mod_id}:{r['mod_id']}", "warn",
                             f"{names.get(mod_id, mod_id)} requires: {r['name'] or r['mod_id']}",
                             (r["notes"] + "\n" if r["notes"] else "") + "Not installed (press A to open its page).",
                             data={"url": r["url"], "mod_id": r["mod_id"]}))
    return out


# ------------------------------------------------------------------- fixes
def apply_fix(manager: ModManager, game: GameProfile, issue: Issue) -> str:
    fx, d = issue.fix, issue.data
    if fx == "make_mods_dir":
        os.makedirs(d["path"], exist_ok=True)
        return "Mods folder created"
    if fx == "flatten":
        if d.get("root") or layout.applies(game):
            root = d.get("root") or manager._game_root(game)
            rep = layout.normalize_layout(game, root)
            n = layout.reconcile_tracked(manager, game, root)
            msg = layout.describe(rep)
            return msg + (f"; {n} tracked file path(s) updated" if n else "")
        nested = d["path"]
        parent = os.path.dirname(nested)
        rep = {"moved": 0, "dupes": 0, "kept": 0, "cleaned": 0, "steps": []}
        for name in os.listdir(nested):
            layout.merge(os.path.join(nested, name), os.path.join(parent, name), rep)
        try:
            os.rmdir(nested)
            rep["cleaned"] += 1
        except OSError:
            pass
        manager.scan_unmanaged(game)
        return layout.describe(rep)
    if fx == "chmod":
        n = 0
        for r, dirs, files in os.walk(d["path"]):
            for name in dirs + files:
                p = os.path.join(r, name)
                if os.path.islink(p):
                    continue
                try:
                    mode = os.stat(p).st_mode
                    want = mode | stat.S_IRUSR | stat.S_IWUSR | (stat.S_IXUSR if os.path.isdir(p) else 0)
                    if want != mode:
                        os.chmod(p, want)
                        n += 1
                except OSError:
                    pass
        return f"Poprawiono uprawnienia ({n})"
    if fx == "rm_empty":
        n = 0
        for r, dirs, files in sorted(os.walk(d["path"]), key=lambda t: -len(t[0])):
            if r != d["path"] and not os.listdir(r):
                os.rmdir(r)
                n += 1
        return f"Removed empty folders ({n})"
    if fx == "redeploy":
        mod = manager.get(game, d["key"])
        if mod:
            with manager.lock:
                mods = manager.list(game)
                for m in mods:
                    if m.key == d["key"]:
                        m.enabled = False
                manager._save(game, mods)
                manager.enable(game, d["key"])
        return "Mod files restored to the game"
    if fx == "remove_stale":
        root = manager._game_root(game)
        mp = os.path.join(root, *game.mod_path.strip("/").split("/"))
        for f in d["files"]:
            try:
                os.unlink(os.path.join(root, *f.split("/")))
            except OSError:
                pass
            _prune_empty_dirs(os.path.dirname(os.path.join(root, *f.split("/"))),
                              {os.path.realpath(mp), os.path.realpath(root)})
        return "Removed leftover files of the disabled mod"
    if fx == "break_cycle":
        from . import rules
        n = rules.break_cycles(manager, game)
        rules.apply_rules(manager, game)
        return f"Removed {n} rule(s) that formed a loop"
    if fx == "adopt":
        n = len(manager.scan_unmanaged(game))
        return f"Added {n} mod(s)" if n else "Added 0 mods: " + adopt_reason(manager, game)
    if fx == "restore_vanilla":
        return f"Restored {manager.restore_mods(game)} mod(s)"
    return ""


def manual_issues(issues: list[Issue]) -> list[Issue]:
    """Issues Fix all cannot repair on its own (conflicts, missing requirements, ...)."""
    return [i for i in issues if not i.fix and i.severity in ("error", "warn")]


def describe_manual(issues: list[Issue]) -> str:
    """One sentence about what still needs the user's attention after (or instead of) Fix all."""
    rest = manual_issues(issues)
    if not rest:
        return ""
    nconf = sum(1 for i in rest if i.id.startswith("conflict:"))
    nreq = sum(1 for i in rest if i.id.startswith("req:"))
    other = len(rest) - nconf - nreq
    bits = []
    if nconf:
        bits.append(f"{nconf} file conflict(s) - mark them in Load Order and move or disable a mod")
    if nreq:
        bits.append(f"{nreq} missing requirement(s) - open each one and install it")
    if other:
        bits.append(f"{other} other problem(s) that need a manual look")
    return "Needs your attention: " + "; ".join(bits) + "."


def fix_all(manager: ModManager, game: GameProfile, issues: list[Issue]) -> list[str]:
    out = []
    done_flatten = False
    for i in issues:
        if i.fix == "flatten":                                # "nested" and "badmods" share one repair: run it once
            if done_flatten:
                continue
            done_flatten = True
        if i.fix:
            try:
                out.append(apply_fix(manager, game, i))
            except Exception as e:  # noqa: BLE001
                log.error("Fix %s failed: %s", i.fix, e)
                out.append(f"{i.fix}: {e}")
    return out
