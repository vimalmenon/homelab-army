"""Tests for the COM-9982 data-host monitoring checks and static wiring."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_data_host_monitoring as checks  # noqa: E402


PG_METRICS = """# HELP pg_up
pg_up 1
pg_settings_max_connections{server="127.0.0.1:5432"} 200
pg_stat_activity_count{datname="linkwarden",state="active"} 2
pg_stat_archiver_last_archive_age{server="127.0.0.1:5432"} 12
"""
VALKEY_METRICS = """redis_up 1
redis_uptime_in_seconds 3600
redis_connected_clients 1
"""
NODE_METRICS = """node_filesystem_avail_bytes{mountpoint="/"} 100
node_filesystem_size_bytes{mountpoint="/"} 500
datahost_backup_last_success_timestamp_seconds{type="postgres_dump"} 1000
datahost_backup_last_success_timestamp_seconds{type="restic"} 1000
datahost_backup_age_seconds{type="postgres_dump"} 3600
datahost_backup_age_seconds{type="restic"} 7200
"""


class StaticChecksTests(unittest.TestCase):
    def test_static_manifest_dashboard_alert_and_runbook_checks_pass(self):
        self.assertEqual(checks.validate_static(), [])

    def test_static_checks_cover_required_alerts_and_runbook(self):
        self.assertEqual(
            checks.EXPECTED_ALERT_UIDS,
            {
                "data-host-unreachable",
                "data-host-backup-age",
                "data-host-disk-usage",
                "data-host-postgres-connections",
                "data-host-valkey-restarts",
            },
        )
        text = checks.RUNBOOK.read_text().lower()
        for term in ("host failure", "rto", "rpo", "restore", "disk growth", "upgrade", "credential rotation"):
            self.assertIn(term, text)
        dashboard = (checks.MONITORING_DIR / "dashboard.json").read_text()
        for term in ("PostgreSQL connections", "Slow queries", "Disk usage", "Backup and repository age"):
            self.assertIn(term, dashboard)
        values = (checks.ROOT / "services/grafana-stack/values.yaml").read_text()
        self.assertIn("data-host-health", values)
        self.assertIn("data-host-unreachable", values)


class LiveChecksTests(unittest.TestCase):
    def test_happy_path_checks_all_dependencies(self):
        def fetch(url):
            if url.endswith(":9187/metrics"):
                return PG_METRICS
            if url.endswith(":9121/metrics"):
                return VALKEY_METRICS
            return NODE_METRICS

        result = checks.run_live(
            [
                "http://192.168.10.111:9187/metrics",
                "http://192.168.10.111:9121/metrics",
                "http://192.168.10.111:9100/metrics",
            ],
            fetch=fetch,
        )
        self.assertTrue(result["ok"])
        self.assertTrue(all(item["ok"] for item in result["results"]))
        self.assertTrue(result["backup"]["ok"])

    def test_unreachable_exporter_fails_dependency(self):
        def fetch(url):
            if ":9187" in url:
                raise OSError("connection refused")
            return VALKEY_METRICS if ":9121" in url else NODE_METRICS

        result = checks.run_live(
            [
                "http://192.168.10.111:9187/metrics",
                "http://192.168.10.111:9121/metrics",
                "http://192.168.10.111:9100/metrics",
            ],
            fetch=fetch,
        )
        self.assertFalse(result["ok"])
        failed = [item for item in result["results"] if not item["ok"]]
        self.assertEqual([item["port"] for item in failed], [9187])

    def test_pg_and_valkey_down_and_missing_metric_fail(self):
        self.assertFalse(checks.check_metrics("http://192.168.10.111:9187/metrics", fetch=lambda url: "pg_up 0\npg_settings_max_connections 200\npg_stat_activity_count 1\npg_stat_archiver_last_archive_age 1\n")["ok"])
        self.assertFalse(checks.check_metrics("http://192.168.10.111:9121/metrics", fetch=lambda url: "redis_up 0\nredis_uptime_in_seconds 1\nredis_connected_clients 1\n")["ok"])
        missing = checks.check_metrics("http://192.168.10.111:9100/metrics", fetch=lambda url: "node_filesystem_avail_bytes 1\n")
        self.assertFalse(missing["ok"])
        self.assertIn("node_filesystem_size_bytes", missing["missing"])
        self.assertIn("datahost_backup_last_success_timestamp_seconds", missing["missing"])

    def test_stale_or_missing_backup_age_fails(self):
        result = checks.run_live(
            ["http://192.168.10.111:9100/metrics"],
            fetch=lambda url: NODE_METRICS.replace("datahost_backup_age_seconds{type=\"postgres_dump\"} 3600", "datahost_backup_age_seconds{type=\"postgres_dump\"} 90000"),
            max_backup_age_hours=24,
        )
        self.assertFalse(result["backup"]["ok"])
        self.assertIn("exceeds", result["backup"]["detail"])
        missing = checks.check_backup_age({"u": {"node_filesystem_avail_bytes": "1"}})
        self.assertFalse(missing["ok"])
        self.assertIn("missing", missing["detail"])

    def test_unknown_port_rejected(self):
        result = checks.check_metrics("http://192.168.10.111:9999/metrics", fetch=lambda url: "up 1\n")
        self.assertFalse(result["ok"])
        self.assertEqual(result["port"], 9999)


if __name__ == "__main__":
    unittest.main()
