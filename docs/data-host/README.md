# Data Hosts Overview

RISC-V data hosts running RevyOS (Debian sid base) on riscv64 with 4 CPUs, 16 GB RAM, and ~110-120 GB eMMC.

| Host | IP | Purpose | Services |
|------|-----|---------|----------|
| vmpi05 | 192.168.10.111 | Primary data host | PostgreSQL 15.20, Valkey 9.2.2 |
| vmpi01 | 192.168.10.113 | Secondary data host | Kafka 3.7.0, Zookeeper |

---

# vmpi01 (192.168.10.113) - Kafka Data Host

`vmpi01` is a second RISC-V data host running Apache Kafka for event streaming. It runs RevyOS on riscv64 with 4 CPUs, 16 GB RAM, and 116 GB eMMC.

## Apache Kafka 3.7.0

Kafka 3.7.0 (Scala 2.13) is installed at `/opt/kafka`. The installation includes Zookeeper for coordination.

**Services:**

| Service | Port | Status |
|---------|------|--------|
| Kafka | 9092 | `systemctl status kafka` |
| Zookeeper | 2181 | `systemctl status zookeeper` |

**Configuration:**
- Installation path: `/opt/kafka`
- Data directory: `/var/lib/kafka` (default)
- Logs: `/opt/kafka/logs`
- Config: `/opt/kafka/config/server.properties`
- **Important:** `advertised.listeners=PLAINTEXT://192.168.10.113:9092` (set to IP, not hostname, so external clients can resolve)

**Working commands:**

```bash
# Produce message
echo "message" | /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server localhost:9092 --topic <topic-name>

# Consume messages
/opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 --topic <topic-name> --from-beginning

# List topics
/opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list

# Create topic
/opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --create --topic <topic-name> --partitions 1 --replication-factor 1
```

**Tested operations:**

| Test | Result |
|------|--------|
| Create topic | ✅ `test-topic` created |
| Produce message | ✅ "Test from RISC-V" published |
| Consume message | ✅ Message received successfully |

**Systemd services:**

```bash
# Start/stop/restart
sudo systemctl start kafka zookeeper
sudo systemctl stop kafka zookeeper
sudo systemctl restart kafka

# Check status
sudo systemctl status kafka zookeeper
```

## Kafka UI

Web UI for managing Kafka topics, messages, and consumers.

**Access:** https://kafka.completeautomate.com

**Deployment:** Managed by ArgoCD (`apps/kafka-ui.yaml`)
- Chart: `provectus/kafka-ui` v0.7.2
- Namespace: `microservices`
- Connected to: `vmpi01:9092`

**Features:**
- Browse topics & messages
- View consumer groups
- Monitor cluster health
- Create/delete topics
- View partition details

## Notes

- k3s-agent was removed from this host (previously attempting to connect to wrong network)
- Kafka is configured as a single-node cluster (no replication)
- Suitable for development/testing workloads, not production HA

---

# vmpi05 (192.168.10.111) - Primary Data Host

Operational runbook (monitoring, alerts, host failure, disk growth, upgrade and credential rotation): [runbook.md](runbook.md).

Mnemosyne local-disk storage verification: [mnemosyne-local-disk.md](mnemosyne-local-disk.md).

`vmpi05` is the external PostgreSQL and Valkey host. It runs RevyOS on riscv64 with 4 CPUs, 15.8 GB RAM, and 111 GB eMMC.

## PostgreSQL 15.20

PostgreSQL 15.20 listens on `*`, port `5432`. Connect with `postgresql://<role>:***@192.168.10.111:5432/<db>?sslmode=require`.

**TLS Certificate:**
- Self-signed certificate at `/etc/postgresql/15/main/server.crt`
- CN: `vmpi05`
- SANs: `DNS:vmpi05`, `DNS:vmpi05.local`, `DNS:vmpi05.homelab.local`, `IP:192.168.10.111`
- Key owned by `postgres:postgres`, mode `0600`

