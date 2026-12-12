"""FOMOD installers and multi-variant archives.

Both produce a *selection* object with ``apply(dest) -> list[str]`` that copies the chosen
files into ``dest`` (laid out like a normal mod archive) and returns the chosen option names.
"""
from __future__ import annotations

import os
import re
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

DOC_EXT = (".txt", ".md", ".url", ".html", ".htm", ".pdf", ".jpg", ".jpeg", ".png", ".webp",
           ".gif", ".bmp", ".nfo", ".rtf", ".doc", ".docx")
IMG_EXT = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp")
NON_VARIANT_DIRS = {"readme", "readmes", "docs", "doc", "documentation", "screenshots", "images",
                    "preview", "previews", "extras", "licenses", "license", "fomod"}


# ----------------------------------------------------------------------- helpers
def find_ci(base: str, rel: str) -> str | None:
    """Resolve a (possibly differently-cased, backslash-separated) relative path under base."""
    cur = base
    for part in [p for p in re.split(r"[\\/]+", rel) if p and p != "."]:
        try:
            names = os.listdir(cur)
        except OSError:
            return None
        if part in names:
            cur = os.path.join(cur, part)
            continue
        low = {n.lower(): n for n in names}
        if part.lower() not in low:
            return None
        cur = os.path.join(cur, low[part.lower()])
    return cur


def _safe_rel(rel: str) -> str:
    parts = [p for p in re.split(r"[\\/]+", rel) if p and p != "."]
    if any(p == ".." for p in parts):
        return ""
    return "/".join(parts)


def _copy_into(src: str, dst: str) -> None:
    if os.path.isdir(src):
        for r, _d, files in os.walk(src):
            rel = os.path.relpath(r, src)
            out = dst if rel == "." else os.path.join(dst, rel)
            os.makedirs(out, exist_ok=True)
            for f in files:
                shutil.copy2(os.path.join(r, f), os.path.join(out, f))
    else:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)


# ------------------------------------------------------------------ FOMOD model
@dataclass
class Dep:
    op: str = "And"
    flags: list = field(default_factory=list)      # [(flag, value)]
    files: list = field(default_factory=list)      # [(path, state)]
    subs: list = field(default_factory=list)

    def eval(self, flags: dict, exists) -> bool:
        results = [flags.get(f, "") == v for f, v in self.flags]
        for path, state in self.files:
            present = exists(path)
            results.append(present if state.lower() == "active" else not present)
        results += [d.eval(flags, exists) for d in self.subs]
        if not results:
            return True
        return any(results) if self.op.lower() == "or" else all(results)


@dataclass
class FileOp:
    source: str
    dest: str | None
    priority: int = 0
    folder: bool = False


@dataclass
class Plugin:
    name: str
    description: str = ""
    image: str = ""
    flags: dict = field(default_factory=dict)
    files: list = field(default_factory=list)
    default_type: str = "Optional"
    patterns: list = field(default_factory=list)   # [(Dep, type)]

    def type_for(self, flags: dict, exists) -> str:
        for dep, typ in self.patterns:
            if dep.eval(flags, exists):
                return typ
        return self.default_type


@dataclass
class Group:
    name: str
    gtype: str
    plugins: list


@dataclass
class Step:
    name: str
    visible: Dep | None
    groups: list


@dataclass
class FomodConfig:
    name: str
    image: str
    required: list
    steps: list
    conditional: list      # [(Dep, [FileOp])]


def _strip_ns(root: ET.Element) -> None:
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]


