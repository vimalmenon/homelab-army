# Data host restore drill (COM-9980 hard gate)

Run after any [backup-pipeline](backups.md) change. A passing drill gates COM-9981, COM-9983, COM-9984, and COM-9985. Restore only into scratch PostgreSQL instances/databases, directories, or pods. Never restore over live data. The only intentional live writes below are requesting a WAL restore point and switch, and triggering the regular Mnemosyne backup job.

Run each Bash block separately with authorized access, `set -euo pipefail`, and `umask 077`. For a new drill, select current artifacts in place of the recorded dates. Compare against a quiescent source or a source at the backup cutoff; a concurrent write can invalidate an exact comparison. Record artifact IDs, timings, matches, and cleanup. Stop on errors or unexplained differences; do not record a pass until every check succeeds. Never print or retain secrets from the scratch copies.

## PostgreSQL logical dump

On `vmpi05`, COM-9979 runs `pg_dumpall --clean | gzip -9` nightly at 02:00 host time, writing `/srv/backups/pg/dump/<date>.sql.gz` and weekly hard links under `weekly/`. Run as root using PG 15.20 from `/opt/pg15`. Reserve port 55432 and use this loopback-only `trust` instance only when untrusted local users/processes cannot connect.

```bash
(
  set -euo pipefail
  umask 077
  source /etc/data-host/credentials.env
  pg=/opt/pg15/bin
  d=/tmp/com9980_pg_restore
  db=scratch_restore_20261222
  scratch=(-h 127.0.0.1 -p 55432 -U restore)
  live='host=127.0.0.1 port=5432 user=postgres sslmode=require'
  mkdir -m 0700 "$d"
  trap 'if runuser -u postgres -- "$pg/pg_ctl" -D "$d" status >/dev/null 2>&1; then
    runuser -u postgres -- "$pg/pg_ctl" -D "$d" -m fast -w stop || exit 1
  fi; rm -rf -- "$d"' EXIT
  chown postgres:postgres "$d"
  runuser -u postgres -- "$pg/initdb" -D "$d" -U restore --auth=trust \
    --encoding=UTF8 --locale=en_US.UTF-8
  cat >> "$d/postgresql.conf" <<'EOF'
port = 55432
listen_addresses = '127.0.0.1'
unix_socket_directories = '/tmp'
ssl = off
archive_mode = off
EOF
  runuser -u postgres -- "$pg/pg_ctl" -D "$d" -l "$d/drill.log" -w start
  "$pg/psql" -X "${scratch[@]}" -d postgres -v ON_ERROR_STOP=1 <<SQL
CREATE ROLE postgres;
CREATE ROLE linkwarden;
CREATE ROLE paperless;
CREATE ROLE infisical;
CREATE DATABASE linkwarden;
CREATE DATABASE paperless;
CREATE DATABASE infisical;
CREATE DATABASE $db;
SQL
  time gzip -dc /srv/backups/pg/dump/2026-12-22.sql.gz |
    "$pg/psql" -X "${scratch[@]}" -d "$db" -v ON_ERROR_STOP=1

  export PGPASSWORD="${POSTGRES_PASSWORD:?Missing PostgreSQL credential}"
  count_sql=$(cat <<'SQL'
SELECT format('SELECT %L, count(*) FROM %I.%I;', n.nspname || '.' || c.relname,
              n.nspname, c.relname)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
ORDER BY n.nspname COLLATE "C", c.relname COLLATE "C"
\gexec
SQL
  )
  for name in linkwarden paperless infisical postgres; do
    PGOPTIONS='-c default_transaction_read_only=on' \
      "$pg/psql" -XAt -v ON_ERROR_STOP=1 -d "$live dbname=$name" \
      <<< "$count_sql" > "$d/live.counts"
    "$pg/psql" -XAt "${scratch[@]}" -v ON_ERROR_STOP=1 -d "$name" \
      <<< "$count_sql" > "$d/scratch.counts"
    diff -u "$d/live.counts" "$d/scratch.counts"
    live_hash=$("$pg/pg_dump" --schema-only --no-owner --no-privileges -d "$live dbname=$name" |
      grep -vE '^\\(un)?restrict ' | sha256sum)
    scratch_hash=$("$pg/pg_dump" --schema-only --no-owner --no-privileges "${scratch[@]}" -d "$name" |
      grep -vE '^\\(un)?restrict ' | sha256sum)
    printf '%s: live %s; scratch %s\n' "$name" "$live_hash" "$scratch_hash"
    test "$live_hash" = "$scratch_hash"
  done
  "$pg/dropdb" "${scratch[@]}" "$db"
)
```

