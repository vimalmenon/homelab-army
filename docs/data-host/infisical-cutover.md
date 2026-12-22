# Infisical data-host cutover (COM-9984)

Completed 2026-12-22 at approximately 21:54 HKT, following the announced 21:35-21:50 HKT maintenance window (`COM-9984#c2026-12-22T13:33:44.297268+00:00`). The cutover was gated on the COM-9980 restore drill.

## Configuration

- Keep the image pinned to `infisical/infisical:v0.161.9`, never `:latest`.
- `secrets/infisical-secrets` is a static bootstrap Secret, not managed by an InfisicalSecret. Only `db_connection_uri` and `redis_url` changed. `root_encryption_key`, `auth_secret`, `encryption_key`, `site_url`, and `postgres_password` were verified byte-identical before and after. KMS and root encryption key handling did not change: `kms_root_config` (1 row), `kms_keys` (8), and `internal_kms` (4) were copied intact.
- PostgreSQL 15.20 runs on vmpi05; the `infisical` database is owned by role `infisical`. Valkey uses logical DB 2 at `redis://:<VALKEY_PASSWORD>@192.168.10.111:6379/2`; the password comes from root-only `/etc/data-host/credentials.env`. Never commit or print secrets.
- PostgreSQL uses a self-signed certificate (CN `vmpi05`; DNS SANs `vmpi05`, `vmpi05.local`, `vmpi05.homelab.local`; IP SAN `192.168.10.111`). Infisical's Node `pg` rejected `sslmode=require` and `verify-ca`: the certificate is self-signed, and connecting by IP caused Node to check the hostname `localhost`. Mount the public certificate from ConfigMap `secrets/datahost-pg-ca` at `/etc/ssl/certs/datahost-pg.crt`, map `vmpi05.homelab.local` to `192.168.10.111` with pod `hostAliases`, and use:
  ```
  DB_CONNECTION_URI=postgresql://infisical:<password>@vmpi05.homelab.local:5432/infisical?sslmode=verify-full&sslrootcert=%2Fetc%2Fssl%2Fcerts%2Fdatahost-pg.crt
  ```

## Backup and cutover

The in-cluster source was `secrets/postgres-0` (StatefulSet 1/1 after recovery), PostgreSQL 16.16 with superuser role `infisical`. `kubectl -n secrets exec postgres-0 -- pg_dump -U infisical -d infisical --clean --if-exists | gzip` produced 231,143 bytes, SHA-256 `5bf3a06fb8a2a98af49070d2b0ab1e7a0d73eb2bd67576d9552e874548a9a4e4`. The dump is root-owned, mode `0600`, at `/srv/backups/pg/infisical-cutover/infisical-pre-cutover.sql.gz` under the restic-backed `/srv/backups/pg`.

The source was 67 MB: 752 public tables, 38 non-empty, 1,319 total rows. Key counts: `organizations` 2, `projects` 4, `project_environments` 3, `secrets_v2` 38, `secret_versions_v2` 62, `secret_snapshots` 22, `secret_snapshot_secrets_v2` 341, `identities` 2, `identity_kubernetes_auths` 1, `identity_universal_auths` 1, `identity_token_auths` 1, `kms_keys` 8, `kms_root_config` 1, `internal_kms` 4, `users` 1, `memberships` 9, `infisical_migrations` 501, `auth_token_sessions` 10.

1. Announced the window, set Argo CD `apps` and `secrets` `selfHeal: false`, scaled `secrets/infisical` and `infisical-operator/infisical-secre-controller-manager` to zero, and dumped the source.
2. Reset the host `infisical` database (drop and recreate with owner `infisical`, then revoke and grant privileges on schema `public`). Restored over TLS from temporary cluster pod `com9984-pg-restore` (`postgres:16-alpine`, temporary Secret `com9984-host-db`): exit code 0 in 67.529s. Sorted row-count diff was empty across all 752 tables.
3. Patched the two bootstrap Secret keys, applied the ConfigMap, host alias, and mount, then scaled Infisical to one replica. Logs showed `PostgreSQL - Connected successfully` and `Redis successfully connected`; the operator was then scaled to one replica. SMTP still logged `connect ECONNREFUSED 127.0.0.1:587` (pre-existing port-forward/notifier configuration, unrelated to the cutover).

## Verification (2026-12-22)

API checks used `kubectl port-forward svc/infisical 18086:80` in namespace `secrets` because the public Ingress is behind Authelia.

- `GET /api/status` returned 200 with `{"message":"Ok","redisConfigured":true}`.
- `POST /api/v1/auth/kubernetes-auth/login` with machine identity `0aad2048-8669-46fa-803e-80f8b4bfbb77` and a token from `kubectl -n microservices create token infisical-service-account` returned 200 with an access token. `GET /api/v2/workspace/complete-automate-hpj-t` returned 200 for Complete Automate; `GET /api/v3/secrets/raw?...env=prod` returned 200 with 32 secrets, all non-empty. Only names were inspected; no values were printed.
- All 19 InfisicalSecret resources reported `ReadyToSyncSecrets=True`. Fresh operator logs showed `Fetched secrets via machine identity [type=KUBERNETES_AUTH_MACHINE_IDENTITY]` and `Successfully synced 32 secrets. Operator will requeue after [5m0s]`.
- Host `pg_stat_ssl` confirmed `ssl=t` and `TLSv1.3` for user `infisical` from client `192.168.10.106`. All 752 table counts still matched the source snapshot. Valkey DB 2 went from `DBSIZE 0` to 185 keys as the cache and queue rebuilt from empty.
- `https://secrets.completeautomate.com/` returned 302 to `https://auth.completeautomate.com/?rd=...`; the Authelia login page returned 200 (`Login - Authelia`; user `admin`, group `admins`, no TOTP or WebAuthn configured). The `AUTHELIA_ADMIN_PASSWORD` in Infisical did not verify against the Argon2id hash in `authelia-config` `users.yml`. This drift predated the cutover; Authelia configuration was not changed. The forward-auth redirect and login page were verified, but credential login was not performed. QA should sign in with the working Authelia password to confirm end-to-end UI login.

## Rollback dry run and safety

1. On 2026-12-22, scaled Infisical and the operator to zero, then restored the saved `db_connection_uri` (`postgres.secrets.svc.cluster.local`) and `redis_url` (`redis.secrets.svc.cluster.local`). Scaled Infisical to one replica; it became ready 1/1 and logged both successful connections. API status, Kubernetes auth login, and project lookup returned 200; all 32 secrets were readable.
2. Reset the host `infisical` database and streamed the pre-cutover dump from a cluster pod over TLS: exit code 0 in 64.814s, with all 752 table row counts matching the dump.
3. Patched the Secret back to the host URI (`vmpi05.homelab.local`, `verify-full`, `sslrootcert`) and Valkey DB 2 URL; scaled Infisical and the operator to one replica each. Infisical was ready 1/1, PostgreSQL and Redis connected, and the final status, Kubernetes auth, project and 32-secret checks passed. The operator synced 32 secrets via machine identity and all 752 host table counts matched the source.
4. Restore Argo CD `apps` and `secrets` to `selfHeal: true` after this PR is synced.

The `secrets/postgres` StatefulSet and `data-postgres-0` PVC, the `secrets/redis` Deployment and `redis-data` PVC, and the root-only dump remain available for rollback. To roll back, restore the original two bootstrap Secret keys (or restore from a saved copy), restart Infisical, and verify. If writes occurred, restore the pre-cutover dump to the host. Remove in-cluster PostgreSQL and Redis only after an observation period and QA sign-off.
