"""Background download + install queue."""
from __future__ import annotations

import itertools
import os
import queue
import re
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse

from .games import GameProfile
from .modmanager import ModManager
from .nexus import NexusClient, NexusError

_ids = itertools.count(1)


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
    id: int = field(default_factory=lambda: next(_ids))
    state: str = "queued"                # queued, downloading, installing, done, error, cancelled
    status: str = "W kolejce"
    done_bytes: int = 0
    total_bytes: int = 0
    error: str = ""
    finished_at: float = 0.0
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def progress(self) -> float:
        if self.state in ("done",):
            return 1.0
        if self.total_bytes:
            return min(1.0, self.done_bytes / self.total_bytes)
        return 0.0

    @property
    def active(self) -> bool:
        return self.state in ("queued", "downloading", "installing")


class DownloadManager:
    def __init__(self, client_getter, manager: ModManager, settings, on_event=None):
        self._client = client_getter
        self.manager = manager
        self.settings = settings
        self.on_event = on_event or (lambda kind, task: None)
        self.tasks: list[Task] = []
        self._q: "queue.Queue[Task]" = queue.Queue()
        self._thread = threading.Thread(target=self._worker, name="downloads", daemon=True)
        self._thread.start()

    def submit(self, task: Task) -> Task:
        self.tasks.append(task)
        self._q.put(task)
        return task

    def active_count(self) -> int:
        return sum(1 for t in self.tasks if t.active)

    def clear_finished(self) -> None:
        self.tasks = [t for t in self.tasks if t.active]

    def _worker(self) -> None:
        while True:
            task = self._q.get()
            if task.cancel.is_set():
                task.state, task.status = "cancelled", "Anulowano"
                continue
            try:
                self._run(task)
                task.state, task.status = "done", "Zainstalowano"
                self.on_event("done", task)
            except Exception as e:  # noqa: BLE001 - surface any failure to the UI
                if task.cancel.is_set():
                    task.state, task.status = "cancelled", "Anulowano"
                else:
                    task.state, task.status, task.error = "error", "Błąd", str(e)
                    self.on_event("error", task)
            finally:
                task.finished_at = time.time()

    def _run(self, task: Task) -> None:
        client: NexusClient = self._client()
        path = task.local_path
        if not path:
            task.state, task.status = "downloading", "Pobieranie linku…"
            links = client.download_links(task.game.nexus_domain, task.mod_id, task.file_id,
                                          task.nxm_key, task.nxm_expires)
            if not links:
                raise NexusError("Nexus nie zwrócił żadnego serwera pobierania.")
            url = links[0].get("URI")
            fname = os.path.basename(unquote(urlparse(url).path)) or f"{task.mod_id}-{task.file_id}.zip"
            fname = re.sub(r"[^\w.\- ()+\[\]]", "_", fname)
            dest_dir = os.path.join(self.settings.downloads, task.game.id)
            os.makedirs(dest_dir, exist_ok=True)
            path = os.path.join(dest_dir, fname)
            task.status = "Pobieranie…"

            def prog(done, total):
                task.done_bytes, task.total_bytes = done, total

            client.download(url, path, prog, task.cancel)
        if task.cancel.is_set():
            raise NexusError("Anulowano.")
        task.state, task.status = "installing", "Instalowanie…"

        def step(msg):
            task.status = msg

        self.manager.install_archive(task.game, path, task.name, mod_id=task.mod_id,
                                     file_id=task.file_id, file_name=task.file_name,
                                     version=task.version, thumbnail=task.thumbnail, progress=step)
