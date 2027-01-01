## vmpi01 (192.168.10.113) - Kafka Data Host

`vmpi01` is a second RISC-V data host running Apache Kafka for event streaming. Like vmpi05, it runs RevyOS (Debian sid base) on riscv64 with 4 CPUs, 16 GB RAM, and 116 GB eMMC.

### Apache Kafka 3.7.0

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

**Notes:**
- k3s-agent was removed from this host (previously attempting to connect to wrong network)
- Kafka is configured as a single-node cluster (no replication)
- Suitable for development/testing workloads, not production HA

---

# vmpi05 data host handover (COM-9978)

Operational runbook (monitoring, alerts, host failure, disk growth, upgrade and credential rotation): [runbook.md](runbook.md).

Mnemosyne local-disk storage verification (COM-9986): [mnemosyne-local-disk.md](mnemosyne-local-disk.md).

`vmpi05` (`192.168.10.111`) is the external PostgreSQL and Valkey host. It runs RevyOS (Debian sid base) on riscv64 with 4 CPUs, 15.8 GB RAM, and 111 GB eMMC.

## PostgreSQL

PostgreSQL 15.20 listens on `*`, port `5432`. Connect with `postgresql://<role>:<password>@192.168.10.111:5432/<db>?sslmode=require`. TLS uses the self-signed `/etc/postgresql/15/main/server.crt` (CN `vmpi05`; SANs `DNS:vmpi05`, `DNS:vmpi05.local`, `DNS:vmpi05.homelab.local`, `IP:192.168.10.111`). The key is owned by `postgres:postgres`, mode `0600`. `sslmode=require` requires encryption but does not by itself verify the server's identity. `verify-full` requires pinning the signing CA or self-signed certificate in the client trust store; no CA bundle is mounted yet.

**Version deviation:** COM-9977 specified PostgreSQL 17 + pgvector 0.8.0. The installed major stays at 15, with pgvector 0.8.1. The distro package, 15.3 (`15.3-0+deb12u1`), has an OpenSSL 3.2+ BIO incompatibility: with system OpenSSL 3.3.2, TLS handshakes crash with `SSL SYSCALL error: Success` / `Socket operation on non-socket`. Upstream fixed this in 15.6 by using BIO `app_data`. To meet the TLS and SCRAM requirements, 15.20 was built from the official source tarball against system OpenSSL 3.3.2 into `/opt/pg15`. A systemd override on `postgresql@15-main.service` runs it against the existing `/var/lib/postgresql/15/main` data directory. Use `/opt/pg15/bin` for `psql`, `pg_ctl`, and `pg_config`.

pgvector 0.8.1 was built from source against the PG 15 headers with `make PG_CONFIG=/usr/lib/postgresql/15/bin/pg_config OPTFLAGS=""` because RISC-V GCC rejects `-march=native`. The library and extension files were installed into `/opt/pg15/lib/postgresql` and `/opt/pg15/share/postgresql/extension`, respectively; the contrib extensions `pg_stat_statements`, `pgcrypto`, and `pg_trgm` were built from the same 15.20 source tree against `/opt/pg15/bin/pg_config`.

`/etc/postgresql/15/main/conf.d/99-data-host.conf` sets:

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

`pg_hba.conf` allows only local peer, loopback SCRAM, and cluster-node `/32` rules for `postgres` and each app role to its same-name database. The node sources are `homelab01` (`192.168.10.104/32`), `homelab03` (`192.168.10.106/32`), and `homelab02` (`192.168.10.107/32`). There is no `192.168.10.0/24` or LAN replication rule in `pg_hba.conf`.

`linkwarden`, `paperless`, and `infisical` each own their same-name database and have `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`. `PUBLIC` has neither `CONNECT` nor `CREATE` on these databases. Each has `vector` 0.8.1, `pg_stat_statements` 1.10, `pgcrypto` 1.3, and `pg_trgm` 1.6.