**Version Note:** Built from source (15.20) due to OpenSSL 3.2+ BIO incompatibility in distro package 15.3. Located at `/opt/pg15`. Use `/opt/pg15/bin` for `psql`, `pg_ctl`, and `pg_config`.

**Configuration** (`/etc/postgresql/15/main/conf.d/99-data-host.conf`):

| Setting | Value |
| --- | --- |
| `shared_buffers` | `4GB` |
| `work_mem` | `16MB` |
| `maintenance_work_mem` | `512MB` |
| `effective_cache_size` | `10GB` |
| `wal_compression` | `on` (`pglz`) |
| `max_connections` | `200` |
| `password_encryption` | `scram-sha-256` |
| `ssl` | `on` |
| `shared_preload_libraries` | `pg_stat_statements` |

**Databases and Roles:**

| Database | Role | Extensions |
|----------|------|------------|
| linkwarden | linkwarden | vector 0.8.1, pg_stat_statements, pgcrypto, pg_trgm |
| paperless | paperless | vector 0.8.1, pg_stat_statements, pgcrypto, pg_trgm |
| infisical | infisical | vector 0.8.1, pg_stat_statements, pgcrypto, pg_trgm |

All roles: `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`

**pg_hba.conf access:**
- Local peer
- Loopback SCRAM
- Cluster nodes: `homelab01` (192.168.10.104/32), `homelab03` (192.168.10.106/32), `homelab02` (192.168.10.107/32)

## Valkey 9.2.2

Built from source to `/usr/local/bin`. `valkey-server.service` is enabled.

**Configuration:**
- Config: `/etc/valkey/valkey.conf` (`root:valkey`, `0640`)
- Bind: `192.168.10.111` and `127.0.0.1:6379`
- `protected-mode yes`, `appendonly yes`
- AOF directory: `/var/lib/valkey`
- Sysctl: `vm.overcommit_memory=1`

**Connection:** `redis://:<password>@192.168.10.111:6379/<db>`

**Note:** No TLS; access restricted by bind addresses and UFW.

## Backup (restic)

Restic 0.20.0 at `/usr/local/bin/restic` (official linux/riscv64 release).

## Host Hardening

**UFW:** Active, default deny incoming. Allowed from `192.168.10.0/24`:
- `22/tcp` (SSH)
- `5432/tcp` (PostgreSQL)
- `6379/tcp` (Valkey)

**SSH:** `PasswordAuthentication no`, `PubkeyAuthentication yes`

## Credentials

Stored in `/etc/data-host/credentials.env` (`root:root`, `0600`). Also in Infisical project `complete-automate-hpj-t`, environment `prod`:

- `DATA_HOST_POSTGRES_SUPERUSER_PASSWORD`
- `DATA_HOST_LINKWARDEN_DB_PASSWORD`
- `DATA_HOST_PAPERLESS_DB_PASSWORD`
- `DATA_HOST_INFISICAL_DB_PASSWORD`
- `DATA_HOST_VALKEY_PASSWORD`

See [Kubernetes Secret shapes](kubernetes-secrets.example.yaml) for workload mappings.

## Verification Commands

| Command | Expected Result |
| --- | --- |
| `/opt/pg15/bin/psql "host=127.0.0.1 port=5432 dbname=linkwarden user=linkwarden sslmode=require" -c '\conninfo'` | TLSv1.3 + SCRAM-SHA-256 |
| `SELECT extversion FROM pg_extension WHERE extname='vector';` | `0.8.1` |
| `valkey-cli -h 192.168.10.111 -p 6379 -a <password> PING` | `PONG` |
| `restic version` | `0.20.0` |
| `sudo ufw status verbose` | Active with LAN rules |
| `systemctl is-active postgresql@15-main.service valkey-server.service` | `active active` |

---

## Related Documentation

- [Runbook](runbook.md) - Monitoring, alerts, failure recovery, disk growth, upgrades
- [Mnemosyne Local Disk](mnemosyne-local-disk.md) - Local storage verification
- [Kubernetes Secrets Example](kubernetes-secrets.example.yaml) - Secret mappings for workloads
- [Infisical Cutover](infisical-cutover.md) - Secret migration to Infisical
