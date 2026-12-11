"""Single-job background runner for model-assisted source maintenance."""
from __future__ import annotations

import threading
from PySide6.QtCore import QObject, QRunnable, Signal


class _Signals(QObject):
    progress = Signal(str)
    finished = Signal(object)


class _Task(QRunnable):
    def __init__(self, root, source_ids, model_options, network_options):
        super().__init__()
        self.setAutoDelete(False)
        self.signals = _Signals()
        self.source_ids = list(source_ids)
        self.model_options = dict(model_options)
        self.network_options = dict(network_options)
        self.cancel_event = threading.Event()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            from tools.source_check import core
            from tools.source_maintainer import maintain_sources

            registry = core.registry()
            selected = [sid for sid in self.source_ids if sid in registry]
            outcomes = []
            total = len(selected)
            for index, source_id in enumerate(selected, 1):
                if self.cancel_event.is_set():
                    break
                self.signals.progress.emit(f"诊断并维护 {source_id} ({index}/{total})")
                result = maintain_sources(
                    [source_id], model=self.model_options["model"],
                    model_route=self.model_options["model_route"],
                    base_url=self.model_options["base_url"],
                    model_name=self.model_options["model_name"],
                    api_key=self.model_options["api_key"],
                    stages=self.model_options["stages"],
                    proxy=self.network_options.get("proxy"),
                    timeout=self.network_options["timeout"],
                    retries=self.network_options["retries"],
                    reason=self.model_options.get("reason", "GUI 后台源维护"),
                    evidence=self.model_options.get("evidence", ""),
                )
                outcomes.extend(result.get("results", []))
            self.signals.finished.emit({"cancelled": self.cancel_event.is_set(), "results": outcomes})
        except Exception as exc:
            self.signals.finished.emit({"cancelled": self.cancel_event.is_set(),
                                       "error": f"{type(exc).__name__}: {exc}", "results": []})


class SourceMaintenanceRunner(QObject):
    progress = Signal(str)
    finished = Signal(object)

    def __init__(self, pool=None, parent=None):
        super().__init__(parent)
        self._pool = pool
        self._task = None
        self._lock = threading.Lock()

    @property
    def running(self):
        return self._task is not None

    def start(self, source_ids, model_options, network_options):
        with self._lock:
            if self._task is not None:
                return False
            task = _Task(None, source_ids, model_options, network_options)
            self._task = task
        task.signals.progress.connect(self.progress)
        task.signals.finished.connect(lambda result, task=task: self._done(task, result))
        (self._pool or __import__("PySide6.QtCore", fromlist=["QThreadPool"]).QThreadPool.globalInstance()).start(task)
        return True

    def cancel(self):
        with self._lock:
            if self._task is None:
                return False
            self._task.cancel()
            return True

    def _done(self, task, result):
        with self._lock:
            if self._task is task:
                self._task = None
        self.finished.emit(result)
