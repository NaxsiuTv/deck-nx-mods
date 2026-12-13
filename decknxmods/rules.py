"""Vortex-style mod rules: pair rules ("A loads after B"), unresolved / resolved conflicts, Suggest, topological sort.

A rule is stored as ``[winner_key, loser_key]``: the winner loads after the loser, so its files overwrite the
loser's. The registry order is computed from all rules (stable topological sort); cycles are detected and can
be broken. Games without a load order mode cannot use rules (they keep "Choose Winner = disable the others").
"""
from __future__ import annotations

import re

from .games import GameProfile
from .health import _file_keys
from .modmanager import InstalledMod, ModManager

PATCH_WORDS = re.compile(r"\b(patch|fix|fixes|compat|compatible|compatibility|addon|add-on|override|hotfix)\b", re.I)


def rules_of(manager: ModManager, game: GameProfile) -> list[tuple[str, str]]:
    """Valid rules (winner, loser) - rules that point at uninstalled mods are ignored."""
    raw = manager._raw(game).get("rules", [])
    keys = {m.key for m in manager.list(game)}
    out = []
    for r in raw if isinstance(raw, list) else []:
        if isinstance(r, (list, tuple)) and len(r) == 2 and r[0] in keys and r[1] in keys and r[0] != r[1]:
            t = (r[0], r[1])
            if t not in out:
                out.append(t)
    return out


def _store(manager: ModManager, game: GameProfile, rules: list[tuple[str, str]]) -> None:
    import os
    from . import config
    path = manager._registry_path(game)
    with manager.lock:
        data = dict(manager._raw(game))
        data["rules"] = [list(r) for r in rules]
        manager._cache.pop(path, None)
        config.atomic_write_json(path, data)


def rule_between(rules, a: str, b: str) -> str:
    """'after' if a loads after b, 'before' if a loads before b, '' if no rule."""
    if (a, b) in rules:
        return "after"
    if (b, a) in rules:
        return "before"
    return ""


def find_path(rules, src: str, dst: str) -> list[str] | None:
    """Path src -> ... -> dst following 'loads before' edges (loser -> winner)."""
    nxt: dict[str, list[str]] = {}
    for w, l in rules:
        nxt.setdefault(l, []).append(w)
    stack, seen = [(src, [src])], {src}
    while stack:
        n, path = stack.pop()
        if n == dst:
            return path
        for m in nxt.get(n, []):
            if m not in seen:
                seen.add(m)
                stack.append((m, path + [m]))
    return None


def find_cycles(rules) -> list[list[str]]:
    """One representative cycle per strongly connected group of rules."""
    nxt: dict[str, list[str]] = {}
    for w, l in rules:
        nxt.setdefault(l, []).append(w)
    out, done = [], set()
    for start in list(nxt):
        if start in done:
            continue
        for n in nxt.get(start, []):
            p = find_path(rules, n, start)
            if p:
                cyc = [start] + p[:-1] if p[-1] == start else [start] + p
                if not any(set(cyc) & set(c) for c in out):
                    out.append(cyc)
                done.update(cyc)
                break
    return out


def would_cycle(rules, winner: str, loser: str) -> list[str] | None:
    """Adding 'winner loads after loser' closes a loop if loser already (indirectly) loads after winner."""
    return find_path(rules, winner, loser)


def set_rule(manager: ModManager, game: GameProfile, a: str, b: str, relation: str) -> list[str] | None:
    """relation: 'after' (a loads after b), 'before' (a loads before b) or 'none'.

    Returns the cycle (list of mod keys) if the rule would create one - nothing is changed then."""
    rules = [r for r in rules_of(manager, game) if set(r) != {a, b}]
    if relation != "none":
        w, l = (a, b) if relation == "after" else (b, a)
        cyc = would_cycle(rules, w, l)
        if cyc:
            return cyc
        rules.append((w, l))
    _store(manager, game, rules)
    return None