## Credentials and cutover

Credentials are generated on the host and kept in `/etc/data-host/credentials.env` (`root:root`, `0600`). Never commit them or enter them into shell history. The `postgres` superuser password has been rotated (the leaked value was replaced); rotate it again after the first migration as planned.

Cutover stories should provision these keys in Infisical project `complete-automate-hpj-t`, environment `prod`, along with a database URL for each app. Infisical is the intended secret store, but the values are currently held only in the host root-only credentials file; this lane has no Infisical admin token, so Infisical provisioning remains a pending handover step:

- `DATA_HOST_POSTGRES_SUPERUSER_PASSWORD`
- `DATA_HOST_LINKWARDEN_DB_PASSWORD`
- `DATA_HOST_PAPERLESS_DB_PASSWORD`
- `DATA_HOST_INFISICAL_DB_PASSWORD`
- `DATA_HOST_VALKEY_PASSWORD`

See [Kubernetes Secret shapes](kubernetes-secrets.example.yaml) for workload mappings. Use each app's own database role, not the superuser. Percent-encode URI credentials as needed.

## Valkey and restic

Valkey 9.2.2 was built from the official release tarball into `/usr/local/bin` because RevyOS has no Valkey package. `valkey-server.service` is enabled. `/etc/valkey/valkey.conf` (`root:valkey`, `0640`) binds `192.168.10.111` and `127.0.0.1` on port `6379`, with `protected-mode yes`, `requirepass` from the host credentials, and `appendonly yes` (`appendonlydir` under `/var/lib/valkey`). `/etc/sysctl.d/99-data-host.conf` sets `vm.overcommit_memory=1`.

Connect with `redis://:<password>@192.168.10.111:6379/<db>`. Valkey has no TLS; bind addresses and UFW restrict access, but traffic is not encrypted.

Restic 0.20.0 is the official `linux/riscv64` release binary at `/usr/local/bin/restic`.

## Host hardening

UFW is active with default deny incoming, allow outgoing, and deny routed. Only `22/tcp`, `5432/tcp`, and `6379/tcp` are allowed from `192.168.10.0/24`; PostgreSQL further restricts LAN clients via `pg_hba.conf`. `iperf3.service` is stopped, disabled, and masked, with no listener on `5201`.

`/etc/ssh/sshd_config.d/99-com9978-hardening.conf` sets `PasswordAuthentication no`, `KbdInteractiveAuthentication no`, `PermitRootLogin prohibit-password`, and `PubkeyAuthentication yes`. The `debian` account has two entries in `authorized_keys`.

## Verification

| Command | Recorded result |
| --- | --- |
| `/opt/pg15/bin/psql "host=127.0.0.1 port=5432 dbname=linkwarden user=linkwarden sslmode=require" -W`, then `\conninfo` | Verified TLSv1.3 + SCRAM-SHA-256 via the loopback SCRAM rule; supply the password at the prompt. |
| `SELECT extversion FROM pg_extension WHERE extname='vector';` | `0.8.1`. |
| `REDISCLI_AUTH=<password> /usr/local/bin/valkey-cli -h 192.168.10.111 -p 6379 PING` | `PONG`; unauthenticated PING returns `NOAUTH Authentication required.` |
| `/usr/local/bin/restic version` | `0.20.0`. |
| `sudo ufw status verbose` | Active, with the defaults and LAN rules above. |
| `ss -ltn` | No `5201` listener. |
| `sudo systemctl restart postgresql`, then `sudo reboot` | PostgreSQL and Valkey active and data intact after reboot. Use `systemctl is-active postgresql@15-main.service valkey-server.service` and reconnect to check. |

This lane's shell cannot exec into pods. During QA/cutover, run the `psql` check from a hestia pod against `192.168.10.111` with the app credentials and `sslmode=require`. Confirm PostgreSQL sees one of the three allowed cluster-node source IPs (for example, with `SELECT inet_client_addr();`).
