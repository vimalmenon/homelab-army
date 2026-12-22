# Backup wiring (COM-9979)

## Host backups

On `vmpi05` (`192.168.10.111`), PostgreSQL has `archive_mode=on` and `archive_timeout=60`. Its `archive_command` writes WAL to `/srv/backups/pg/wal`.

`datahost-pg-dump.timer` runs nightly at 02:00 host time. It runs `pg_dumpall --clean | gzip -9` to produce `/srv/backups/pg/dump/<date>.sql.gz`, with a weekly hard link at `/srv/backups/pg/dump/weekly/<ISO-week>.sql.gz`. It retains 7 daily and 4 weekly dumps, logs the path, size, and SHA-256, and exits non-zero if PostgreSQL is unreachable or the new dump is smaller than the previous one.

`datahost-restic-backup.timer` runs nightly at 02:30 host time. It backs up these paths to both the local repo `/srv/backups/restic` and the off-host repo `s3:s3.amazonaws.com/completeautomate-media/backups/restic`:

- `/srv/backups/pg`
- `/var/lib/valkey`
- `/etc/data-host`
- `/etc/postgresql/15/main`
- `/etc/valkey`
- `/etc/systemd/system/valkey-server.service`
- `/etc/systemd/system/postgresql@15-main.service.d`
- `/etc/sysctl.d/99-data-host.conf`
- `/etc/ssh/sshd_config.d/99-com9978-hardening.conf`
- `/etc/ufw`

`datahost-restic-check.timer` runs `restic check` on both repos at 03:30 host time on the first of each month.

Host backup credentials (AWS credentials and `RESTIC_PASSWORD`) are stored in `/etc/data-host/backup.env`, owned by `root:root` with mode `0600`. Infisical provisioning is pending. Never commit credential values.

## Mnemosyne NFS mirror

`microservices/mnemosyne-backup` still runs at `0 3 * * *` (`Asia/Hong_Kong`) and writes its SQLite snapshot to its existing PVC at `/data/backups`. It also mirrors that snapshot to the NFS export mounted at `/data/datahost`. The host directory `/srv/backups/mnemosyne` is owned by UID/GID `1000`. The export is read-write only for the cluster nodes `192.168.10.104`, `192.168.10.106`, and `192.168.10.107`; UFW allows `2049/tcp` only from those three nodes.

The job logs the local snapshot path and the verified mirror path, size, and SHA-256. It exits non-zero if the mount is absent, the new snapshot is smaller than the previous mirrored snapshot, or the copy's size or SHA-256 differs from the source.

## Unchanged cluster jobs

Both jobs run in the `backups` namespace with `RETENTION_DAYS=30` and use the same `aws-dynamo-creds` Secret shape.

| CronJob | Schedule | Targets |
| --- | --- | --- |
| `backups/k3s-server-backup` | `0 2 * * *` | `s3://completeautomate-media/backups/k3s-server/<date>/k3s-server-backup.tar.gz` |
| `backups/homelab-backup` | `0 3 * * *` | `s3://completeautomate-media/backups/<date>/pvc/<pvc>.tar.gz` and `s3://completeautomate-media/backups/<date>/k8s-dump.tar.gz` |

## Failure visibility

Inspect the Jobs created by the CronJobs for `Failed` status. The existing `kube_job_status_failed{namespace="backups", job_name=~".*homelab-backup.*"}` alert is unchanged; it does not cover the Mnemosyne job in `microservices`.

On the host, backup services exit non-zero on failure. Use `systemctl --failed` to find failed units and journald to inspect their logs.

This wiring is not a restore drill. The restore drill is tracked in COM-9980.