def reverse_conflicting(manager: ModManager, game: GameProfile, a: str, b: str, relation: str) -> None:
    """Make the new rule win over a cycle: the existing rule that closes the loop is reversed (or dropped)."""
    w, l = (a, b) if relation == "after" else (b, a)
    rules = [r for r in rules_of(manager, game) if set(r) != {a, b}]
    path = find_path(rules, w, l) or []
    if len(path) >= 2:
        # path edges are loser -> winner steps: path[i] loads before path[i+1]; the rule is (path[i+1], path[i])
        x, y = path[-2], path[-1]
        rules = [r for r in rules if r != (y, x)]
        if not find_path(rules + [(w, l)], x, y):
            rules.append((x, y))                       # reversed: y now loads before x
    rules.append((w, l))
    _store(manager, game, rules)


def break_cycles(manager: ModManager, game: GameProfile) -> int:
    rules = rules_of(manager, game)
    n = 0
    for cyc in find_cycles(rules):
        # drop the last rule of the loop
        last = (cyc[0], cyc[-1])
        if last in rules:
            rules.remove(last)
        elif (cyc[-1], cyc[0]) in rules:
            rules.remove((cyc[-1], cyc[0]))
        n += 1
    if n:
        _store(manager, game, rules)
    return n


# ------------------------------------------------------------ ordering
def sequence_order(keys: list[str], rules, witcher: bool) -> tuple[list[str], list[list[str]]]:
    """Stable topological sort. `keys` is the current registry order; returns (new order, cycles).

    Load sequence = loser first, winner last. For .pak order the registry order IS the load sequence; for
    Witcher 3 (higher in the list = higher priority) the list is the reverse of the load sequence."""
    seq = list(reversed(keys)) if witcher else list(keys)
    pos = {k: i for i, k in enumerate(seq)}
    live = [(w, l) for w, l in rules if w in pos and l in pos]
    indeg = {k: 0 for k in seq}
    nxt: dict[str, list[str]] = {k: [] for k in seq}
    for w, l in live:
        nxt[l].append(w)
        indeg[w] += 1
    ready = sorted([k for k in seq if indeg[k] == 0], key=pos.get)
    out: list[str] = []
    while ready:
        k = ready.pop(0)
        out.append(k)
        for m in nxt[k]:
            indeg[m] -= 1
            if indeg[m] == 0:
                ready.append(m)
        ready.sort(key=pos.get)
    cycles = find_cycles(live) if len(out) < len(seq) else []
    if len(out) < len(seq):                             # cyclic leftovers keep their relative place
        out += [k for k in seq if k not in set(out)]
    return (list(reversed(out)) if witcher else out), cycles


def apply_rules(manager: ModManager, game: GameProfile) -> tuple[int, list[list[str]]]:
    """Re-sort the registry order from all rules. Returns (how many mods moved, cycles found)."""
    with manager.lock:
        mods = manager.list(game)
        keys = [m.key for m in mods]
        new, cycles = sequence_order(keys, rules_of(manager, game), game.load_order == "witcher3")
        if new == keys:
            return 0, cycles
        by = {m.key: m for m in mods}
        with manager.transaction(game):                   # a failure rolls the registry and the files back
            manager._save(game, [by[k] for k in new])
            manager.apply_order(game)
        return sum(1 for a, b in zip(keys, new) if a != b), cycles


# --------------------------------------------------------- conflicts
def shared_pairs(manager: ModManager, game: GameProfile) -> dict[tuple[str, str], dict]:
    """Every pair of enabled mods that ship at least one identical file: {(keyA, keyB): {"files": n, "example": f}}."""
    mp = game.mod_path.strip("/")
    n = len(mp.split("/")) if mp else 0
    owners: dict[str, list[str]] = {}
    for m in manager.list(game):
        if m.enabled:
            for k in _file_keys(m, mp, n):
                owners.setdefault(k, []).append(m.key)
    pairs: dict[tuple[str, str], dict] = {}
    for f, ks in owners.items():
        for i in range(len(ks)):
            for j in range(i + 1, len(ks)):
                e = pairs.setdefault((ks[i], ks[j]), {"files": 0, "example": f})
                e["files"] += 1
    return pairs


