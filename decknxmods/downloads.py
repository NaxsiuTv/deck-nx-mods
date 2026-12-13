"""Background download + install queue (parallel downloads, unpack-ahead, bandwidth limit, disk safety)."""
from __future__ import annotations

import itertools
import os
import queue
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse

from . import history, log
from .games import GameProfile
from .modmanager import InstallCancelled, ModManager
from .nexus import NexusClient, NexusError, human_size

_ids = itertools.count(1)
GIB = 1024 ** 3
MAX_WORKERS = 4


class DiskSafetyError(NexusError):
    pass


def free_bytes(path: str) -> int:
    while path and not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return shutil.disk_usage(path or "/").free


def ensure_space(path: str, need: int, min_free_gb: int, what: str = "") -> None:
    """Disk Safety: refuse work that would leave less than `min_free_gb` free."""
    if min_free_gb <= 0 and need <= 0:
        return
    free = free_bytes(path)
    if free - need < min_free_gb * GIB:
        raise DiskSafetyError(
            f"Disk Safety: not enough free space{(' (' + what + ')') if what else ''} - free "
            f"{human_size(free)}, need {human_size(need)} + {min_free_gb} GB reserve.")


class RateLimiter:
    """Shared bandwidth limiter (token bucket without bursts) across all download threads."""

    def __init__(self, get_rate_bytes):
        self.get_rate = get_rate_bytes
        self.lock = threading.Lock()
        self.next = 0.0

    def consume(self, n: int) -> None:
        rate = self.get_rate()
        if rate <= 0:
            return
        with self.lock:
            now = time.monotonic()
            start = max(self.next, now)
            self.next = start + n / rate
            wait = start - now
        if wait > 0:
            time.sleep(wait)


@dataclass
class Task:
    game: GameProfile
    name: str
    mod_id: int = 0
    file_id: int = 0
    file_name: str = ""
    version: str = ""
    thumbnail: str = ""
    nxm_key: str | None = None
    nxm_expires: str | None = None
    local_path: str = ""                 # install an already-downloaded archive
    size: int = 0                        # expected archive size (Disk Safety)
    replace_keys: tuple = ()
    collection: str = ""                 # slug of the Nexus Collection this file belongs to
    unattended: bool = False             # never stop to ask for variants (collection installs)
    fomod_choices: list | None = None    # saved FOMOD options from the collection manifest
    id: int = field(default_factory=lambda: next(_ids))
    state: str = "queued"                # queued, downloading, waiting, installing, choose, done, error, cancelled
    status: str = "Queued"
    done_bytes: int = 0
    total_bytes: int = 0
    error: str = ""
    finished_at: float = 0.0
    path: str = ""
    cancel: threading.Event = field(default_factory=threading.Event)
    prepared: object = None
    choice: object = None
    choice_event: threading.Event = field(default_factory=threading.Event)

    @property
    def progress(self) -> float:
        if self.state == "done":
            return 1.0
        if self.total_bytes:
            return min(1.0, self.done_bytes / self.total_bytes)
        return 0.0

    @property
    def active(self) -> bool:
        return self.state in ("queued", "downloading", "waiting", "installing", "choose")


