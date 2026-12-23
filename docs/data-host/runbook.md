# vmpi05 data host runbook

`vmpi05` (`192.168.10.111`) is the external PostgreSQL 15.20 + Valkey 9.2.2 data host
(RevyOS / Debian sid, riscv64, 4 CPU / 15.8 GB RAM / 111 GB eMMC). It backs the
`linkwarden`, `paperless`, `infisical`, and `mnemosyne` application databases.
See [handover](README.md), [backups](backups.md), and
[restore drill](restore-drill.md) for the host build and verified restore procedure.

## At a glance

| Item | Value |
| --- | --- |
| Host / IP | `vmpi05` / `192.168.10.111` |
| PostgreSQL | 15.20 from `/opt/pg15`, port `5432`, TLS (`ssl=on`, `sslmode=require`), `max_connections=200` |
| Valkey | `/usr/local/bin/valkey-server`, port `6379`, `appendonly yes`, `requirepass` in `/etc/data-host/credentials.env` |
| Backups | All four databases, including `mnemosyne`: nightly `pg_dumpall` 02:00 (`/srv/backups/pg/dump`), WAL archive `/srv/backups/pg/wal` (`archive_timeout=60`), restic 02:30 local `/srv/backups/restic` + S3 `completeautomate-media/backups/restic`. NFS mirror `/srv/backups/mnemosyne` is for legacy SQLite rollback only (CronJobs retired from kustomization, COM-11987). |
| Verified RTO | **~88 s total / PostgreSQL restore 19 s** (COM-9980 drill) |
| RPO | **24 h** for nightly dump; **WAL PITR ≤ 60 s** |
| Monitoring | `postgres_exporter :9187`, `valkey (redis) exporter :9121`, `node_exporter :9100`, scrape from k3s nodes `.104/.106/.107` only (UFW) |
| Dashboard | Grafana **Data Host (vmpi05) — PostgreSQL, Valkey and Backups** (`services/data-host-monitoring/dashboard.json`) |
| Alerts | `services/grafana-stack/alerting-rules.yaml` group `data-host-health` (also mirrored in `services/grafana-stack/values.yaml`) |
| Alert email | `hello@completeautomate.com` (Grafana "Email to Vimal") |

## Who to call

1. **Primary owner:** Vimal Menon (`hello@completeautomate.com`) — paged by the
   Grafana alert email. Owns the cluster, Infisical secrets, and AWS/restic bucket.
2. **On-call homelab agent:** Elara / the `homelab-army` lane — use the homelab peer
   or `kubectl` for cluster-side checks and GitOps rollback. Record the incident and
   evidence on the relevant Mnemosyne story.
3. **Upstream/network:** check the ISP/router and the k3s cluster nodes first; all
   three node IPs (`192.168.10.104`, `.106`, `.107`) are the only sources allowed to
   reach exporters, PostgreSQL, Valkey, and the NFS export.

Do not reboot or re-image `vmpi05` until you have captured `journalctl`, `df -h`,
`systemctl status postgresql@15-main valkey-server`, and the latest backup paths.

## Host failure

### Services affected

| Service | Dependency | Impact when vmpi05 is down |
| --- | --- | --- |
| Linkwarden | PostgreSQL `linkwarden` | Links/bookmarks unavailable until PostgreSQL is restored |
| Paperless-ngx | PostgreSQL `paperless` | Paperless API/UI unavailable |
| Infisical | PostgreSQL `infisical` | Secret API unavailable; pods with already-loaded env continue until restart, but new pods/secret reads fail |
| Mnemosyne | PostgreSQL `mnemosyne` | Issue API/UI unavailable until PostgreSQL is restored |
| Valkey consumers | Valkey `192.168.10.111:6379` | Any workload configured with `VALKEY_HOST=192.168.10.111` loses cache/session/queue state; AOF replay restores data after restart |
| Mnemosyne backup mirror | NFS `/srv/backups/mnemosyne` | Legacy SQLite rollback mirror unavailable (local PVC snapshot still exists); CronJobs retired from kustomization (COM-11987) |
| Data-host backups/monitoring | dump, restic, exporters | Backups stop; alerts `DataHostUnreachable` / `DataHostBackupAge` fire |