def pair_state(manager: ModManager, game: GameProfile, pairs=None, rules=None) -> dict[tuple[str, str], str]:
    """'resolved' (rule exists and the order agrees) or 'unresolved' for every conflicting pair."""
    pairs = pairs if pairs is not None else shared_pairs(manager, game)
    rules = rules if rules is not None else rules_of(manager, game)
    idx = {m.key: i for i, m in enumerate(manager.list(game))}
    witcher = game.load_order == "witcher3"
    out = {}
    for (a, b) in pairs:
        rel = rule_between(rules, a, b)
        ok = False
        if rel:
            w, l = (a, b) if rel == "after" else (b, a)
            ok = idx[w] < idx[l] if witcher else idx[w] > idx[l]
        out[(a, b)] = "resolved" if ok else "unresolved"
    return out


def mod_status(manager: ModManager, game: GameProfile) -> dict[str, dict]:
    """Per mod key: {"unresolved": [keys], "resolved": [keys]} - drives the lightning icons."""
    out: dict[str, dict] = {}
    for (a, b), st in pair_state(manager, game).items():
        for x, y in ((a, b), (b, a)):
            out.setdefault(x, {"unresolved": [], "resolved": []})[st].append(y)
    return out


# ---------------------------------------------------------- suggest
def suggest(a: InstalledMod, b: InstalledMod, requires: dict | None = None) -> tuple[str, str, str]:
    """Vortex-like suggestion for one conflicting pair -> (winner key, loser key, reason).

    1. one mod requires the other (Nexus requirements) or looks like a patch / fix / compat / addon ->
       it loads after the other one;
    2. otherwise the newer / later installed mod loads after (newer overwrites older)."""
    requires = requires or {}
    for x, y in ((a, b), (b, a)):
        if x.mod_id and y.mod_id and y.mod_id in requires.get(x.mod_id, ()):
            return x.key, y.key, f"{x.name} requires {y.name}"
    pa, pb = bool(PATCH_WORDS.search(a.name)), bool(PATCH_WORDS.search(b.name))
    if pa != pb:
        x, y = (a, b) if pa else (b, a)
        return x.key, y.key, f"{x.name} looks like a patch for {y.name}"
    if a.installed_at != b.installed_at:
        x, y = (a, b) if a.installed_at > b.installed_at else (b, a)
        return x.key, y.key, f"{x.name} is newer"
    x, y = sorted((a, b), key=lambda m: m.key)
    return y.key, x.key, "same age"


def unresolved_suggestions(manager: ModManager, game: GameProfile, requires: dict | None = None) -> list[dict]:
    pairs = shared_pairs(manager, game)
    state = pair_state(manager, game, pairs)
    by = {m.key: m for m in manager.list(game)}
    out = []
    for (a, b), st in state.items():
        if st != "unresolved":
            continue
        w, l, why = suggest(by[a], by[b], requires)
        out.append({"a": a, "b": b, "winner": w, "loser": l, "reason": why, "files": pairs[(a, b)]["files"],
                    "example": pairs[(a, b)]["example"],
                    "text": f"Suggested: {by[w].name} loads after {by[l].name}"})
    return out


def apply_suggestions(manager: ModManager, game: GameProfile, sugs: list[dict]) -> dict:
    """Store the suggested rules (skipping any that would form a cycle), re-sort, report what happened."""
    rules = rules_of(manager, game)
    applied, skipped = 0, []
    for s in sugs:
        rules = [r for r in rules if set(r) != {s["winner"], s["loser"]}]
        if would_cycle(rules, s["winner"], s["loser"]):
            skipped.append(s)
            continue
        rules.append((s["winner"], s["loser"]))
        applied += 1
    _store(manager, game, rules)
    moved, cycles = apply_rules(manager, game)
    left = len([1 for st in pair_state(manager, game).values() if st == "unresolved"])
    return {"applied": applied, "skipped": len(skipped), "moved": moved, "cycles": cycles, "left": left}
