# Authelia session Redis -> shared Valkey (COM-9985)

Authelia 4.38.19 (image pinned to `authelia/authelia:4.38`) stays at exactly one replica. Storage is local SQLite; two replicas cause a redirect loop. The cutover was gated on the COM-9980 restore drill. Pods are pinned to gigabit nodes `homelab02` and `homelab03`.

Before cutover, Authelia used in-memory sessions (no `session.redis` block). The in-cluster `authelia/redis` Deployment (`redis:7-alpine`, `--save 60 1 --appendonly no`, PVC `redis-data`) was idle with zero keys and was retired in this PR.

## Configuration

- Shared Valkey runs on vmpi05 at `192.168.10.111:6379`. Logical DB 1 is for Paperless, DB 2 for Infisical, and DB 3 for Authelia. Valkey has AOF enabled (`appendonly yes`, `appendfsync everysec`) and `requirepass` from host credentials. `ufw` allows port 6379 only from `192.168.10.0/24`.
- Authelia sets `session.redis.host: 192.168.10.111`, `port: 6379`, `database_index: 3`, and `password: REPLACED_BY_ENV_VAR_session_redis_password`. `AUTHELIA_SESSION_REDIS_PASSWORD` overrides the placeholder from key `password` in the imperative Secret `authelia/authelia-valkey`. Its value comes from `VALKEY_PASSWORD` in the root-only `/etc/data-host/credentials.env` and was never printed or committed.
- Authelia 4.38 requires `session.redis.database_index`. Using `session.redis.database` fails startup with `configuration key not expected: session.redis.database`. The password follows the existing `REPLACED_BY_ENV_VAR_session_secret` / `AUTHELIA_SESSION_SECRET` pattern. The session, reset-password JWT, and storage encryption secrets (`SESSION_SECRET`, `JWT_SECRET`, `ENCRYPTION_KEY`) are unchanged.

## Verification (2026-12-22)

The temporary test user `com9985verify` was added to the live `users.yml` only, with a known Argon2id hash and membership in `admins`. Neither its hash nor its password was printed. The original admin-only `users.yml` was restored with the admin hash untouched.

| Check | Result |
| --- | --- |
| Login and forward auth | `POST /api/firstfactor` returned 200, set a session cookie, and returned `{"status":"OK","data":{"redirect":"https://n8n.completeautomate.com"}}`. With that cookie, `GET https://auth.completeautomate.com/api/verify` and `X-Original-URL: https://secrets.completeautomate.com/` returned 200 with `remote-user: com9985verify`, `remote-groups: admins`, and `remote-name: COM-9985 Verify`. `GET https://secrets.completeautomate.com/` returned 200 with title `Infisical`. |
| SSO scope | No `identity_providers.oidc` clients are configured, so the verified SSO flow was `/api/verify` forward auth and protected-app login, not OIDC. Future OIDC clients would use the same session provider. |
| Authelia pod restart | After deleting the pod, `authelia-5d8745dd98-bp2kc` was Ready 1/1. The same cookie returned 200 from `/api/verify` with `remote-user: com9985verify` and 200 from the protected app. Valkey DB 3 `DBSIZE` was 2 before and after the restart. |
| Valkey restart | Ran `systemctl restart valkey-server` on vmpi05. The service was `active`, `PING` returned `PONG`, and DB 3 `DBSIZE` was 2 before and after restart. The same cookie returned 200 from `/api/verify` with `remote-user: com9985verify` and 200 from the protected app. `CONFIG GET appendonly appendfsync` returned `yes` and `everysec`. |
| Final cleanup | Removed the test user, restored the live ConfigMap to admin-only users with `session.redis`, and flushed DB 3 after the test. Final pod `authelia-77cf5464dc-nq9bz` was Ready 1/1 on `homelab02`. The [login page](https://auth.completeautomate.com/?rd=https%3A%2F%2Fsecrets.completeautomate.com%2F&rm=GET) returned 200 (`Login - Authelia`); unauthenticated `https://secrets.completeautomate.com/` returned 302 to Authelia. The config check confirmed `session.redis {host: 192.168.10.111, port: 6379, database_index: 3, password: <redacted env ref>}`, admin present, test user absent. |

Switching from in-memory sessions to Valkey invalidated existing in-memory sessions once; users had to sign in again. Evidence: `valkey-cli -n 3 DBSIZE` before and after restarts, Authelia `/api/verify` logs and headers, protected-app HTTP 200 responses, and Authelia login logs. No secret values were printed.

## Retirement and rollback

The PR removed the Redis Deployment, Service, and PVC from `kustomization.yaml`. ArgoCD pruned Deployment `authelia/redis` and Service `authelia/redis`. PVC `authelia/redis-data` (finalizer `completeautomate.com/protect-deletion`, zero Redis keys) was released and deleted after confirming Authelia no longer referenced it. The manifests remain unreferenced in Git for rollback.

To restore in-memory sessions, revert the Authelia ConfigMap and Deployment changes, removing the `session.redis` block and `AUTHELIA_SESSION_REDIS_PASSWORD`. Sessions will again be lost on pod restart. Alternatively, re-add `deployment-redis.yaml`, `service-redis.yaml`, and `pvc-redis-data.yaml` from Git and point `session.redis` at `redis:6379` without a password. The old PVC was empty and has been deleted. Keep the `authelia-valkey` Secret until it is no longer needed for rollback.

## Infisical follow-up (pending)

`authelia-valkey` is an imperative Secret. Infisical project `complete-automate-hpj-t`, environment `prod`, has 32 keys and no `VALKEY` or `REDIS` password key. Add the host Valkey password key in Infisical and create an `InfisicalSecret` for `authelia-valkey` (or extend `authelia-secrets`). Verify sync before retiring the imperative Secret; until then, do not delete `authelia-valkey`.