### Recovery targets

- **RTO:** ~88 s total in the COM-9980 drill (PostgreSQL restore 19 s); allow
  additional time if a replacement host must be provisioned or S3 restic restore is
  needed.
- **RPO:** up to **24 h** if restored from the nightly dump; **≤ 60 s** when WAL
  PITR is available.

### Restore steps

1. Confirm host reachability from a cluster node:
   `ping 192.168.10.111`; `ssh -i ~/code/cluster/lpi4a/id_ed25519 debian@192.168.10.111`.
   If unreachable, check power/eMMC/network; if hardware is lost, provision a
   replacement RevyOS riscv64 host at `192.168.10.111` and rebuild PostgreSQL 15.20
   into `/opt/pg15` (see upgrade path below), Valkey, restic, UFW, and
   `/etc/data-host/credentials.env`.
2. For a data-loss/corruption event on a live host, follow
   [`restore-drill.md`](restore-drill.md) exactly:
   - Stop writers (`systemctl stop` app workloads or put apps in maintenance).
   - Restore the latest verified dump:
     `/srv/backups/pg/dump/<date>.sql.gz` (weekly hardlinks in `weekly/`) into a
     fresh PG 15.20 instance with `/opt/pg15/bin/psql` using the clean dump
     (`pg_dumpall --clean | gzip -9`).
   - For point-in-time recovery, restore the latest base backup and replay WAL from
     `/srv/backups/pg/wal` to the target timestamp (WAL archive `archive_timeout=60`).
   - Verify databases (`linkwarden`, `paperless`, `infisical`, `mnemosyne`), extensions
     (`vector`, `pg_stat_statements`, `pgcrypto`, `pg_trgm`), and TLS/SCRAM logins
     with `sslmode=require` from a hestia pod before reopening traffic.
3. Restore Valkey by starting `valkey-server.service` with the existing
   `/etc/valkey/valkey.conf` and `/var/lib/valkey/appendonlydir`; check `PING` with
   `REDISCLI_AUTH` from `/etc/data-host/credentials.env` (never print the password).
4. Restore files if needed with restic from local `/srv/backups/restic` (or
   off-host `s3:s3.amazonaws.com/completeautomate-media/backups/restic`) using
   `/etc/data-host/backup.env`; verify the latest monthly `restic check` result.
5. Restart backups and confirm timers are active:
   `systemctl is-active datahost-pg-dump.timer datahost-restic-backup.timer
   datahost-backup-metrics.timer`, then check latest artifacts in `/srv/backups`.
6. Confirm monitoring recovers: exporters on `:9187/:9121/:9100`, Prometheus targets
   up, and Grafana dashboard showing fresh data. Run
   `python3 scripts/check_data_host_monitoring.py --live` from the monitoring side
   when available.

## Restoring the mnemosyne database

The nightly `/srv/backups/pg/dump/<date>.sql.gz` is a `pg_dumpall` backup of all
four application databases (`linkwarden`, `paperless`, `infisical`, and
`mnemosyne`). The WAL archive supports point-in-time recovery from a base
backup. The `mnemosyne` database is owned by role `mnemosyne`. The in-cluster
SQLite backup and restore-check CronJobs were retired from GitOps (COM-11987);
their manifests are retained for SQLite rollback. Do not use SQLite backups to
restore PostgreSQL.

**Scratch restore on vmpi05:** Use local peer authentication as `postgres`.
Keep writers quiesced from the dump through the comparison so live counts don't
change. Run the parity check only after the scratch restore succeeds.

