from framework.source_maintenance_runner import SourceMaintenanceRunner, _Task


def test_runner_rejects_concurrent_start_and_cancels_between_sources(monkeypatch):
    class Pool:
        def start(self, task):
            self.task = task

    pool = Pool()
    runner = SourceMaintenanceRunner(pool=pool)
    assert runner.start(['a', 'b'], {'stages': ['list'], 'model': 'dsh'}, {'timeout': 1, 'retries': 0})
    assert not runner.start(['c'], {'stages': ['list']}, {'timeout': 1})
    assert runner.cancel()
    assert pool.task.cancel_event.is_set()


def test_source_page_has_gui_maintenance_controls():
    import os
    from PySide6.QtWidgets import QApplication
    from framework.config import SourceConfig
    from framework.source_manager import SourceManager
    from gui.pages.source_page import SourcePage

    class Checker:
        def check(self, *_args, **_kwargs):
            return True

    app = QApplication.instance() or QApplication([])
    manager = SourceManager()
    source = SourceConfig.from_dict({"$id": "demo", "$name": "Demo", "$type": "novel",
        "transports": {"base_url": "https://example.test"}})
    manager.add(source)
    from unittest.mock import patch
    class Settings:
        data = {"source_maintenance": {"enabled": False, "interval_hours": 24, "stages": "list"}}
        def get(self, section, key, default=None):
            return self.data.get(section, {}).get(key, default)
        def set(self, section, key, value):
            self.data.setdefault(section, {})[key] = value
        def save(self):
            pass
    settings = Settings()
    with patch.object(SourcePage, "_schedule_maintenance"):
        page = SourcePage(manager, Checker(), os.getcwd(), settings=settings)
    assert page.maintenance_button.text() == "模型维护"
    assert page.maintenance_pause_button.text() == "暂停任务"
    assert not page.maintenance_toggle.isChecked()
    page.maintenance_toggle.setChecked(True)
    assert settings.get("source_maintenance", "enabled") is True
    page.maintenance_toggle.setChecked(False)
    page.deleteLater()
    app.processEvents()
