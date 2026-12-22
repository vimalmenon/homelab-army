#!/bin/bash
set -euo pipefail

# 1. PostgreSQL monitoring role (pg_monitor grants pg_stat_activity, pg_stat_statements etc.)
EXPORTER_PW="$(openssl rand -hex 24)"
sudo -u postgres /opt/pg15/bin/psql -X -q -h /var/run/postgresql -v ON_ERROR_STOP=1 -d postgres <<SQL
DO \$\$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'datahost_exporter') THEN
    ALTER ROLE datahost_exporter WITH LOGIN PASSWORD '$EXPORTER_PW';
  ELSE
    CREATE ROLE datahost_exporter LOGIN PASSWORD '$EXPORTER_PW';
  END IF;
END
\$\$;
GRANT pg_monitor TO datahost_exporter;
GRANT CONNECT ON DATABASE postgres TO datahost_exporter;
SQL

# 2. postgres_exporter config (root-only env file read by systemd)
install -d -m 0755 /etc/data-host
cat >/etc/default/prometheus-postgres-exporter <<EOF
ARGS="--web.listen-address=0.0.0.0:9187"
DATA_SOURCE_NAME="postgresql://datahost_exporter:${EXPORTER_PW}@127.0.0.1:5432/postgres?sslmode=require"
EOF
chmod 0600 /etc/default/prometheus-postgres-exporter
chown root:root /etc/default/prometheus-postgres-exporter

# 3. Valkey/Redis exporter config (password in a root:prometheus file, never on the command line)
set -a
. /etc/data-host/credentials.env
set +a
python3 - <<'PY'
import json
pw = open("/etc/data-host/credentials.env", encoding="utf-8").read()
password = ""
for line in pw.splitlines():
    if line.startswith("VALKEY_PASSWORD="):
        password = line.split("=", 1)[1].strip().strip('"').strip("'")
        break
with open("/etc/data-host/valkey-exporter-password", "w", encoding="utf-8") as fh:
    json.dump({"redis://127.0.0.1:6379": password}, fh)
PY
chown root:prometheus /etc/data-host/valkey-exporter-password
chmod 0640 /etc/data-host/valkey-exporter-password
cat >/etc/default/prometheus-redis-exporter <<'EOF'
ARGS="--web.listen-address=0.0.0.0:9121 --redis.addr=redis://127.0.0.1:6379 --redis.password-file=/etc/data-host/valkey-exporter-password"
EOF
chmod 0644 /etc/default/prometheus-redis-exporter
chown root:root /etc/default/prometheus-redis-exporter

# 4. node_exporter config + textfile directory for backup/repo age metrics
install -d -o prometheus -g prometheus -m 0755 /var/lib/prometheus/node-exporter
cat >/etc/default/prometheus-node-exporter <<'EOF'
ARGS="--web.listen-address=0.0.0.0:9100 --collector.textfile.directory=/var/lib/prometheus/node-exporter"
EOF
chmod 0644 /etc/default/prometheus-node-exporter
chown root:root /etc/default/prometheus-node-exporter

cat >/usr/local/sbin/datahost-backup-metrics <<'EOF'
#!/usr/bin/env python3
"""Write backup/repository age metrics for node_exporter textfile collector."""
import glob
import json
import os
import subprocess
import tempfile
import time
from datetime import datetime

OUT_DIR = "/var/lib/prometheus/node-exporter"
OUT_FILE = os.path.join(OUT_DIR, "datahost_backup_metrics.prom")


def latest_dump_time() -> float | None:
    paths = [
        p
        for p in glob.glob("/srv/backups/pg/dump/*.sql.gz")
        + glob.glob("/srv/backups/pg/dump/weekly/*.sql.gz")
        if os.path.isfile(p)
    ]
    if not paths:
        return None
    return max(os.path.getmtime(p) for p in paths)


def latest_restic_time() -> float | None:
    env = dict(os.environ)
    try:
        with open("/etc/data-host/backup.env", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        return None
    repo = env.get("RESTIC_REPOSITORY_LOCAL", "/srv/backups/restic")
    try:
        out = subprocess.check_output(
            ["/usr/local/bin/restic", "-r", repo, "snapshots", "--json", "--no-lock"],
            env=env,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )
        snaps = json.loads(out or b"[]")
        times = []
        for snap in snaps:
            raw = snap.get("time", "")
            if raw:
                try:
                    times.append(datetime.fromisoformat(raw).timestamp())
                except ValueError:
                    pass
        return max(times) if times else None
    except Exception:
        return None


def main() -> None:
    now = time.time()
    dump_t = latest_dump_time()
    restic_t = latest_restic_time()
    lines = [
        "# HELP datahost_backup_last_success_timestamp_seconds Unix timestamp of the latest successful data-host backup artifact.",
        "# TYPE datahost_backup_last_success_timestamp_seconds gauge",
    ]
    if dump_t is not None:
        lines.append(f'datahost_backup_last_success_timestamp_seconds{{type="postgres_dump"}} {dump_t:.3f}')
        lines.append(f'datahost_backup_age_seconds{{type="postgres_dump"}} {max(0.0, now - dump_t):.3f}')
    if restic_t is not None:
        lines.append(f'datahost_backup_last_success_timestamp_seconds{{type="restic"}} {restic_t:.3f}')
        lines.append(f'datahost_backup_age_seconds{{type="restic"}} {max(0.0, now - restic_t):.3f}')
    content = "\n".join(lines) + "\n"
    fd, tmp = tempfile.mkstemp(dir=OUT_DIR, prefix=".backup_metrics.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(tmp, 0o644)
        os.replace(tmp, OUT_FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


if __name__ == "__main__":
    main()
EOF
chmod 0755 /usr/local/sbin/datahost-backup-metrics

cat >/etc/systemd/system/datahost-backup-metrics.service <<'EOF'
[Unit]
Description=Data host backup and restic repository age metrics (textfile collector)
After=network-online.target local-fs.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/datahost-backup-metrics
User=root
Nice=10
EOF

cat >/etc/systemd/system/datahost-backup-metrics.timer <<'EOF'
[Unit]
Description=Refresh data host backup age metrics every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
EOF

# 5. Enable exporters and backup metrics timer
systemctl daemon-reload
systemctl enable --now prometheus-postgres-exporter prometheus-redis-exporter prometheus-node-exporter
systemctl enable --now datahost-backup-metrics.timer
systemctl start datahost-backup-metrics.service || true

# 6. UFW: allow exporter ports only from the three k3s cluster nodes (Prometheus scrape source)
for ip in 192.168.10.104 192.168.10.106 192.168.10.107; do
  ufw allow from "$ip" to any port 9187 proto tcp comment 'Prometheus postgres_exporter scrape' >/dev/null
  ufw allow from "$ip" to any port 9121 proto tcp comment 'Prometheus valkey_exporter scrape' >/dev/null
  ufw allow from "$ip" to any port 9100 proto tcp comment 'Prometheus node_exporter scrape' >/dev/null
done

sleep 2
systemctl is-active prometheus-postgres-exporter prometheus-redis-exporter prometheus-node-exporter datahost-backup-metrics.timer
ss -ltnp | grep -E ':(9187|9121|9100)\b' || true
