from __future__ import annotations

import queue
import threading
import time
import traceback
from typing import Any, Callable

from .store import Store


class JobManager:
    def __init__(self, store: Store, on_finish: Callable[[dict[str, Any]], None] | None = None):
        self.store = store
        self.on_finish = on_finish
        self._queue: queue.Queue[tuple[str, Callable[[str, Callable[[str], None]], dict[str, Any]] | None]] = queue.Queue()
        self._thread = threading.Thread(target=self._worker, name="job-worker", daemon=True)
        self._thread.start()

    def submit(
        self,
        kind: str,
        target: str,
        title: str,
        runner: Callable[[str, Callable[[str], None]], dict[str, Any]],
    ) -> str:
        job_id = self.store.create_job(kind, target, title)
        self._queue.put((job_id, runner))
        return job_id

    def shutdown(self) -> None:
        self._queue.put(("", None))

    def active_for_target(self, target: str) -> bool:
        return any(j["target"] == target for j in self.store.active_jobs())

    def _worker(self) -> None:
        while True:
            job_id, runner = self._queue.get()
            try:
                if runner is None:
                    return
                self.store.start_job(job_id)

                def log(line: str) -> None:
                    ts = time.strftime("%H:%M:%S")
                    self.store.append_job_output(job_id, f"[{ts}] {line}\n")

                status = "success"
                error = None
                result: dict[str, Any] | None = None
                try:
                    result = runner(job_id, log)
                except Exception as e:
                    status = "failed"
                    error = str(e)
                    log(f"ERROR: {e}")
                    tb = traceback.format_exc(limit=3)
                    self.store.append_job_output(job_id, tb)
                self.store.finish_job(job_id, status, error=error, result=result)
                job = self.store.get_job(job_id)
                if job and self.on_finish:
                    try:
                        self.on_finish(job)
                    except Exception:
                        pass
            finally:
                self._queue.task_done()