def _decode(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    if len(raw) > 3 and raw[1:2] == b"\x00" and raw[0:1] != b"\x00":
        return raw.decode("utf-16-le", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _parse_dep(el: ET.Element | None) -> Dep | None:
    if el is None:
        return None
    d = Dep(op=el.get("operator") or "And")
    for c in el:
        if c.tag == "flagDependency":
            d.flags.append((c.get("flag") or "", c.get("value") or ""))
        elif c.tag == "fileDependency":
            d.files.append((c.get("file") or "", c.get("state") or "Active"))
        elif c.tag == "dependencies":
            sub = _parse_dep(c)
            if sub:
                d.subs.append(sub)
    return d


def _parse_files(el: ET.Element | None) -> list[FileOp]:
    ops = []
    if el is None:
        return ops
    for c in el:
        if c.tag in ("file", "folder"):
            src = c.get("source") or ""
            try:
                pri = int(c.get("priority") or 0)
            except ValueError:
                pri = 0
            ops.append(FileOp(src, c.get("destination"), pri, c.tag == "folder"))   # dest None = same as source
    return ops


def _parse_plugin(el: ET.Element) -> Plugin:
    p = Plugin(name=el.get("name") or "?")
    p.description = (el.findtext("description") or "").strip()
    img = el.find("image")
    p.image = img.get("path") if img is not None and img.get("path") else ""
    for f in el.findall("./conditionFlags/flag"):
        p.flags[f.get("name") or ""] = (f.text or "").strip()
    p.files = _parse_files(el.find("files"))
    td = el.find("typeDescriptor")
    if td is not None:
        t = td.find("type")
        if t is not None:
            p.default_type = t.get("name") or "Optional"
        dt = td.find("dependencyType")
        if dt is not None:
            dflt = dt.find("defaultType")
            if dflt is not None:
                p.default_type = dflt.get("name") or p.default_type
            for pat in dt.findall("./patterns/pattern"):
                dep = _parse_dep(pat.find("dependencies"))
                typ = pat.find("type")
                if dep is not None and typ is not None:
                    p.patterns.append((dep, typ.get("name") or "Optional"))
    return p


def find_fomod_config(files: list[str]) -> str | None:
    """Archive-relative path of fomod/ModuleConfig.xml (case-insensitive, up to 2 wrapper levels)."""
    for f in files:
        parts = f.split("/")
        if len(parts) >= 2 and parts[-1].lower() == "moduleconfig.xml" and parts[-2].lower() == "fomod" \
                and len(parts) <= 4:
            return f
    return None


def parse_fomod(root_dir: str, cfg_rel: str) -> FomodConfig:
    with open(os.path.join(root_dir, *cfg_rel.split("/")), "rb") as fh:
        text = _decode(fh.read())
    text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text.lstrip("﻿"))
    tree = ET.fromstring(text)
    _strip_ns(tree)
    name = (tree.findtext("moduleName") or "").strip()
    img = tree.find("moduleImage")
    cfg = FomodConfig(name=name, image=(img.get("path") if img is not None else "") or "",
                      required=_parse_files(tree.find("requiredInstallFiles")), steps=[], conditional=[])
    steps_el = tree.find("installSteps")
    if steps_el is not None:
        steps = []
        for st in steps_el.findall("installStep"):
            groups = []
            gs = st.find("optionalFileGroups")
            if gs is not None:
                gorder = gs.get("order") or "Ascending"
                for g in gs.findall("group"):
                    pl = g.find("plugins")
                    plugins = [_parse_plugin(p) for p in (pl.findall("plugin") if pl is not None else [])]
                    porder = (pl.get("order") if pl is not None else None) or "Ascending"
                    if porder == "Ascending":
                        plugins.sort(key=lambda p: p.name.lower())
                    elif porder == "Descending":
                        plugins.sort(key=lambda p: p.name.lower(), reverse=True)
                    groups.append(Group(g.get("name") or "", g.get("type") or "SelectAny", plugins))
                if gorder == "Ascending":
                    groups.sort(key=lambda g: g.name.lower())
                elif gorder == "Descending":
                    groups.sort(key=lambda g: g.name.lower(), reverse=True)
            steps.append(Step(st.get("name") or "", _parse_dep(st.find("visible")), groups))
        order = steps_el.get("order") or "Ascending"
        if order == "Ascending":
            steps.sort(key=lambda s: s.name.lower())
        elif order == "Descending":
            steps.sort(key=lambda s: s.name.lower(), reverse=True)
        cfg.steps = steps
    for pat in tree.findall("./conditionalFileInstalls/patterns/pattern"):
        dep = _parse_dep(pat.find("dependencies"))
        cfg.conditional.append((dep or Dep(), _parse_files(pat.find("files"))))
    return cfg


class FomodWizard:
    """Step-by-step state machine driven by the UI (or by `auto()` for headless installs)."""

    def __init__(self, cfg: FomodConfig, base_dir: str, game_root: str | None = None):
        self.cfg = cfg
        self.base = base_dir
        self.game_root = game_root
        self.sel: dict[int, set] = {}          # step index -> {(group, plugin)}
        self.history: list[int] = []
        self.cur = -1
        self.done = False
        self.advance()

    # -- state
    def exists(self, path: str) -> bool:
        if not self.game_root:
            return False
        return find_ci(self.game_root, path) is not None or \
            find_ci(os.path.join(self.game_root, "Data"), path) is not None

    def flags(self, upto: int | None = None) -> dict:
        flags: dict = {}
        for si in sorted(self.sel):
            if upto is not None and si >= upto:
                break
            for gi, pi in self.sel[si]:
                flags.update(self.cfg.steps[si].groups[gi].plugins[pi].flags)
        return flags

    @property
    def step(self) -> Step | None:
        return self.cfg.steps[self.cur] if 0 <= self.cur < len(self.cfg.steps) else None

    def plugin_type(self, gi: int, pi: int) -> str:
        pl = self.step.groups[gi].plugins[pi]
        return pl.type_for(self.flags(self.cur), self.exists)

    def _init_defaults(self) -> None:
        chosen: set = set()
        for gi, g in enumerate(self.step.groups):
            types = [self.plugin_type(gi, pi) for pi in range(len(g.plugins))]
            sel: list[int] = []
            if g.gtype == "SelectAll":
                sel = list(range(len(g.plugins)))
            else:
                sel = [i for i, t in enumerate(types) if t == "Required"]
                rec = [i for i, t in enumerate(types) if t == "Recommended"]
                if g.gtype in ("SelectExactlyOne", "SelectAtMostOne"):
                    sel = sel[:1] or rec[:1]
                else:
                    sel += [i for i in rec if i not in sel]
                if not sel and g.gtype in ("SelectExactlyOne", "SelectAtLeastOne"):
                    ok = [i for i, t in enumerate(types) if t != "NotUsable"]
                    sel = ok[:1]
            chosen |= {(gi, i) for i in sel}
        self.sel[self.cur] = chosen

    def advance(self) -> bool:
        """Move to the next visible step; returns False when no step is left."""
        j = self.cur + 1
        while j < len(self.cfg.steps):
            st = self.cfg.steps[j]
            if st.visible is None or st.visible.eval(self.flags(j), self.exists):
                if self.cur >= 0:
                    self.history.append(self.cur)
                self.cur = j
                if j not in self.sel:
                    self._init_defaults()
                return True
            j += 1
        if self.cur >= 0:
            self.history.append(self.cur)
        self.cur = len(self.cfg.steps)
        self.done = True
        return False

    def has_next(self) -> bool:
        j = self.cur + 1
        while j < len(self.cfg.steps):
            st = self.cfg.steps[j]
            # visibility of later steps may depend on this step's flags
            if st.visible is None or st.visible.eval(self._flags_incl_current(j), self.exists):
                return True
            j += 1
        return False

    def _flags_incl_current(self, j: int) -> dict:
        return self.flags(j)

    def back(self) -> bool:
        if not self.history:
            return False
        self.done = False
        self.cur = self.history.pop()
        return True

    # -- interaction
    def selected(self, gi: int, pi: int) -> bool:
        return (gi, pi) in self.sel.get(self.cur, set())

    def locked(self, gi: int, pi: int) -> bool:
        g = self.step.groups[gi]
        t = self.plugin_type(gi, pi)
        return g.gtype == "SelectAll" or t in ("Required", "NotUsable")

    def toggle(self, gi: int, pi: int) -> None:
        if self.locked(gi, pi):
            return
        g = self.step.groups[gi]
        cur = self.sel.setdefault(self.cur, set())
        key = (gi, pi)
        if g.gtype in ("SelectExactlyOne", "SelectAtMostOne"):
            if key in cur:
                if g.gtype == "SelectAtMostOne":
                    cur.discard(key)
                return
            for other in [k for k in cur if k[0] == gi]:
                cur.discard(other)
            cur.add(key)
        elif key in cur:
            cur.discard(key)
        else:
            cur.add(key)

    def errors(self) -> list[str]:
        out = []
        cur = self.sel.get(self.cur, set())
        for gi, g in enumerate(self.step.groups):
            n = sum(1 for k in cur if k[0] == gi)
            if g.gtype == "SelectExactlyOne" and n != 1:
                out.append(f"\"{g.name}\": choose exactly one option")
            elif g.gtype == "SelectAtLeastOne" and n < 1:
                out.append(f"\"{g.name}\": choose at least one option")
        return out

    # -- result
    def all_flags(self) -> dict:
        return self.flags(None)

    def operations(self) -> list[FileOp]:
        ops = list(self.cfg.required)
        for si in sorted(self.sel):
            for gi, pi in sorted(self.sel[si]):
                ops += self.cfg.steps[si].groups[gi].plugins[pi].files
        flags = self.all_flags()
        for dep, files in self.cfg.conditional:
            if dep.eval(flags, self.exists):
                ops += files
        return sorted(ops, key=lambda o: o.priority)   # stable: higher priority is applied last

    def option_names(self) -> list[str]:
        out = []
        for si in sorted(self.sel):
            for gi, pi in sorted(self.sel[si]):
                out.append(self.cfg.steps[si].groups[gi].plugins[pi].name)
        return out

    def auto(self) -> "FomodWizard":
        while not self.done:
            self.advance()
        return self

    def apply_choices(self, options: list) -> int:
        """Replay the FOMOD choices saved in a Nexus Collection (`choices.options` of collection.json).

        Steps and groups are matched by name, plugins by name (their index is only a fallback).
        Groups the collection does not mention keep their defaults. Returns the number of matched steps.
        """
        by_step = {str(o.get("name")): o for o in options or [] if isinstance(o, dict)}
        matched = 0
        guard = len(self.cfg.steps) + 2
        while not self.done and guard > 0:
            guard -= 1
            opt = by_step.get(self.step.name)
            if opt is not None:
                matched += 1
                groups = {str(g.get("name")): g for g in opt.get("groups", []) if isinstance(g, dict)}
                chosen: set = set()
                for gi, g in enumerate(self.step.groups):
                    spec = groups.get(g.name)
                    if spec is None:
                        chosen |= {k for k in self.sel.get(self.cur, set()) if k[0] == gi}
                        continue
                    wanted = [c for c in spec.get("choices", []) if isinstance(c, dict)]
                    names = {str(c.get("name")) for c in wanted}
                    pick = {pi for pi, pl in enumerate(g.plugins) if pl.name in names}
                    if not pick and wanted:                          # names changed: fall back to indexes
                        pick = {c["idx"] for c in wanted if isinstance(c.get("idx"), int)
                                and 0 <= c["idx"] < len(g.plugins)}
                    for pi in range(len(g.plugins)):
                        if g.gtype == "SelectAll" or self.plugin_type(gi, pi) == "Required":
                            pick.add(pi)
                    if g.gtype in ("SelectExactlyOne", "SelectAtMostOne") and len(pick) > 1:
                        pick = {sorted(pick)[0]}
                    chosen |= {(gi, pi) for pi in pick}
                self.sel[self.cur] = chosen
            self.advance()
        return matched

    def apply(self, dest: str) -> list[str]:
        # only selections of steps that were actually visited count
        visited = set(self.history) | ({self.cur} if 0 <= self.cur < len(self.cfg.steps) else set())
        self.sel = {k: v for k, v in self.sel.items() if k in visited}
        for op in self.operations():
            src = find_ci(self.base, _safe_rel(op.source))
            if not src:
                continue
            rel = _safe_rel(op.source if op.dest is None else op.dest)
            if os.path.isdir(src):
                _copy_into(src, os.path.join(dest, *rel.split("/")) if rel else dest)
            else:
                if op.dest is not None and (op.dest == "" or op.dest.endswith(("/", "\\"))):
                    rel = "/".join(p for p in (rel, os.path.basename(src)) if p)
                _copy_into(src, os.path.join(dest, *rel.split("/")))
        return self.option_names()

    def image_path(self, rel: str) -> str | None:
        return find_ci(self.base, _safe_rel(rel)) if rel else None


# ------------------------------------------------------------------ variants
@dataclass
class Variant:
    name: str
    files: list            # archive-relative paths
    size: int = 0


@dataclass
class VariantSet:
    prefix: str            # wrapper path shared by everything ("" or "Mod/")
    variants: list
    common: list           # always-installed files (archive-relative)


class VariantSelection:
    def __init__(self, tmp: str, vs: VariantSet, chosen: list[str] | None = None):
        self.tmp, self.vs = tmp, vs
        self.chosen = chosen if chosen is not None else [vs.variants[0].name]

    def toggle(self, name: str) -> None:
        if name in self.chosen:
            if len(self.chosen) > 1:
                self.chosen.remove(name)
        else:
            self.chosen.append(name)

    def apply(self, dest: str) -> list[str]:
        for f in self.vs.common:
            rel = f[len(self.vs.prefix):]
            _copy_into(os.path.join(self.tmp, *f.split("/")), os.path.join(dest, *rel.split("/")))
        for v in self.vs.variants:
            if v.name not in self.chosen:
                continue
            base = self.vs.prefix + v.name + "/"
            for f in v.files:
                rel = f[len(base):]
                _copy_into(os.path.join(self.tmp, *f.split("/")), os.path.join(dest, *rel.split("/")))
        return list(self.chosen)


def detect_variants(files: list[str], game, sizes: dict[str, int] | None = None) -> VariantSet | None:
    """Detect archives that bundle several alternative versions of a mod in sibling folders."""
    markers = {m.lower() for m in (list(game.game_root_markers) + list(game.strip_prefixes))}
    wraps = {m.lower() for m in game.wrap_markers}
    structural_top = markers | wraps | {m.lower() for m in game.mod_path.split("/")}
    files = [f for f in files if not any(p.lower() in ("__macosx", ".ds_store", "thumbs.db", "desktop.ini")
                                         for p in f.split("/"))]
    prefix = ""
    for _ in range(4):
        rel = [f[len(prefix):] for f in files if f.startswith(prefix)]
        dirs = {r.split("/")[0] for r in rel if "/" in r}
        loose = [r for r in rel if "/" not in r and not r.lower().endswith(DOC_EXT)]
        if len(dirs) == 1 and not loose and next(iter(dirs)).lower() not in structural_top:
            prefix += next(iter(dirs)) + "/"
            continue
        break
    rel_files = [f for f in files if f.startswith(prefix)]
    by_dir: dict[str, list[str]] = {}
    common: list[str] = []
    for f in rel_files:
        r = f[len(prefix):]
        if "/" not in r:
            if not r.lower().endswith(DOC_EXT):
                common.append(f)
            continue
        by_dir.setdefault(r.split("/")[0], []).append(f)
    variants = []
    for d, fl in sorted(by_dir.items(), key=lambda kv: kv[0].lower()):
        low = d.lower()
        payload = [f for f in fl if not f.lower().endswith(DOC_EXT)]
        if low in NON_VARIANT_DIRS or not payload:
            continue
        children = {f[len(prefix) + len(d) + 1:].split("/")[0].lower() for f in fl if "/" in f[len(prefix) + len(d) + 1:]}
        if low in structural_top or (children & wraps):
            common += payload                      # e.g. W3 "modFoo/content" – a mod folder, not a variant
            continue
        variants.append(Variant(d, payload, sum((sizes or {}).get(f, 0) for f in payload)))
    if len(variants) < 2:
        return None
    return VariantSet(prefix, variants, sorted(set(common)))