**2026-12-22:** Restore rc=0; 10.987s restore, 19s with initialization and verification. PostgreSQL counts matched: `pgbench_accounts` 1,000,000, `pgbench_branches` 10, `pgbench_history` 7,387, `pgbench_tellers` 100. Linkwarden, Paperless, and Infisical had no user tables. After removing random `\restrict` / `\unrestrict` lines, schema hashes matched for each app DB (`a3951fa688d6d2ae9169909f8fbae13de9da552bee5495c157bf60923d0bf10d`) and for `postgres` (`6d601be7dfb74a8eb54555d274350ee313a3761530ba8776aa70bbb94a1c4ad7`).

## PostgreSQL WAL replay / PITR

Run as root on `vmpi05` with primary `archive_mode=on`. Reserve port 55433. The base backup uses the primary's local replication socket; recovery reads `/srv/backups/pg/wal` and does not archive from scratch.

```bash
(
  set -euo pipefail
  umask 077
  pg=/opt/pg15/bin
  d=/tmp/com9980_pg_pitr
  wal=/srv/backups/pg/wal
  primary=(-h /var/run/postgresql -p 5432 -U postgres)
  local_sql() { runuser -u postgres -- "$pg/psql" -XAt -v ON_ERROR_STOP=1 "$@" -d postgres; }
  test "$(local_sql "${primary[@]}" -c 'SHOW archive_mode')" = on
  test "$(local_sql "${primary[@]}" -c 'SHOW max_connections')" -le 200
  mkdir -m 0700 "$d"
  trap 'if runuser -u postgres -- "$pg/pg_ctl" -D "$d" status >/dev/null 2>&1; then
    runuser -u postgres -- "$pg/pg_ctl" -D "$d" -m fast -w stop || exit 1
  fi; rm -rf -- "$d"' EXIT
  chown postgres:postgres "$d"
  time runuser -u postgres -- "$pg/pg_basebackup" "${primary[@]}" -D "$d" -X stream -c fast
  lsn=$(local_sql "${primary[@]}" -c "SELECT pg_create_restore_point('com9980_wal_replay')")
  segment=$(local_sql "${primary[@]}" -c "SELECT pg_walfile_name('$lsn'::pg_lsn)")
  local_sql "${primary[@]}" -c 'SELECT pg_switch_wal()'
  for ((i=0; i<120; i++)); do
    if [[ -s "$wal/$segment" ]]; then break; fi
    sleep 1
  done
  test -s "$wal/$segment" || { echo "WAL not archived: $segment" >&2; exit 1; }

  cat > "$d/postgresql.conf" <<EOF
port = 55433
listen_addresses = ''
unix_socket_directories = '$d'
restore_command = 'cp /srv/backups/pg/wal/%f %p'
recovery_target_lsn = '$lsn'
recovery_target_action = 'promote'
recovery_target_timeline = 'latest'
max_connections = 200
ssl = off
archive_mode = off
EOF
  for setting in max_worker_processes max_wal_senders max_prepared_transactions max_locks_per_transaction; do
    value=$(local_sql "${primary[@]}" -c "SHOW $setting")
    printf '%s = %s\n' "$setting" "$value" >> "$d/postgresql.conf"
  done
  : > "$d/postgresql.auto.conf"
  printf 'local all postgres peer\n' > "$d/pg_hba.conf"
  touch "$d/recovery.signal"
  chown postgres:postgres "$d/"{postgresql.conf,postgresql.auto.conf,pg_hba.conf,recovery.signal}
  time {
    runuser -u postgres -- "$pg/pg_ctl" -D "$d" -l "$d/drill.log" -w start
    recovery=t
    for ((i=0; i<30; i++)); do
      recovery=$(local_sql -h "$d" -p 55433 -U postgres -c 'SELECT pg_is_in_recovery()')
      if [[ $recovery == f ]]; then break; fi
      sleep 1
    done
    test "$recovery" = f
  }
  count=$(local_sql -h "$d" -p 55433 -U postgres -c 'SELECT count(*) FROM pgbench_accounts')
  printf 'pgbench_accounts=%s\n' "$count"
  test "$count" = 1000000  # 2026-12-22 baseline; use the expected count at the new target.
  grep -E 'restored log file .* from archive' "$d/drill.log"
  grep -F 'archive recovery complete' "$d/drill.log"
)
```

