# Paperless data-host cutover (COM-9983)

The 2026-12-22 cutover was gated on the COM-9980 restore drill passing. The manifest change was [PR #343](https://github.com/vimalmenon/homelab-army/pull/343), squash `7665d64dc53bc27330d96fa08c231b20973a607b`.

- Deployment `paperless/paperless-web` uses `PAPERLESS_DBHOST=192.168.10.111` and `PAPERLESS_DBSSLMODE=require`. `PAPERLESS_DBPASS` and `PAPERLESS_REDIS` come from Secret `paperless-external`, keys `postgres_password` and `redis_url`. `PAPERLESS_SECRET_KEY` still comes from `paperless-secrets`. Node affinity restricts the pod to gigabit nodes `homelab02` and `homelab03`.
- Data host `vmpi05`: PostgreSQL 15.20 (`/opt/pg15`), database `paperless` owned by role `paperless`, with `sslmode=require`; Valkey 9.2.2 on port 6379 with `requirepass`, using logical DB 1 (`redis://:<host VALKEY_PASSWORD>@192.168.10.111:6379/1`). The password comes from root-only `/etc/data-host/credentials.env` and is never committed or printed. `ufw` allows ports 5432 and 6379 only from `192.168.10.0/24`.
- This cleanup PR removes the verified-retired in-cluster StatefulSets and Services from `services/paperless/kustomization.yaml`. Their manifests are unreferenced but remain in the repo and Git history. Bound PVCs `data-paperless-db-0`, `data-paperless-redis-0`, `paperless-postgres`, `paperless-redis`, and `paperless-data` are retained for rollback.

## Cutover procedure (repeatable)

1. Quiesce application writes before taking the final dump and keep them paused until the switch. With `pipefail` enabled and `umask 077`, dump from `paperless-db-0` (the in-cluster superuser is `paperless`):

   ```sh
   kubectl -n paperless exec paperless-db-0 -- pg_dump -U paperless -d paperless --clean --if-exists | gzip > paperless-pre-cutover.sql.gz
   ```

   The 2026-12-22 cutover dump was 1,493,240 bytes, SHA-256 `52609f88db92eb438632a8e5d05e6c63b556aab628c378834322820c11e519e7` (used for the restore and rollback dry-run). The retained rollback dump was re-taken from the retained `data-paperless-db-0` PVC after StatefulSet retirement to guarantee the host copy: 1,493,772 bytes, SHA-256 `2b8674479b4d1e6f03e523f0488ef7f40ed1583436cc5125476839d6b526aca6` (same static data: 14 documents; `documents_paperlesstask` 25,233 because the task log is volatile), stored root-owned mode `0600` at `/srv/backups/pg/paperless-cutover/paperless-pre-cutover.sql.gz` on `vmpi05` (inside restic-backed `/srv/backups/pg`). Source: PostgreSQL 16.16, 29 MB, 77 public tables, only the `plpgsql` extension. Observed row counts: `documents_document` 14, `auth_user` 3, `documents_tag` 6, `documents_document_tags` 12, `django_migrations` 251, `documents_paperlesstask` 25,224 (volatile task log), `auditlog_logentry` 75; all others 0.
2. Reset the target only after confirming it has no live traffic and preserving any writes you need. Connect as `postgres` over TLS loopback (`host=127.0.0.1 dbname=postgres sslmode=require`) and run these statements outside a transaction:

   ```sql
   DROP DATABASE IF EXISTS paperless WITH (FORCE);
   CREATE DATABASE paperless OWNER paperless;
   REVOKE ALL ON DATABASE paperless FROM PUBLIC;
   GRANT CONNECT, TEMPORARY ON DATABASE paperless TO paperless;
   ```

   Reconnect to `dbname=paperless` over TLS loopback and run:

   ```sql
   REVOKE CREATE ON SCHEMA public FROM PUBLIC;
   GRANT USAGE, CREATE ON SCHEMA public TO paperless;
   ```
3. In namespace `paperless`, create temporary Secret `com9983-host-db` with the host's `PAPERLESS_DB_PASSWORD` and temporary Pod `com9983-pg-restore` (`postgres:16-alpine`, with `PGPASSWORD` sourced from that Secret). With `pipefail` enabled, restore over TLS:

   ```sh
   gzip -dc paperless-pre-cutover.sql.gz | kubectl -n paperless exec -i com9983-pg-restore -- psql "host=192.168.10.111 port=5432 dbname=paperless user=paperless sslmode=require" -v ON_ERROR_STOP=1
   ```

   On 2026-12-22, the restore exited 0 in 9.098s over TLSv1.3 from cluster node `192.168.10.106`. All 77 tables were owned by `paperless`; 76/77 row counts matched the source snapshot. The only difference was `documents_paperlesstask` (25,225 vs. 25,224; later 25,227), because the in-cluster worker was still logging tasks. Static data counts matched.
4. Create `paperless-external` imperatively in namespace `paperless` using protected `0600` files with no trailing newline. Set `postgres_password` to the host's `PAPERLESS_DB_PASSWORD` and `redis_url` to `redis://:<url-encoded VALKEY_PASSWORD>@192.168.10.111:6379/1`. Remove the temporary files without printing their contents.
5. Deploy PR #343 and wait for `kubectl -n paperless rollout status deployment/paperless-web`. The pod scheduled on `homelab03` and logged `Connected to redis://:***@192.168.10.111:6379/1`. There were no pending DB migrations; Paperless-ngx v3.6.3 finished init in about 96s, logged `Starting granian`, and reached Ready 1/1. `PAPERLESS_DBSSLMODE` emitted deprecation warning W001 but was honored; use `PAPERLESS_DB_OPTIONS` in a future update.
6. Verification on 2026-12-22 used the internal service via `kubectl port-forward` because the public ingress is behind Authelia:
   - Created a temporary DRF token for admin user ID 3 in the host DB; no token remained after the final check. `GET /api/documents/?page_size=3` returned count 14. `?query=Acknowledgment` returned 3 documents: PR Acknowledgment, Filing of Tax Return, and Rental Agreement.
   - Uploaded `com9983-verify-upload.txt` via `POST /api/documents/post_document/`, yielding task `eb9f3b1f-2e5c-4c1f-b40d-6879cb95c291`. The consumer logged `Task documents.tasks.consume_file[...] received`, `Consuming com9983_verify_upload.txt`, `ConsumeTaskPlugin completed with: {'document_id': 16}`, and `succeeded in 4.9947s`. Task status was `success`; document 16 (`com9983_verify_upload`) contained `zebra-4711`, and the host document count rose to 15.
   - `?query=zebra-4711` and `?query=cobalt-mango` each returned only document 16; the existing search still returned 3. The detail check reported `content_has_phrase True`.
   - Valkey DB 1 returned `PONG` after authentication and `DBSIZE 0` before cutover. After app startup and consumption, DB 1 had 6 keys (`_kombu.binding*`, `celery-task-meta-...`), confirming Paperless/Celery rebuilt queues and cache from empty.
   - `PGSSLMODE=require psql -h 192.168.10.111 -U paperless -d paperless -c '\dt'` listed all 77 tables owned by `paperless`.
7. Rollback dry run on 2026-12-22:
   - Temporarily set Argo CD self-heal to `false` on parent `apps`, then child `paperless`. Patched the Deployment to `PAPERLESS_REDIS=redis://paperless-redis.paperless.svc.cluster.local:6379`, `PAPERLESS_DBHOST=paperless-db.paperless.svc.cluster.local`, `PAPERLESS_DBPASS` from `paperless-secrets` (key `postgres_password`), and `PAPERLESS_DBSSLMODE=prefer`. After rollout, logs showed `[init-db-wait] Connected to PostgreSQL`, `Connected to Redis broker` and broker `redis://:***@paperless-redis...`; the in-cluster `documents_document` count was 14.
   - Reset the host DB per step 2 and restored the pre-cutover dump through the cluster pod over TLS. The restore exited 0 in 8.515s; counts matched the dump exactly (`ROLLBACK_COUNTS_MATCH_DUMP`), test document ID 16 was absent, and the temporary API token was removed (token count 0).
   - Flipped forward to `paperless-external`, `192.168.10.111`, and `require`. The new pod on `homelab03` was Ready 1/1 and logged `Connected to redis://:***@192.168.10.111:6379/1`. Host counts: 14 documents, 3 users, 0 tokens; final `Acknowledgment` search returned 3. Both self-heal settings were restored to `true`, and Argo CD was Synced at `7665d64`.
8. Delete the temporary Pod `com9983-pg-restore`, Secret `com9983-host-db`, and scratch kubeconfig, certificate, and token files. Keep the pre-cutover dump root-owned at `0600` on the data host. After verification, remove the in-cluster StatefulSets and Services from Kustomize (this PR); keep the PVCs.

## Rollback after in-cluster removal

Quiesce writes and back up the host DB before switching; the retained in-cluster DB does not contain post-cutover writes. Re-add `postgres-service.yaml`, `postgres-statefulset.yaml`, `redis-service.yaml`, and `redis-statefulset.yaml` to `services/paperless/kustomization.yaml` using the retained manifests (or retrieve them from Git history). Sync with Argo CD and wait for `paperless-db` and `paperless-redis`; they reattach `data-paperless-db-0` and `data-paperless-redis-0`.

If post-cutover writes must carry over, restore a current host dump into the in-cluster DB before bringing the app back. Switch the Deployment to the in-cluster settings in step 7, wait for rollout, and verify DB, broker, and document access. Prefer a Git change; if patching live, suspend self-heal as in step 7 and restore it after Git and live state agree.

If the host received writes and must be reset to the pre-cutover state, preserve any needed writes first, then reset and restore the pre-cutover dump using steps 2 and 3. The dump and retained PVCs are the rollback safety net.

## Infisical note (pending)

`paperless-external` is an imperative Kubernetes Secret. Infisical project `complete-automate-hpj-t`, environment `prod`, still has the old in-cluster `PAPERLESS-SECRETS_postgres_password` and no external Valkey URL key. Add external Paperless DB password and Valkey URL keys, then add an `InfisicalSecret` for `paperless-external` (or extend the existing template). Confirm Infisical manages the Secret before retiring the imperative copy. Until then, do not delete `paperless-external` or rely on Infisical sync for it.