```bash
set -o pipefail
sudo -n -u postgres /opt/pg15/bin/psql -h /var/run/postgresql -d postgres -v ON_ERROR_STOP=1 -c 'CREATE DATABASE mnemosyne_restore_check;' &&
  sudo -n -u postgres /opt/pg15/bin/pg_dump -h /var/run/postgresql -d mnemosyne --no-owner --no-privileges |
  sudo -n -u postgres /opt/pg15/bin/psql -h /var/run/postgresql -d mnemosyne_restore_check -X -v ON_ERROR_STOP=1
```

Compare the results for both databases, including the `issue-seq` value:

```bash
(
  for db in mnemosyne mnemosyne_restore_check; do
    printf '%s\n' "$db"
    sudo -n -u postgres /opt/pg15/bin/psql -h /var/run/postgresql -d "$db" -X -v ON_ERROR_STOP=1 <<'SQL' || exit 1
SELECT 'issues' AS item, count(*) AS value FROM issues
UNION ALL SELECT 'issue_comments', count(*) FROM issue_comments
UNION ALL SELECT 'issue_history', count(*) FROM issue_history
UNION ALL SELECT 'issue_labels', count(*) FROM issue_labels
UNION ALL SELECT 'seq', count(*) FROM seq
UNION ALL SELECT id, value FROM seq WHERE id = 'issue-seq'
UNION ALL SELECT 'users', count(*) FROM users
ORDER BY item;
SQL
  done
)
```

Drop the scratch database after the comparison:

```bash
sudo -n -u postgres /opt/pg15/bin/psql -h /var/run/postgresql -d postgres -c 'DROP DATABASE mnemosyne_restore_check;'
```

**Verified 2026-12-23 on vmpi05:** parity PASS from a 20,054,146-byte plain SQL
dump. Both databases returned `issues=11042`, `issue_comments=3034`,
`issue_history=45469`, `issue_labels=12509`, `seq=1`, `issue-seq=12134`, and
`users=0`. Scratch database `mnemosyne_restore_check_com11987` was dropped and
the temporary dump was removed.

**Single-database restore:** Take a plain SQL snapshot with `pg_dump -Fp`.
The `postgres` OS user must be able to write and read the dump at the chosen path.
If `/root` is private, substitute a path in a `postgres`-owned `0700` directory
in both commands instead of relaxing `/root` permissions.

```bash
sudo -n -u postgres /opt/pg15/bin/pg_dump -h /var/run/postgresql -d mnemosyne -Fp -f /root/mnemosyne.sql
```

Before restoring into live `mnemosyne`, quiesce writers, preserve a copy of the
current database, and prepare an empty `mnemosyne` database owned by `mnemosyne`.
Verify the restore before reopening traffic.

```bash
sudo -n -u postgres /opt/pg15/bin/psql -h /var/run/postgresql -d mnemosyne -X -v ON_ERROR_STOP=1 -f /root/mnemosyne.sql
```

For full-host recovery, follow [the restore drill](restore-drill.md) to load the
nightly `pg_dumpall` dump into a fresh PostgreSQL 15.20 instance.

## Disk growth

The eMMC root is 111 GB; `/srv` holds WAL, dumps, and restic repos. Alert
`DataHostDiskUsage` fires at **> 80%** on `/`.

1. Identify growth: `df -h /`, `du -xh --max-depth=2 /srv/backups | sort -h | tail`.
2. Check the dump retention: keep **7 daily + 4 weekly** hardlinked dumps; delete
   stale pruned copies only after the newest dump is verified by size/SHA-256
   (the nightly timer exits non-zero if the new dump shrinks unexpectedly).
3. Check restic repository growth: `restic -r /srv/backups/restic snapshots` and
   `restic stats`; apply the documented retention policy with
   `restic forget --prune` (never prune the last verified snapshot).