**2026-12-22:** Base backup 1.632s; archived segments `00000001000000000000001A` and `00000001000000000000001B` replayed; promote 0.408s (~3s total). `pg_is_in_recovery()` returned `f`, `pgbench_accounts` was 1,000,000, both recovery log messages were present, and the scratch directory was removed.

## Mnemosyne SQLite snapshot

`microservices/mnemosyne-backup` writes a snapshot and mirrors it to `/data/datahost`, the `vmpi05:/srv/backups/mnemosyne` NFS export for nodes `.104/.106/.107` (UID/GID `1000`). Trigger the job, then copy its mirror into scratch. Use the job-log hash and compare actual table counts with the pod's live DB opened read-only.

```bash
(
  set -euo pipefail
  umask 077
  d=$(mktemp -d /tmp/com9980_mnemosyne.XXXXXX)
  job=com9980-restore-drill
  trap 'rm -rf -- "$d"' EXIT
  kubectl -n microservices create job --from=cronjob/mnemosyne-backup "$job"
  trap 'rm -rf -- "$d"; kubectl -n microservices delete job "$job"' EXIT
  kubectl -n microservices wait --for=condition=complete --timeout=10m "job/$job"
  kubectl -n microservices logs "job/$job" | tee "$d/job.log"
  read -r mirror bytes sha < <(sed -nE \
    's/.*mnemosyne-backup mirror=\/data\/datahost\/(mnemosyne-[0-9]{8}\.db) size=([0-9]+) sha256=([0-9a-f]{64}).*/\1 \2 \3/p' \
    "$d/job.log" | tail -n 1)
  cat > "$d/counts.py" <<'PY'
import sqlite3
import sys

with sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True) as db:
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        quoted = '"' + name.replace('"', '""') + '"'
        print(name, db.execute("SELECT count(*) FROM " + quoted).fetchone()[0])
PY
  time {
    scp "vmpi05:/srv/backups/mnemosyne/$mirror" "$d/$mirror"
    test "$(wc -c < "$d/$mirror" | tr -d '[:space:]')" = "$bytes"
    printf '%s  %s\n' "$sha" "$d/$mirror" | sha256sum -c -
    test "$(sqlite3 -readonly "$d/$mirror" 'PRAGMA integrity_check;')" = ok
    python3 "$d/counts.py" "$d/$mirror" > "$d/scratch.counts"
    kubectl -n microservices exec -i deploy/mnemosyne -- python3 - /data/mnemosyne.db \
      < "$d/counts.py" > "$d/live.counts"
    diff -u "$d/live.counts" "$d/scratch.counts"
  }
)
```

**2026-12-22:** `mnemosyne-20261222.db`, 30,339,072 bytes, SHA-256 `18fe02e1e624e729695a44d11814de85089c1ac8a1dbfa031b2acceecee92a06` matched the job log and pod snapshot source. Integrity `ok`; scratch copy, integrity, and counts took 6.9s. Counts matched: issues 10,320; issue_comments 3,005; issue_history 43,253; issue_labels 11,723; seq 1; users 0.

