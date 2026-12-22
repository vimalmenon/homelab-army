#!/usr/bin/env python3
"""Static and live health-dependency checks for vmpi05 data-host monitoring.

Static mode validates the GitOps manifests, dashboard, alert rules and runbook.
Live mode fetches exporter metrics and verifies the dependencies the dashboard
and alerts rely on (pg_up, redis_up, node filesystem metrics, backup-age metric).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MONITORING_DIR = ROOT / "services" / "data-host-monitoring"
ALERT_RULES = ROOT / "services" / "grafana-stack" / "alerting-rules.yaml"
RUNBOOK = ROOT / "docs" / "data-host" / "runbook.md"

EXPECTED_ALERT_UIDS = {
    "data-host-unreachable",
    "data-host-backup-age",
    "data-host-disk-usage",
    "data-host-postgres-connections",
    "data-host-valkey-restarts",
}
EXPECTED_ENDPOINT_PORTS = {9100, 9121, 9187}
REQUIRED_RUNBOOK_TERMS = (
    "Host failure",
    "RTO",
    "RPO",
    "restore",
    "Disk growth",
    "PostgreSQL upgrade",
    "Credential rotation",
    "15.3",
)
REQUIRED_DASHBOARD_TERMS = (
    "connections",
    "Slow queries",
    "Disk usage",
    "Backup and repository age",
    "Valkey",
)

# Map exporter port -> required metric families and health checks.
REQUIRED_METRICS = {
    9187: (
        "pg_up",
        "pg_settings_max_connections",
        "pg_stat_activity_count",
        "pg_stat_archiver_last_archive_age",
    ),
    9121: (
        "redis_up",
        "redis_uptime_in_seconds",
        "redis_connected_clients",
    ),
    9100: (
        "node_filesystem_avail_bytes",
        "node_filesystem_size_bytes",
        "datahost_backup_last_success_timestamp_seconds",
    ),
}


def parse_metrics(text: str) -> dict[str, str]:
    """Parse Prometheus text exposition into metric-name -> sample value."""
    samples: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[0].split("{", 1)[0]
        if name in samples:
            try:
                samples[name] = str(max(float(samples[name]), float(parts[1])))
            except ValueError:
                pass
        else:
            samples[name] = parts[1]
    return samples


def check_metrics(url: str, fetch=None, timeout: float = 5.0) -> dict:
    """Fetch one exporter URL and verify required health metrics."""
    if fetch is None:
        def fetch(target: str) -> str:
            req = urllib.request.Request(target, headers={"Accept": "text/plain"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")

    port = 0
    try:
        from urllib.parse import urlsplit

        parsed = urlsplit(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except Exception:
        pass
    required = REQUIRED_METRICS.get(port)
    if required is None:
        return {"url": url, "ok": False, "port": port, "missing": ["known port"], "detail": "unexpected exporter port"}

    try:
        text = fetch(url)
    except Exception as exc:  # noqa: BLE001 - report dependency failure
        return {"url": url, "ok": False, "port": port, "missing": list(required), "detail": f"unreachable: {exc}"}

    samples = parse_metrics(text)
    missing = [metric for metric in required if metric not in samples]
    errors: list[str] = []
    if missing:
        errors.append("missing metrics: " + ", ".join(missing))
    if port == 9187 and samples.get("pg_up") not in (None, "1"):
        errors.append(f"pg_up={samples.get('pg_up')}")
    if port == 9121 and samples.get("redis_up") not in (None, "1"):
        errors.append(f"redis_up={samples.get('redis_up')}")
    return {
        "url": url,
        "ok": not errors,
        "port": port,
        "missing": missing,
        "detail": "; ".join(errors) if errors else "ok",
    }


def check_backup_age(samples_by_url: dict[str, dict[str, str]], max_backup_age_hours: float = 24.0) -> dict:
    """Verify a backup-age metric is present and fresh on the node exporter."""
    ages: list[float] = []
    found_metric = False
    for samples in samples_by_url.values():
        for name, value in samples.items():
            if name == "datahost_backup_age_seconds":
                found_metric = True
                try:
                    ages.append(float(value))
                except ValueError:
                    pass
    if not found_metric:
        return {"ok": False, "detail": "datahost_backup_age_seconds missing"}
    if not ages:
        return {"ok": False, "detail": "datahost_backup_age_seconds has no numeric samples"}
    if max(ages) > max_backup_age_hours * 3600:
        return {
            "ok": False,
            "detail": f"backup age {max(ages):.0f}s exceeds {max_backup_age_hours:g}h",
        }
    return {"ok": True, "detail": f"oldest backup age {max(ages):.0f}s"}


def validate_static() -> list[str]:
    errors: list[str] = []
    for path in (
        ROOT / "services/data-host-monitoring/service.yaml",
        ROOT / "services/data-host-monitoring/endpoints.yaml",
        ROOT / "services/data-host-monitoring/servicemonitor.yaml",
        ROOT / "services/data-host-monitoring/dashboard.json",
        ROOT / "services/data-host-monitoring/dashboard.yaml",
        ROOT / "services/data-host-monitoring/kustomization.yaml",
        ROOT / "apps/data-host-monitoring.yaml",
        ALERT_RULES,
        RUNBOOK,
    ):
        if not path.exists():
            errors.append(f"missing file: {path}")

    if errors:
        return errors

    try:
        endpoints = yaml.safe_load((MONITORING_DIR / "endpoints.yaml").read_text())
        ports = {
            port.get("port")
            for subset in endpoints.get("subsets", [])
            for port in subset.get("ports", [])
        }
        addresses = {
            address.get("ip")
            for subset in endpoints.get("subsets", [])
            for address in subset.get("addresses", [])
        }
        if not EXPECTED_ENDPOINT_PORTS.issubset(ports):
            errors.append(f"endpoints ports missing: {sorted(EXPECTED_ENDPOINT_PORTS - ports)}")
        if "192.168.10.111" not in addresses:
            errors.append("endpoints missing data host IP 192.168.10.111")
    except (OSError, yaml.YAMLError) as exc:
        errors.append(f"could not parse endpoints: {exc}")

    try:
        servicemonitor = yaml.safe_load((MONITORING_DIR / "servicemonitor.yaml").read_text())
        sm_ports = {ep.get("port") for ep in servicemonitor.get("spec", {}).get("endpoints", [])}
        if not {"postgres", "valkey", "node"}.issubset(sm_ports):
            errors.append(f"ServiceMonitor endpoints missing: {sorted({'postgres', 'valkey', 'node'} - sm_ports)}")
        if servicemonitor.get("metadata", {}).get("labels", {}).get("release") != "prometheus":
            errors.append("ServiceMonitor must carry release: prometheus selector label")
    except (OSError, yaml.YAMLError) as exc:
        errors.append(f"could not parse ServiceMonitor: {exc}")

    try:
        dashboard = json.loads((MONITORING_DIR / "dashboard.json").read_text())
        titles_exprs = " ".join(
            f"{panel.get('title', '')} {panel.get('description', '')} "
            + " ".join(str(target.get("expr", "")) for target in panel.get("targets", []))
            for panel in dashboard.get("panels", [])
        ).lower()
        for term in REQUIRED_DASHBOARD_TERMS:
            if term.lower() not in titles_exprs:
                errors.append(f"dashboard missing panel/content for {term!r}")
        postgres_up = next(
            (panel for panel in dashboard.get("panels", []) if panel.get("title") == "PostgreSQL up"),
            None,
        )
        mappings = postgres_up.get("fieldConfig", {}).get("defaults", {}).get("mappings", []) if postgres_up else []
        if not mappings or "UP" not in json.dumps(mappings) or "DOWN" not in json.dumps(mappings):
            errors.append("dashboard PostgreSQL up tile must show text UP/DOWN states (not colour-only)")
    except (OSError, ValueError) as exc:
        errors.append(f"could not parse dashboard: {exc}")

    try:
        docs = [doc for doc in yaml.safe_load_all(ALERT_RULES.read_text()) if doc]
        groups_doc = next((doc for doc in docs if isinstance(doc, dict) and "groups" in doc), None)
        if groups_doc is None:
            errors.append("alerting-rules.yaml has no groups document")
        else:
            rules = [
                rule
                for group in groups_doc.get("groups", [])
                for rule in group.get("rules", [])
            ]
            by_uid = {rule.get("uid"): rule for rule in rules}
            missing = EXPECTED_ALERT_UIDS - set(by_uid)
            if missing:
                errors.append(f"alert rules missing uids: {sorted(missing)}")
            for uid in sorted(EXPECTED_ALERT_UIDS & set(by_uid)):
                rule = by_uid[uid]
                expr = rule.get("data", [{}])[0].get("model", {}).get("expr", "")
                if not expr.strip():
                    errors.append(f"alert {uid} has empty expr")
            # Every alert expression must select the data host or its metrics.
            for uid in sorted(EXPECTED_ALERT_UIDS & set(by_uid)):
                expr = by_uid[uid]["data"][0]["model"]["expr"]
                if "192.168.10.111" not in expr and "datahost_" not in expr:
                    errors.append(f"alert {uid} does not target data host metrics")
    except (OSError, yaml.YAMLError) as exc:
        errors.append(f"could not parse alert rules: {exc}")

    try:
        runbook = RUNBOOK.read_text().lower()
        for term in REQUIRED_RUNBOOK_TERMS:
            if term.lower() not in runbook:
                errors.append(f"runbook missing section/term: {term!r}")
        for term in ("88", "19", "24 h", "60 s", "sslmode=require", "datahost-pg-dump", "datahost-restic-backup"):
            if term.lower() not in runbook:
                errors.append(f"runbook missing operational fact: {term!r}")
    except OSError as exc:
        errors.append(f"could not read runbook: {exc}")

    return errors


def run_live(urls: list[str], fetch=None, timeout: float = 5.0, max_backup_age_hours: float = 24.0) -> dict:
    results = []
    samples_by_url: dict[str, dict[str, str]] = {}
    for url in urls:
        result = check_metrics(url, fetch=fetch, timeout=timeout)
        results.append(result)
        if fetch is None:
            try:
                req = urllib.request.Request(url, headers={"Accept": "text/plain"})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    samples_by_url[url] = parse_metrics(resp.read().decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                samples_by_url[url] = {}
        else:
            try:
                samples_by_url[url] = parse_metrics(fetch(url))
            except Exception:  # noqa: BLE001
                samples_by_url[url] = {}
    backup = check_backup_age(samples_by_url, max_backup_age_hours=max_backup_age_hours)
    ok = all(item["ok"] for item in results) and backup["ok"]
    return {"ok": ok, "results": results, "backup": backup}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static", action="store_true", help="validate repo manifests (default)")
    parser.add_argument("--live", action="store_true", help="check live exporter URLs")
    parser.add_argument("--url", action="append", default=[], help="exporter /metrics URL for --live")
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--max-backup-age-hours", type=float, default=24.0)
    args = parser.parse_args()

    exit_code = 0
    if args.live:
        urls = args.url or [
            "http://192.168.10.111:9187/metrics",
            "http://192.168.10.111:9121/metrics",
            "http://192.168.10.111:9100/metrics",
        ]
        result = run_live(urls, timeout=args.timeout, max_backup_age_hours=args.max_backup_age_hours)
        for item in result["results"]:
            marker = "ok" if item["ok"] else "FAIL"
            print(f"[{marker}] {item['url']}: {item['detail']}")
        print(f"[{'ok' if result['backup']['ok'] else 'FAIL'}] backup: {result['backup']['detail']}")
        if not result["ok"]:
            exit_code = 1
    if args.static or not args.live:
        errors = validate_static()
        if errors:
            for error in errors:
                print(f"FAIL: {error}")
            exit_code = 1
        else:
            print("Static data-host monitoring checks passed")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
