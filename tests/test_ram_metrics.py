"""RAM accounting and status regressions; no real database is required."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from model import system_memory


class RAMMetricsTest(unittest.TestCase):
    def test_server_usage_excludes_reclaimable_buffer_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "meminfo"
            path.write_text(
                "MemTotal: 1000 kB\nMemFree: 50 kB\nMemAvailable: 400 kB\n"
                "Buffers: 100 kB\nCached: 200 kB\nSReclaimable: 50 kB\n"
            )
            result = system_memory(path)
            self.assertEqual(result["system_used_bytes"], 600 * 1024)
            self.assertEqual(result["system_total_bytes"], 1000 * 1024)
            self.assertEqual(result["system_available_bytes"], 400 * 1024)
            self.assertEqual(result["system_free_percent"], 40)

    def test_surreal_usage_excludes_unrelated_processes(self):
        from runtime_metrics import surreal_memory
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for pid, name, rss in [(10, "surreal", 100), (20, "python", 800), (30, "surreal", 50)]:
                path = root / str(pid)
                path.mkdir()
                (path / "comm").write_text(name + "\n")
                (path / "status").write_text(f"Name:\t{name}\nVmRSS:\t{rss} kB\n")
            result = surreal_memory(root)
            self.assertEqual(result["surrealdb_bytes"], 150 * 1024)
            self.assertEqual(result["surrealdb_state"], "running")

    def test_stopped_surreal_is_distinct_from_unreadable_memory(self):
        from runtime_metrics import surreal_memory
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(surreal_memory(root), {
                "surrealdb_bytes": 0, "surrealdb_state": "stopped",
            })
            path = root / "10"
            path.mkdir()
            (path / "comm").write_text("surreal\n")
            (path / "status").write_text("Name:\tsurreal\n")
            self.assertEqual(surreal_memory(root), {
                "surrealdb_bytes": None, "surrealdb_state": "unavailable",
            })

    def test_process_inventory_failure_is_unknown_not_zero(self):
        from runtime_metrics import surreal_memory
        with patch.object(Path, "iterdir", side_effect=PermissionError):
            self.assertEqual(surreal_memory(), {
                "surrealdb_bytes": None, "surrealdb_state": "unavailable",
            })

    def test_status_includes_surreal_without_exposing_process_details(self):
        from app import create_app
        from catalog import Catalog
        from web_client import client_for
        with tempfile.TemporaryDirectory() as folder:
            app = create_app({"AUTH_DB": str(Path(folder) / "auth.sqlite"),
                              "EDGE_AUTH_SECRET": "ram-status-test-only-" * 3},
                             controller=Catalog("/missing", "/missing"))
            client = client_for(app)
            self.addCleanup(client.close)
            with patch("app.surreal_memory", return_value={
                "surrealdb_bytes": 80 * 1024**2, "surrealdb_state": "running",
            }):
                response = client.get("/api/status")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["surrealdb_bytes"], 80 * 1024**2)
            self.assertIn("system_used_bytes", response.json)
            self.assertIn("app_bytes", response.json)
            self.assertNotIn("pid", response.json)
            html = client.get("/").get_data(as_text=True)
            for name in ["memory-system", "memory-app", "memory-surreal", "memory-model", "memory-disk"]:
                self.assertIn('id="' + name + '"', html)