## k3s-server-backup (S3)

Download and extract privately; do not start a k3s server. Count each kine key's latest revision only when not deleted. Use the recovered admin kubeconfig and `server/tls/client-admin.*` for read-only live count checks; remove all recovered credentials on exit.

```bash
(
  set -euo pipefail
  umask 077
  d=$(mktemp -d /tmp/com9980_k3s.XXXXXX)
  trap 'rm -rf -- "$d"' EXIT
  state="$d/server/db/state.db"
  kubectl -n backups get cronjob k3s-server-backup -o jsonpath='{.spec.schedule}{"\n"}'
  time {
    aws s3 cp s3://completeautomate-media/backups/k3s-server/2026-12-21/k3s-server-backup.tar.gz "$d/archive.tar.gz"
    tar -xzf "$d/archive.tar.gz" -C "$d"
    test "$(sqlite3 -readonly "$state" 'PRAGMA integrity_check;')" = ok
  }
  sqlite3 -readonly "$state" 'SELECT k.name FROM kine k JOIN
    (SELECT max(id) AS id FROM kine GROUP BY name) latest USING (id)
    WHERE k.deleted = 0;' > "$d/active.keys"
  wc -l < "$d/active.keys"
  export KUBECONFIG="$d/server/cred/admin.kubeconfig"
  cluster=$(kubectl config view --minify -o jsonpath='{.contexts[0].context.cluster}')
  admin=$(kubectl config view --minify -o jsonpath='{.contexts[0].context.user}')
  tls="$d/server/tls"
  kubectl config set-cluster "$cluster" --server=https://192.168.10.104:6443 \
    --certificate-authority="$tls/server-ca.crt" --embed-certs=true
  kubectl config set-credentials "$admin" --client-certificate="$tls/client-admin.crt" \
    --client-key="$tls/client-admin.key" --embed-certs=true
  failed=0
  while read -r resource prefix; do
    backup=$(awk -v prefix="/registry/$prefix/" 'index($0, prefix)==1 {n++} END {print n+0}' "$d/active.keys")
    live=$(kubectl get "$resource" -A --no-headers | wc -l | tr -d '[:space:]')
    printf '%s: backup=%s live=%s\n' "$resource" "$backup" "$live"
    case "$resource" in
      pods|jobs|replicasets) ;;
      *) if [[ $backup != "$live" ]]; then failed=1; fi ;;
    esac
  done <<'EOF'
namespaces namespaces
deployments deployments
services services/specs
configmaps configmaps
secrets secrets
cronjobs cronjobs
pvc persistentvolumeclaims
pv persistentvolumes
networkpolicies networkpolicies
serviceaccounts serviceaccounts
clusterroles clusterroles
clusterrolebindings clusterrolebindings
roles roles
rolebindings rolebindings
ingress ingress
statefulsets statefulsets
pods pods
jobs jobs
replicasets replicasets
EOF
  test "$failed" = 0
)
```

**2026-12-22:** Archive 45,059,092 bytes; download, extract, and integrity `ok` in 37.408s. Active kine rows: 3,240. Stable counts matched: namespaces 27, deployments 51, services 69, configmaps 91, secrets 72, cronjobs 24, PVCs 25, PVs 45, networkpolicies 43, serviceaccounts 100, clusterroles 119, clusterrolebindings 100, roles 27, rolebindings 29, ingress 24, statefulsets 7. Dynamic counts (backup/live): pods 90/86, jobs 13/9, replicasets 306/312. Schedule readback: `schedule: 0 2 * * *`.

## restic host backup (local + S3)

Repos: `/srv/backups/restic` and `s3:s3.amazonaws.com/completeautomate-media/backups/restic`. Run as root on `vmpi05`. Credentials are in `/etc/data-host/backup.env` (0600, not committed; Infisical pending). Restore from S3 and compare sorted, relative-path SHA-256 manifests. Check the latest monthly `restic check` result for both repos.