class DownloadManager:
    def __init__(self, client_getter, manager: ModManager, settings, on_event=None):
        self._client = client_getter
        self.manager = manager
        self.settings = settings
        self.on_event = on_event or (lambda kind, task: None)
        self.tasks: list[Task] = []
        self._q: "queue.Queue[Task]" = queue.Queue()
        self._install_q: "queue.Queue[Task]" = queue.Queue()
        self._install_lock = threading.Lock()
        self._cv = threading.Condition()
        self._downloading = 0
        self.limiter = RateLimiter(lambda: self.settings.bandwidth_kb * 1024)
        for i in range(MAX_WORKERS):
            threading.Thread(target=self._worker, name=f"dl-{i}", daemon=True).start()
        threading.Thread(target=self._install_worker, name="installer", daemon=True).start()

    # ------------------------------------------------------------------ api
    def submit(self, task: Task) -> Task:
        self.tasks.append(task)
        log.info("Queued task %s (%s, mod %s file %s)", task.name, task.game.id, task.mod_id, task.file_id)
        self._q.put(task)
        return task

    def active_count(self) -> int:
        return sum(1 for t in self.tasks if t.active)

    def finished_count(self) -> int:
        return sum(1 for t in self.tasks if not t.active)

    def clear_finished(self) -> None:
        self.tasks = [t for t in self.tasks if t.active]          # one list rebuild: instant for any size

    def prune_finished(self, max_age: float = 20.0, now: float | None = None) -> int:
        """Drop successfully finished tasks a few seconds after they are done (errors stay until cleared)."""
        now = time.time() if now is None else now
        keep = [t for t in self.tasks if not (t.state == "done" and now - t.finished_at > max_age)]
        n = len(self.tasks) - len(keep)
        if n:
            self.tasks = keep
        return n

    # --------------------------------------------------- persistence (quit / restart)
    PERSIST_FIELDS = ("name", "mod_id", "file_id", "file_name", "version", "thumbnail", "nxm_key", "nxm_expires",
                      "local_path", "size", "collection", "unattended", "fomod_choices")

    def save_queue(self, path: str) -> int:
        """Write every unfinished task so the next start can carry on. Returns how many were saved."""
        from . import config
        rows = []
        for t in self.tasks:
            if t.state in ("queued", "downloading", "waiting", "installing", "choose") and not t.cancel.is_set():
                d = {k: getattr(t, k) for k in self.PERSIST_FIELDS}
                d["game"] = t.game.id
                d["replace_keys"] = list(t.replace_keys)
                if t.state in ("waiting", "installing") and t.path and os.path.isfile(t.path):
                    d["local_path"] = t.path                    # the archive is already on disk
                rows.append(d)
        if rows or os.path.exists(path):
            config.atomic_write_json(path, {"tasks": rows})
        return len(rows)

    def restore_queue(self, path: str, games: list) -> int:
        from . import config
        data = config.read_json(path, {})
        by_id = {g.id: g for g in games}
        n = 0
        for d in (data.get("tasks") or []):
            g = by_id.get(d.get("game"))
            if not g:
                continue
            kw = {k: d[k] for k in self.PERSIST_FIELDS if k in d}
            if kw.get("local_path") and not os.path.isfile(kw["local_path"]):
                kw["local_path"] = ""
            self.submit(Task(game=g, replace_keys=tuple(d.get("replace_keys") or ()), **kw))
            n += 1
        try:
            os.unlink(path)
        except OSError:
            pass
        return n

    def wait_for_installs(self, timeout: float = 90.0) -> bool:
        """On exit: let archives that are being unpacked right now finish (never leave a half-installed mod)."""
        end = time.time() + timeout
        while time.time() < end:
            if not any(t.state == "installing" for t in self.tasks):
                return True
            time.sleep(0.25)
        return False

    def provide_choice(self, task: Task, selection) -> None:
        task.choice = selection
        task.choice_event.set()

    # -------------------------------------------------------------- workers
    def _fail(self, task: Task, e: BaseException) -> None:
        if task.cancel.is_set() or isinstance(e, InstallCancelled):
            task.state, task.status, task.error = "cancelled", "Cancelled", ""
            log.info("Task cancelled: %s", task.name)
        else:
            task.state, task.status, task.error = "error", "Error", str(e)
            log.error("Task failed: %s - %s", task.name, e)
            history.record(task.game, task.name, task.mod_id, task.file_id, task.version, "Failed",
                           task.file_name, thumbnail=task.thumbnail)
            self.on_event("error", task)
        task.finished_at = time.time()

    def _worker(self) -> None:
        while True:
            task = self._q.get()
            if task.cancel.is_set():
                task.state, task.status = "cancelled", "Cancelled"
                continue
            try:
                if not task.local_path:
                    self._acquire_slot(task)
                    try:
                        self._download(task)
                    finally:
                        self._release_slot()
                else:
                    task.path = task.local_path
                if task.cancel.is_set():
                    raise NexusError("Cancelled.")
                if self.settings.unpack_ahead:
                    task.state, task.status = "waiting", "Waiting to unpack..."
                    self._install_q.put(task)
                else:
                    self._install(task)
            except Exception as e:  # noqa: BLE001 - surface any failure to the UI
                self._fail(task, e)

    def _acquire_slot(self, task: Task) -> None:
        with self._cv:
            while (self._downloading >= max(1, min(MAX_WORKERS, self.settings.parallel_downloads))
                   or self._buffer_full()):
                if task.cancel.is_set():
                    raise NexusError("Cancelled.")
                self._cv.wait(0.5)
            self._downloading += 1

    def _buffer_full(self) -> bool:
        """Download-ahead limit: archives already downloaded but still waiting to be unpacked."""
        if not self.settings.unpack_ahead:
            return False
        waiting = sum(1 for t in self.tasks if t.state == "waiting")
        return waiting >= max(1, self.settings.download_ahead)

    def _release_slot(self) -> None:
        with self._cv:
            self._downloading -= 1
            self._cv.notify_all()

    def _install_worker(self) -> None:
        while True:
            task = self._install_q.get()
            try:
                if task.cancel.is_set():
                    raise NexusError("Cancelled.")
                self._install(task)
            except Exception as e:  # noqa: BLE001
                self._fail(task, e)

    # ----------------------------------------------------------------- steps
    def _download(self, task: Task) -> None:
        client: NexusClient = self._client()
        ensure_space(self.settings.downloads, task.size, self.settings.min_free_gb, "download")
        task.state, task.status = "downloading", "Getting download link..."
        links = client.download_links(task.game.nexus_domain, task.mod_id, task.file_id,
                                      task.nxm_key, task.nxm_expires)
        if not links:
            raise NexusError("Nexus returned no download server.")
        url = links[0].get("URI")
        fname = os.path.basename(unquote(urlparse(url).path)) or f"{task.mod_id}-{task.file_id}.zip"
        fname = re.sub(r"[^\w.\- ()+\[\]]", "_", fname)
        dest_dir = os.path.join(self.settings.downloads, task.game.id)
        os.makedirs(dest_dir, exist_ok=True)
        task.path = os.path.join(dest_dir, fname)
        task.status = "Downloading..."

        def prog(done, total):
            task.done_bytes, task.total_bytes = done, total
            if total and done == 0:
                ensure_space(self.settings.downloads, total, self.settings.min_free_gb, "download")

        client.download(url, task.path, prog, task.cancel, throttle=self.limiter.consume)
        log.info("Downloaded %s (%s)", fname, human_size(task.done_bytes))

    def _install(self, task: Task) -> None:
        with self._install_lock:
            try:
                size = os.path.getsize(task.path)
            except OSError:
                size = task.size
            ensure_space(self.manager.settings.downloads, size * 2, self.settings.min_free_gb, "unpacking")
            root = task.game.game_dir(self.settings.extra_library_paths)
            if root:
                ensure_space(root, size, self.settings.min_free_gb, "game folder")
            task.state, task.status = "installing", "Installing..."

            def step(msg):
                task.status = msg

            self.manager.install_archive(task.game, task.path, task.name, mod_id=task.mod_id,
                                         file_id=task.file_id, file_name=task.file_name,
                                         version=task.version, thumbnail=task.thumbnail, progress=step,
                                         chooser=lambda prepared: self._choose(task, prepared),
                                         replace_keys=task.replace_keys, collection=task.collection)
            task.state, task.status = "done", "Installed"
            task.finished_at = time.time()
            history.record(task.game, task.name, task.mod_id, task.file_id, task.version, "Installed",
                           task.file_name, thumbnail=task.thumbnail)
            self.on_event("done", task)

    def _choose(self, task: Task, prepared):
        """Block this task until the UI returns the variant selection."""
        if task.unattended:                              # collection install: replay saved choices, else defaults
            if task.fomod_choices and prepared.kind == "fomod":
                try:
                    prepared.wizard.apply_choices(task.fomod_choices)
                except Exception as e:  # noqa: BLE001 - a bad manifest must not stop the install
                    log.warning("Could not replay FOMOD choices for %s: %s", task.name, e)
                return prepared.wizard.auto()
            return prepared.default_selection()
        task.prepared = prepared
        task.choice, task.state, task.status = None, "choose", "Choose a variant"
        task.choice_event.clear()
        self.on_event("choose", task)
        while not task.choice_event.wait(0.5):
            if task.cancel.is_set():
                return None
        task.state, task.status = "installing", "Installing..."
        return None if task.cancel.is_set() else task.choice
