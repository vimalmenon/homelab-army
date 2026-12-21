# Cloudflare Tunnel

The cloudflared tunnel is **not a Kubernetes resource**. It runs as a systemd
service on the control-plane node, in **remote-managed mode**: cloudflared
authenticates with a token and Cloudflare serves the ingress configuration from
its own store. There is no local config file in play at runtime.

**Runtime:** `cloudflared-tunnel.service` with `--token`, on `homelab01`

**Config source:** Cloudflare (`source: cloudflare` on the API), currently
19 ingress rules — 18 hostnames (including the Complete Automate preview at
`home.completeautomate.com`) plus the catch-all `http_status:404`.

## Files in this directory

| File | Role |
| --- | --- |
| `config.yml` | **Reference copy only.** Nothing applies it. Kept for reading and diffing. |
| `sync-tunnel-config.py` | Proves `config.yml` matches the live tunnel, or regenerates it. |
| `clusterrole.yaml` | `cloudflared` ClusterRole — exists in the cluster, unused, leftover from an earlier k8s deployment attempt. |
| `clusterrolebinding.yaml` | The corresponding ClusterRoleBinding. |

## config.yml is a mirror, not a source of truth

Because the tunnel is API-managed, every host added or removed through the
dashboard or API changes the live config and **not** this file. It drifts
silently, and a stale reference is worse than no reference: it looks
authoritative and isn't. It had already drifted to 17 hosts against 19 live
before this script existed.

```bash
./sync-tunnel-config.py --check    # exit 0 in sync, 1 on drift, 2 if it cannot check
./sync-tunnel-config.py --write    # regenerate config.yml from the live tunnel
./sync-tunnel-config.py --quiet    # exit code only, for scripting
```

The check compares `hostname -> service` for every rule, in order, plus the
catch-all — not just the hostname list. That distinction matters: a rule whose
`service:` line is mis-indented parses as a duplicate key (YAML takes the last
one), so the host list can match while a host is actually routed to
`http_status:404` and the catch-all has silently disappeared. The script
reports that case as `malformed` as well as showing the wrong service.

`--write` preserves the header (tunnel name, credentials path) and the rule
order Cloudflare returns, since cloudflared evaluates rules in order.

Token resolution: the `tunnel-sync/cloudflare-token` secret first (the same
credential cert-manager uses), then `$CLOUDFLARE_API_TOKEN` as a fallback for
running off this host. A malformed env token is not preferred, because one that
returns 400 for every call is worse than useless.

## Automatic drift check

Drift is reported by the weekly homelab health check (Saturdays 09:00) in the
`TUNNEL REFERENCE CONFIG` section, by running `--check`. That report is where
this is read, so a Kubernetes CronJob that only wrote to its own logs would add
nothing.

The health script is `~/.hermes/scripts/homelab-health.py`.

## Credentials (NOT committed)

- `~/.cloudflared/011a9625-236e-42dc-b716-e5de75390eaa.json` — tunnel credential
- `~/.cloudflared/cert.pem` — origin cert
- `tunnel-sync/cloudflare-token` secret — API token used by cert-manager and by
  `sync-tunnel-config.py`

`~/.cloudflared/config.yml` on this host is a **stale leftover** from the
pre-remote-mode setup: 14 hostnames pointing at `192.168.128.200`, which is the
old subnet (the cluster is `192.168.10.x` now). It is not read by anything.
Delete it or ignore it, but do not treat it as current.