```bash
(
  set -euo pipefail
  umask 077
  set -a
  source /etc/data-host/backup.env
  set +a
  d=/tmp/com9980_restic_restore
  mkdir -m 0700 "$d"
  trap 'rm -rf -- "$d"' EXIT
  time restic -r "${RESTIC_REPOSITORY_S3:?Missing S3 repository}" restore latest --target "$d"
  manifest() { (cd "$1" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum); }
  for path in /srv/backups/pg /var/lib/valkey /etc/data-host; do
    manifest "$path" > "$d/live.sha256"
    manifest "$d$path" > "$d/scratch.sha256"
    cmp -s "$d/live.sha256" "$d/scratch.sha256" || { echo "Manifest differs: $path" >&2; exit 1; }
    printf '%s: MATCH (%s files)\n' "$path" "$(wc -l < "$d/scratch.sha256" | tr -d '[:space:]')"
  done
  journalctl --no-pager -u datahost-restic-check.service -n 60
)
```

**2026-12-22:** S3 snapshot `bbdbdcc0` at 20:13:24 +0800 restored in 12.332s (93 files/dirs, 162.985 MiB). Manifests matched for PG (15 files), Valkey (4), and data-host config (5). Monthly `restic check` was clean on both repos.

## Paperless originals

Originals are not in host restic. Select the `homelab-backup` S3 date prefix as `PAPERLESS_DATE` and restore only `media` from the PVC tar. Compare against `/usr/src/paperless/media` in `paperless-web`.

```bash
(
  set -euo pipefail
  umask 077
  : "${PAPERLESS_DATE:?Set PAPERLESS_DATE to the selected S3 YYYY-MM-DD prefix}"
  pvc=paperless-paperless-data-pvc-450531f1-f0a9-4d2f-bd1e-bd7509205f19
  d=$(mktemp -d /tmp/com9980_paperless.XXXXXX)
  trap 'rm -rf -- "$d"' EXIT
  time {
    aws s3 cp "s3://completeautomate-media/backups/$PAPERLESS_DATE/pvc/$pvc.tar.gz" "$d/pvc.tar.gz"
    tar -xzf "$d/pvc.tar.gz" -C "$d" "$pvc/media"
    (cd "$d/$pvc/media" && find . -type f -exec sha256sum {} +) |
      LC_ALL=C sort > "$d/scratch.sha256"
    kubectl -n paperless exec deploy/paperless-web -- sh -c \
      'cd /usr/src/paperless/media && find . -type f -exec sha256sum {} +' |
      LC_ALL=C sort > "$d/live.sha256"
    test -s "$d/scratch.sha256"
    diff -u "$d/live.sha256" "$d/scratch.sha256"
    wc -l < "$d/scratch.sha256"
  }
)
```

**2026-12-22:** 9.237s; 39 files; manifest diff rc=0 (exact match).

## RTO / RPO summary

Recorded in COM-9977 on 2026-12-22. **RTO:** PG dump 19s total (10.987s restore), WAL PITR ~3s, restic S3 12.332s, Mnemosyne 6.9s, k3s 37.408s, Paperless 9.237s; ~88s serial.

**RPO:** Daily schedule target ≤24h (PG dump 02:00, restic 02:30, Mnemosyne 03:00 HKT, k3s 02:00, homelab-backup 03:00). WAL PITR target ≤60s (`archive_timeout`, not an end-to-end guarantee). Measured ages at 12:15Z: PG dump 16m27s, WAL 3m57s, Mnemosyne 8m29s, restic 2m00s, k3s 18h15m, Paperless tar 17h04m. The measured WAL age exceeded the 60s target; a successful replay does not establish that the RPO was met.

**Cleanup:** Removed both scratch PostgreSQL instances and their databases, `/tmp/com9980_pg_pitr`, `/tmp/com9980_restic_restore`, and scratch k3s/Paperless/Mnemosyne directories, including the recovered kubeconfig and certs.