4. Check WAL archive growth: `/srv/backups/pg/wal` grows with write volume; do not
   delete WAL needed for PITR. Ensure a verified base backup/dump exists before
   cleaning older WAL segments, and confirm `archive_command`/`pg_stat_archiver`
   failed count is zero.
5. If growth is legitimate, expand storage (move `/srv/backups` to larger storage
   or resize the VM disk) before usage reaches the 80% alert; do not wait for the
   filesystem to hit 100% (PostgreSQL and the eMMC both fail badly when full).
6. Re-check after cleanup: `df -h /`, dashboard disk panel, and
   `python3 scripts/check_data_host_monitoring.py --static` for manifest rule checks.

## PostgreSQL upgrade path (off the RevyOS 15.3 package)

**Do not use the RevyOS `postgresql-15` 15.3 package for the data host.** The
distro package has the OpenSSL 3.2+ BIO TLS crash (`SSL SYSCALL error`) and the
host already runs upstream **15.20** built from official source into `/opt/pg15`.

1. Take and verify fresh backups: latest dump + restic backup + off-host S3 copy;
   confirm restore drill passes before changing binaries.
2. Build the target major version from the official upstream PostgreSQL source
   against system OpenSSL 3.3.2 on riscv64 into a new prefix
   `/opt/pg<major>` (`./configure --prefix=/opt/pg<major> ... && make -j4 && make install`),
   then build extensions (`pgvector`, `pg_stat_statements`, `pgcrypto`, `pg_trgm`)
   against its `pg_config`. Do not use `-march=native` on RISC-V GCC.
3. Upgrade using `pg_upgrade` with explicit old/new bindirs:
   `/opt/pg<major>/bin/pg_upgrade --old-bindir=/opt/pg15/bin --new-bindir=/opt/pg<major>/bin`.
   Keep both binaries and the old data directory until verification completes.
4. Validate: `pg_upgrade --link`/copy, run `ANALYZE`, verify extension versions
   (`vector` 0.8.1+), TLS (`ssl=on`, `/etc/postgresql/15/main/server.crt`), SCRAM
   logins, application queries, and a restore drill from the new major's dump.
5. Cut over the systemd override to the new bindir, update the
   `datahost_exporter` connection (still loopback `sslmode=require`), restart
   Prometheus scrape and confirm `pg_up=1`. Keep a rollback path to `/opt/pg15`
   and the old data directory for at least one verified backup cycle.

## Credential rotation

Secrets live on the host in `/etc/data-host/credentials.env` (root:root, `0600`)
and `/etc/data-host/backup.env`; never commit them, paste them in tickets, or echo
them into shell history. Infisical project `complete-automate-hpj-t` environment
`prod` is the intended source for `DATA_HOST_*` secrets (still pending handover;
K8s secret shapes are in [kubernetes-secrets.example.yaml](kubernetes-secrets.example.yaml)).

1. **PostgreSQL application/superuser role:** connect locally as postgres via peer
   (`sudo -u postgres /opt/pg15/bin/psql -h /var/run/postgresql -d postgres`), run
   `ALTER ROLE <role> PASSWORD '<new>';` for `linkwarden`, `paperless`,
   `infisical`, `mnemosyne`, or `postgres`, update `credentials.env`, and update
   Infisical + the Kubernetes secret + rollout/restart the consuming workload. Verify old
   password fails and new `sslmode=require` connection succeeds.
2. **Monitoring role (`datahost_exporter`):** rotate with
   `ALTER ROLE datahost_exporter PASSWORD '<new>'`, update the
   `DATA_SOURCE_NAME` URL in `/etc/default/prometheus-postgres-exporter`
   (root-only `0600`), `systemctl restart prometheus-postgres-exporter`, and
   confirm `pg_up 1` in the metrics.
