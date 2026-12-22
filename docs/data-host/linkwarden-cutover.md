# Linkwarden data-host cutover (COM-9981)

Current state after the 2026-12-22 cutover:

- Deployment `linkwarden` in namespace `linkwarden` reads `DATABASE_URL` from Secret `linkwarden-external-db`, key `database_url`. `NEXTAUTH_SECRET` and `NEXTAUTH_URL` still come from `linkwarden-secrets`. Node affinity requires `homelab02` or `homelab03` (gigabit), avoiding `homelab01` (100 Mb/s).
- External DB: `postgresql://linkwarden:<host password>@192.168.10.111:5432/linkwarden?sslmode=require` (PostgreSQL 15.20 on `vmpi05`). The host password is `LINKWARDEN_DB_PASSWORD` in root-only `/etc/data-host/credentials.env`. Never commit it.
- The in-cluster rollback is untouched: StatefulSet `linkwarden-db`, PVCs `data-linkwarden-db-0`, `linkwarden-postgres`, `linkwarden-uploads`, and Secret `linkwarden-secrets` (old `database_url` and `postgres_password`). See [rollback safety](#rollback-safety).
- Cutover manifest: [PR #341](https://github.com/vimalmenon/homelab-army/pull/341), squash `31cca33cda60ad7485e3c57a8134a17feca993c5`.

## Cutover procedure (repeatable)

1. Quiesce application writes until the switch. Dump the in-cluster DB from a shell with `pipefail` enabled and `umask 077`. The in-cluster superuser is `linkwarden`, not `postgres`.

   ```sh
   kubectl -n linkwarden exec linkwarden-db-0 -- pg_dumpall -U linkwarden | gzip > linkwarden-pre-cutover-pg_dumpall.sql.gz
   kubectl -n linkwarden exec linkwarden-db-0 -- pg_dump -U linkwarden -d linkwarden --clean --if-exists | gzip > linkwarden-pre-cutover.sql.gz
   ```

   Store both files root-only on `vmpi05` under `/srv/backups/pg/linkwarden-cutover/` (within restic-backed `/srv/backups/pg`). The 2026-12-22 `pg_dumpall` was 23,988 bytes, SHA-256 `28c40b0d5c3b0cf902b7644a66439683ce4d9113747ed554b0d3ec5914ec48a5`; the per-DB dump was 23,901 bytes, SHA-256 `25ae40b115a1e26bb1e61fc0e1ff599d1a8641498b393283c2a4a87c45fba553`. Source: 18 public tables; `Link` 27, `Collection` 9, `Tag` 3, `User` 1, `_LinkToTag` 17, `_PinnedLinks` 1, `DashboardSection` 2, `_prisma_migrations` 92; all others empty.
2. Reset the empty target on `vmpi05`. Confirm no live traffic uses it. As `postgres` over TLS loopback (`host=127.0.0.1 dbname=postgres sslmode=require`), run these as separate statements, outside a transaction:

   ```sql
   DROP DATABASE IF EXISTS linkwarden WITH (FORCE);
   CREATE DATABASE linkwarden OWNER linkwarden;
   REVOKE ALL ON DATABASE linkwarden FROM PUBLIC;
   GRANT CONNECT, TEMPORARY ON DATABASE linkwarden TO linkwarden;
   ```

   Reconnect to `dbname=linkwarden` over the same TLS connection settings, then run:

   ```sql
   REVOKE CREATE ON SCHEMA public FROM PUBLIC;
   GRANT USAGE, CREATE ON SCHEMA public TO linkwarden;
   ```
3. Restore from the cluster to verify the TLS path and `pg_hba` rules (the host sees the cluster node as the source). In namespace `linkwarden`, create temporary Secret `com9981-host-db` with the host password and temporary Pod `com9981-pg-restore` using `postgres:16-alpine`, with `PGPASSWORD` sourced from that Secret. With `pipefail` enabled, stream the per-DB dump:

   ```sh
   gzip -dc linkwarden-pre-cutover.sql.gz | kubectl -n linkwarden exec -i com9981-pg-restore -- psql "host=192.168.10.111 port=5432 dbname=linkwarden user=linkwarden sslmode=require" -v ON_ERROR_STOP=1
   ```

   On 2026-12-22, restore exited 0 in 1.351s. The connection used TLSv1.3 from pod `10.42.1.40` (node `192.168.10.106`); row counts matched the source exactly. Delete the temporary Pod and Secret after verification.
4. Create `linkwarden-external-db` imperatively. Use `LINKWARDEN_DB_PASSWORD` from `/etc/data-host/credentials.env` to build the URL above in a temporary `0600` file, with the password percent-encoded as needed and no trailing newline. Do not print or commit it. Create the Secret, then remove the file:

   ```sh
   kubectl -n linkwarden create secret generic linkwarden-external-db --from-file=database_url=/path/to/protected-url-file
   ```
5. Deploy PR #341 (external Secret and node affinity for `homelab02`/`homelab03`). Run `kubectl -n linkwarden rollout status deployment/linkwarden`. Pod logs should show Prisma at `192.168.10.111:5432`, 92 migrations found, no pending migrations, Next.js Ready, and the worker running.
6. Verification on 2026-12-22:
   - NextAuth login succeeded: fetch CSRF under `/api/v1/auth/*`, post credentials to `/api/v1/auth/callback/credentials`, then use the session cookie to confirm user ID 1. A temporary password hash was set on host DB `User` ID 1 for the drill and later restored from the dump.
   - `GET /api/v1/links/32` read an existing link. `POST /api/v1/links` created ID 33 (`COM-9981 cutover check`), visible in the authenticated dashboard (28 links) and `/collections/1`. Host DB `Link` count was 28.
   - `PGSSLMODE=require psql -h 192.168.10.111 -U linkwarden -d linkwarden -c '\dt'` listed all 18 tables owned by `linkwarden`. Pre-write counts matched the dump; only `Link` increased after the test write.
   - `/dashboard` rendered when authenticated. `/admin` redirected to `/admin/user-administration` (HTTP 200 HTML, User Administration for the owner).
   - After the rollback drill and flip forward, the pod was on `homelab03` using `192.168.10.111:5432/linkwarden?sslmode=require`. Dashboard and API showed 27 links, with the test link absent. Host counts: `Link` 27, `Collection` 9, `User` 1, `_prisma_migrations` 92.

## Rollback (documented and dry-run executed 2026-12-22)

Argo CD self-heals the Deployment, and the parent `apps` Application self-heals the child `linkwarden` Application spec. For rollback, either revert PR #341 in Git or temporarily set `spec.syncPolicy.automated.selfHeal=false` on `argocd/apps` first, then `argocd/linkwarden`, before patching the Deployment. Restore both settings to `true` after live state and Git agree.

1. Quiesce writes and preserve any post-cutover data before switching databases: the in-cluster DB does not contain those writes. Patch the Deployment's `DATABASE_URL` `secretKeyRef.name` from `linkwarden-external-db` to `linkwarden-secrets` (key remains `database_url`), or sync the Git revert. Run `kubectl -n linkwarden rollout status deployment/linkwarden`. In the drill, the pod used `linkwarden@linkwarden-db:5432/linkwarden`; DB and API showed 27 links, with ID 33 absent. The StatefulSet and PVCs were not modified.
2. If the external DB received writes and must be reset to the pre-cutover state, preserve any writes still needed before the destructive reset. As `postgres` on `vmpi05`, drop/recreate the host DB with the ownership and grants in cutover step 2. Stream `/srv/backups/pg/linkwarden-cutover/linkwarden-pre-cutover.sql.gz` through the temporary cluster pod over TLS as in step 3. In the drill, restore exited 0 in 1.260s, counts matched the dump (`Link` 27), ID 33 was absent, and the original `User` ID 1 password hash matched the dump without being printed.
3. To flip forward, restore the `linkwarden-external-db` reference (or reapply PR #341) and wait for rollout. Check the endpoint without printing credentials. The drill ended with pod `linkwarden-584474975b-qcprk` on `homelab03`, 1/1 Ready, using `192.168.10.111:5432/linkwarden?sslmode=require`; dashboard and API showed 27 links and no test link. Re-enable self-heal on both Applications.
4. Delete temporary pod `com9981-pg-restore` and Secret `com9981-host-db` if still present; remove scratch kubeconfig and certificates. This cleanup was completed in the drill.

## Infisical note (pending)

`linkwarden-external-db` was created imperatively because Infisical's PostgreSQL backend (`secrets/postgres-0`) crash-looped during NFS recovery: liveness `initialDelaySeconds: 30` was shorter than the recovery sync. The backend was recovered for the drill and the probe restored to the repo value. Read access works via the operator's Kubernetes-auth machine identity, but the project's `database_url` still points in-cluster.

Add a separate external Linkwarden URL key in project `complete-automate-hpj-t`, environment `prod`, and add an `InfisicalSecret` for `linkwarden-external-db` (or update the existing template). Confirm Infisical can manage the Secret before retiring the imperative copy. Until then, do not rely on Infisical sync for `linkwarden-external-db` or delete it.

## Rollback safety

Do not scale down or remove `statefulset/linkwarden-db`; leave PVCs `data-linkwarden-db-0`, `linkwarden-postgres`, `linkwarden-uploads`, and Secret `linkwarden-secrets` untouched until the COM-9980 restore drill is signed off and a week of clean operation has elapsed after the drill. Pre-cutover dumps remain under `/srv/backups/pg/linkwarden-cutover/` (root-owned, mode `0600`) and are included in host restic backups.