3. **Valkey:** update `requirepass` in `/etc/valkey/valkey.conf` via a controlled
   restart or `ACL SETUSER default resetpass > '<new>'`, update `VALKEY_PASSWORD`
   in `/etc/data-host/credentials.env`, rewrite
   `/etc/data-host/valkey-exporter-password` as JSON
   `{"redis://127.0.0.1:6379":"<new>"}` (root:prometheus, `0640`), restart
   `prometheus-redis-exporter`, and confirm `redis_up 1`. Update application
   `VALKEY_URL` secrets and restart those consumers.
4. **restic/S3:** rotate the AWS access key in IAM and update
   `/etc/data-host/backup.env` (root-only), then run the restic backup/check unit
   manually and confirm both local and S3 repos are readable. Update Infisical
   copies and mark the rotation date in the change record.

## Monitoring, alerting and health checks

### Exporters on vmpi05

| Exporter | Port | Config | Systemd unit |
| --- | --- | --- | --- |
| PostgreSQL exporter | `9187` | `/etc/default/prometheus-postgres-exporter` (role `datahost_exporter`, `pg_monitor`, loopback TLS/SCRAM) | `prometheus-postgres-exporter` |
| Valkey/Redis exporter | `9121` | `/etc/default/prometheus-redis-exporter` + password file `/etc/data-host/valkey-exporter-password` | `prometheus-redis-exporter` |
| node_exporter | `9100` | `/etc/default/prometheus-node-exporter`, textfile dir `/var/lib/prometheus/node-exporter` | `prometheus-node-exporter` |
| backup-age metrics | textfile on `9100` | `/usr/local/sbin/datahost-backup-metrics` + `datahost-backup-metrics.timer` (every 5 min) | `datahost-backup-metrics.timer` |

All bind `0.0.0.0` and UFW allows `9187/tcp`, `9121/tcp`, `9100/tcp` **only** from
the three k3s nodes `192.168.10.104`, `.106`, `.107` (Prometheus pod source IPs).
The deployable Service/Endpoints/ServiceMonitor/dashboard live in
`services/data-host-monitoring/` and are applied by ArgoCD Application
`data-host-monitoring` (`apps/data-host-monitoring.yaml`).

### Alerts (Grafana, folder Cluster Alerts, group `data-host-health`)

| Alert | Expression intent | For | Severity |
| --- | --- | --- | --- |
| Data host unreachable | `min(up{instance=~"192.168.10.111:(9100|9121|9187)"}) == 0` | 3m | critical |
| Data host backup age > 24h | `max(time() - datahost_backup_last_success_timestamp_seconds) > 86400` | 5m | critical |
| Data host disk > 80% | root filesystem usage from `node_filesystem_*` > 80% | 5m | warning |
| PostgreSQL connection saturation | `pg_stat_activity` connections / `pg_settings_max_connections` > 80% | 5m | warning |
| Valkey restarted | `redis_uptime_in_seconds < 300 and redis_up == 1` | 1m | warning |

Validate alert YAML locally with `python3 scripts/validate_alert_rules.py`. Run the
static health-dependency checks with
`python3 scripts/check_data_host_monitoring.py --static` (the CI workflow also runs
them); live mode accepts `--prometheus-url` / `--grafana-url` or checks the
exporters directly when run from a node that can reach vmpi05.

### Manual verification

From a k3s node or the homelab host:

```bash
curl -fsS http://192.168.10.111:9187/metrics | grep -E '^pg_up|^pg_stat_archiver|^pg_settings_max_connections'
curl -fsS http://192.168.10.111:9121/metrics | grep -E '^redis_up|^redis_uptime_in_seconds'
curl -fsS http://192.168.10.111:9100/metrics | grep -E '^node_filesystem_|^datahost_backup_'
python3 scripts/check_data_host_monitoring.py --live --url http://192.168.10.111:9100 --url http://192.168.10.111:9187 --url http://192.168.10.111:9121
```

Expected: `pg_up 1`, `redis_up 1`, all three `up` series present in Prometheus, and
`datahost_backup_age_seconds` below 86400 for both `postgres_dump` and `restic`.
