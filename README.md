![Status](https://img.shields.io/badge/status-operational-brightgreen)
![K3s](https://img.shields.io/badge/k3s-v1.35.5%2Bk3s1-ff69b4)
![ARM](https://img.shields.io/badge/arch-ARM64-red)

# 🏠 homelab-army — GitOps for my Raspberry Pi k3s Cluster

> **"My Pis are soldiers, ArgoCD is the general, GitHub is HQ."**

homelab-army is a GitOps-powered Kubernetes cluster running on three Raspberry Pis with **k3s** and **ArgoCD**. Every manifest, every config, every deployment — it all lives here. Change the repo, and the cluster follows suit.

## 🖥️ Hardware

| Hostname     | Role          | IP            |
|--------------|---------------|---------------|
| `homelab01`  | Control-plane | 192.168.10.104 |
| `homelab02`  | Worker        | 192.168.10.107 |
| `homelab03`  | Worker        | 192.168.10.106 |
| `hermes`     | Helper host (Ansible control node — not in the cluster) | 192.168.10.105 |

k3s version is pinned in `ansible/inventory/group_vars/all.yml` (`k3s_version`). Node roles and addresses are the source of truth in `ansible/inventory/hosts.ini`.

## 🚀 What's Deployed

The App-of-Apps at `apps/kustomization.yaml` registers every ArgoCD `Application` below (39 apps). One additional app, **kokoro**, lives in `argocd/kokoro-app.yaml`.

### Microservices (`microservices` namespace — built by [micro-army](https://github.com/vimalmenon/micro-army))

| Service | Application | Description |
|---|---|---|
| 🗄️ **Clio** | `apps/clio.yaml` | DynamoDB gateway — structured app/service data |
| 🪣 **Atlas** | `apps/atlas.yaml` | S3 file storage |
| 📬 **Iris** | `apps/iris.yaml` | Email delivery |
| 💬 **Angelos** | `apps/angelos.yaml` | Contact form intake (`messages.completeautomate.com`) |
| 🏛️ **Hestia** | `apps/hestia.yaml` | Admin API backend (`hestia.completeautomate.com`) |
| 📨 **Hermes** | `apps/hermes.yaml` | Telegram messaging |
| 🔮 **Pythia** | `apps/pythia.yaml` | Lead oracle (DeepSeek + DynamoDB) |
| 🧠 **Sophia** | `apps/sophia.yaml` | Compatibility proxy (RAG moved to rag-orchestrator) |
| 🕐 **Horae** | `apps/horae.yaml` | Cron-job registry |
| 🗃️ **Mnemosyne** | `apps/mnemosyne.yaml` | Issue store — COM backlog (SQLite, node-local) |
| 🦉 **Athena** | `apps/athena.yaml` | Wiki (`wiki.completeautomate.com`) |
| 🎵 **Orpheus** | `apps/orpheus.yaml` | YouTube service (`youtube.homelab.local`) |
| 📸 **Argus** | `apps/argus.yaml` | Screenshot library (Atlas + Clio) |
| 🔍 **rag-orchestrator** | `apps/rag-orchestrator.yaml` | RAG & LLM orchestration |
| 🖥️ **Helios** | `apps/helios.yaml` | Admin dashboard (image built by [vimalmenon/web](https://github.com/vimalmenon/web)) |
| 🌐 **Complete Automate preview** | `apps/completeautomate-preview.yaml` | Static preview of completeautomate.com (`home.completeautomate.com`; image built by [vimalmenon/web](https://github.com/vimalmenon/web)) |
| 🕸️ **Arachne** | `apps/arachne.yaml` | Syncs ingresses → Cloudflare tunnel (own `arachne` namespace) |

### Platform & infrastructure

| Service | Application | Description |
|---|---|---|
| 🛡️ **Authelia** | `apps/authelia.yaml` | SSO & 2FA (single replica — SQLite) |
| 📈 **Grafana Stack** | `apps/grafana-stack.yaml` | kube-prometheus-stack (Prometheus + Grafana + alerting) |
| 🌍 **MetalLB** | `apps/metallb.yaml` | Bare-metal load balancer (IP pool in `infrastructure/metallb`) |
| 💾 **NFS Provisioner** | `apps/nfs-provisioner.yaml` | Dynamic NFS storage |
| 🔐 **cert-manager** | `apps/cert-manager.yaml` | TLS certs (Helm chart) |
| 📜 **cluster-issuer** | `apps/cluster-issuer.yaml` | Let's Encrypt prod/staging issuers |
| 🎟️ **wildcard-cert** | `apps/wildcard-cert.yaml` | `*.completeautomate.com` wildcard cert (kube-system) |
| 🧱 **network-policies** | `apps/network-policies.yaml` | Per-namespace NetworkPolicies (35 policies / 8 namespaces) |
| 🔑 **secrets** | `apps/secrets.yaml` | Self-hosted Infisical (Postgres + Redis) |

### Apps & tools

| Service | Application | Description |
|---|---|---|
| 🔐 **Vaultwarden** | `apps/vaultwarden.yaml` | Bitwarden-compatible password manager |
| 📊 **Uptime Kuma** | `apps/uptime-kuma.yaml` | Status dashboard (`status.completeautomate.com`) |
| 🌐 **NetAlertX** | `apps/netalertx.yaml` | Network device discovery |
| 🤖 **n8n** | `apps/n8n.yaml` | Workflow automation |
| 🛡️ **Pi-hole** | `apps/pihole.yaml` | DNS sinkhole (`pihole.homelab.local` — internal only) |
| 📽️ **Slides** | `apps/slides.yaml` | Presentation server |
| 📄 **Paperless** | `apps/paperless.yaml` | Document management (`documents.completeautomate.com`) |
| 🔖 **Linkwarden** | `apps/linkwarden.yaml` | Bookmark manager (`bookmarks.completeautomate.com`) |
| 🔖 **bookmarks** | `apps/bookmarks.yaml` | nginx front for Linkwarden |
| 🧭 **Semaphore** | `apps/semaphore.yaml` | Ansible Semaphore UI (`ops.completeautomate.com`) |
| 🚨 **bad-request-report** | `apps/bad-request-report.yaml` | Daily Prometheus+Loki report → Telegram |
| 🗣️ **kokoro** | `argocd/kokoro-app.yaml` | Local TTS (`kokoro-fastapi`) |

### Backups

| Service | Application | Description |
|---|---|---|
| 💾 **homelab-backup** | `apps/homelab-backup.yaml` | PVC data + k8s manifests → S3 (daily 3am) |
| 💾 **k3s-server-backup** | `apps/k3s-server-backup.yaml` | k3s DB + TLS + token → S3 (daily 2am) |

### Not in the App-of-Apps

- **hermes-monitoring** (`services/hermes-monitoring/`) — node_exporter endpoints + dashboard for the Hermes Pi. No ArgoCD `Application`; applied manually.
- **loki** (`services/loki/`) — Grafana Loki *datasource* only. Loki and Promtail themselves are Helm releases managed outside GitOps.

## 📁 Repo Structure

```git
homelab-army/
├── .gitignore
├── README.md
├── bootstrap.sh              # One-shot cluster bootstrap
├── ansible/                  # k3s install, hardening, node join
├── argocd/
│   ├── install.yaml          # ArgoCD installation manifest (v3.4.3 snapshot)
│   ├── ingress.yaml          # ArgoCD ingress (argocd.completeautomate.com)
│   ├── pvc-redis.yaml        # Redis PVC for ArgoCD
│   ├── kokoro-app.yaml       # kokoro Application (not in App-of-Apps)
│   ├── linkwarden-app.yaml   # (legacy duplicate of apps/linkwarden.yaml)
│   └── pythia-app.yaml       # (legacy duplicate of apps/pythia.yaml)
├── apps/
│   ├── kustomization.yaml    # App-of-Apps listing (39 apps)
│   └── *.yaml                # One ArgoCD Application per service
├── bootstrap/
│   └── apps.yaml             # Root Application (points at apps/)
├── docs/                     # Network docs, plans, reviews
├── infrastructure/
│   ├── cloudflare/           # ClusterRole / tunnel config (remote-managed mirror)
│   ├── metallb/              # IP pool + L2 advertisement
│   ├── namespaces.yaml       # Cluster namespaces
│   ├── network-policies/     # Per-namespace NetworkPolicies
│   ├── nfs-provisioner/      # NFS client provisioner
│   └── storage-classes.yaml  # nfs-client + local-path storage classes
├── scripts/                  # Helper scripts
├── tools/                    # Subdomain add/delete automation + docs
└── services/                 # Per-service Kustomize configs (38 dirs)
```

## ⚡ Quick Start

### Prerequisites

- A k3s cluster up and running
- `kubectl` configured to point at your cluster

### Bootstrap

```bash
git clone https://github.com/vimalmenon/homelab-army.git
cd homelab-army
chmod +x bootstrap.sh
./bootstrap.sh
```

The script:

1. Installs ArgoCD into the `argocd` namespace
2. Waits for ArgoCD to be ready
3. Applies the ingress configuration
4. Creates the root Application (`bootstrap/apps.yaml`), which syncs everything else

### First Login

```bash
kubectl -n argocd get secret argocd-initial-admin-secret \
  -o jsonpath='{.data.password}' | base64 -d
```

Then open `https://argocd.completeautomate.com` and log in as `admin`.

### Manual App Sync (if needed)

```bash
kubectl apply -f bootstrap/apps.yaml
```

## 🪖 The Army Metaphor

This cluster runs on the philosophy of **CICD — Continuous Integration, Continuous Deployment**:

| Concept | Army Analogy |
|---------|-------------|
| Raspberry Pis | Soldiers in the field |
| k3s | Squad organization |
| ArgoCD | The General (issues orders) |
| GitHub | HQ (where orders come from) |
| Kustomize/Helm | Standard-issue equipment |
| Service manifests | Battle plans |
| Sync policy | Patrol schedule |

> "In ArgoCD we trust. The cluster follows the repo. The repo is the truth."

---

## 📋 Tasks & Roadmap

| Status | Task | Notes |
|--------|------|-------|
| ✅ | **Ansible k3s cluster setup** | Multi-node k3s from scratch — `ansible/` |
| ✅ | **Vaultwarden** | `vault.completeautomate.com` |
| ✅ | **Uptime Kuma** | `status.completeautomate.com` |
| ✅ | **Hermes Pi monitoring** | node_exporter scraped by Prometheus + Grafana dashboard |
| ✅ | **Homelab backup** | PVC + manifests → S3 (3am), k3s server DB → S3 (2am), verified every 4h |
| ✅ | **Tunnel Sync** | Arachne syncs ingresses → Cloudflare tunnel |
| ✅ | **Network Policies** | 35 policies across 8 namespaces |
| ✅ | **Secrets management** | Self-hosted Infisical |
| ✅ | **Microservices** | clio, atlas, iris, angelos, hestia, hermes, pythia, sophia, horae, mnemosyne, athena, orpheus, argus, rag-orchestrator, completeautomate-preview |
| ⬜ | **Resource limits** | n8n and Pi-hole missing resource constraints |
| ⬜ | **PodDisruptionBudgets** | Authelia, Grafana, Traefik lack PDBs |

---

## 🌐 Public URLs

| Service | URL | Auth |
|---------|-----|------|
| ArgoCD | `argocd.completeautomate.com` | Authelia SSO |
| Authelia | `auth.completeautomate.com` | Direct |
| Helios (admin) | `admin.completeautomate.com` | Google (Cognito) |
| Complete Automate preview | `home.completeautomate.com` | None (public preview) |
| Complete Automate production | `completeautomate.com` | None (public; GitHub Pages, on-demand release) |
| Hestia | `hestia.completeautomate.com` | None (Cloudflare) |
| Angelos | `messages.completeautomate.com` | Public form |
| Athena (wiki) | `wiki.completeautomate.com` | Authelia SSO |
| Linkwarden | `bookmarks.completeautomate.com` | Authelia SSO |
| Paperless | `documents.completeautomate.com` | Authelia SSO |
| n8n | `n8n.completeautomate.com` | Authelia SSO |
| NetAlertX | `netalertx.completeautomate.com` | Authelia SSO |
| Semaphore | `ops.completeautomate.com` | Authelia SSO |
| Infisical | `secrets.completeautomate.com` | Authelia SSO |
| Slides | `slides.completeautomate.com` | Authelia SSO |
| Uptime Kuma | `status.completeautomate.com` | Authelia SSO |
| Vaultwarden | `vault.completeautomate.com` | Authelia SSO |

Internal-only (`.homelab.local`, not reachable from the internet):

| Service | URL |
|---------|-----|
| Pi-hole | `pihole.homelab.local` |
| Mnemosyne | `mnemosyne.homelab.local` |
| Orpheus | `youtube.homelab.local` |
| Grafana | `grafana.homelab.local` |

> Grafana's public ingress is disabled in `services/grafana-stack/values.yaml` (`ingress.enabled: false`); it is reachable at `grafana.homelab.local`.

## Complete Automate: preview vs production

**Preview (`home.completeautomate.com`)** rolls out on every green CI run on `main` in [vimalmenon/web](https://github.com/vimalmenon/web). The preview image workflow builds a native ARM64 image, `ghcr.io/vimalmenon/web-completeautomate-preview:<commit sha>` (no `:latest`), and bumps `newTag` in [the preview kustomization](services/completeautomate-preview/kustomization.yaml). ArgoCD syncs nginx behind Traefik and the Cloudflare tunnel. The preview is public: Traefik redirects HTTP to HTTPS with `authelia-add-https` and applies `completeautomate-preview-security-headers`, without Authelia forward auth.

**Production (`completeautomate.com`)** changes only when the web repo's **Release completeautomate** workflow is run on demand (`workflow_dispatch`, `ref` defaults to `main`). It runs lint, TypeScript checks, and the build, then pushes `apps/completeautomate/out` to the `deploy` branch of `vimalmenon/completeautomate.github.io` for GitHub Pages. Merging to `main` does not release `completeautomate.com`; `vimalmenon.com` still auto-publishes on green CI via `deploy.yml`.

**Promote to production:** Run the workflow for the preview SHA or tag. Omit `-f ref=...` to release `main`.

```bash
gh workflow run "Release completeautomate" --repo vimalmenon/web -f ref="<sha-or-tag>"
curl -s https://completeautomate.com/version.json
curl -fsS https://completeautomate.com/ | grep -oE '<title>[^<]*</title>'
```

After the release finishes, confirm the expected version and page title. **Production rollback:** rerun the release workflow with an earlier ref or SHA. **Preview rollback:** restore an earlier `newTag` SHA and commit and push to `main`, or revert the bump commit and push; ArgoCD syncs the restored pin.

The web repo uses `COMPLETEAAUTOMATE_DEPLOY_KEY` for production Pages and `HOMELAB_DEPLOY_KEY` for image workflows that update `homelab-army`.

## 🔐 Google (Cognito) Auth

Single sign-in across the web apps is **AWS Cognito** — user pool `krishivmenon`
(`us-east-1`) with **Google** as the identity provider. One pool, three app
clients, all with Google enabled.

### Which apps have Google sign-in

| App | URL / service | Backend | Auth check |
|-----|---------------|---------|------------|
| ✅ Admin dashboard | `admin.completeautomate.com` | hestia | `require_admin` → `Admin` group |
| ✅ Wiki | `wiki.completeautomate.com` (athena) | athena | `require_user` (write routes) |
| ✅ Marketing site | `completeautomate.com` | — | Cognito Hosted UI (`AuthContext`) |
| ⬜ Portfolio | `vimalmenon.com` | — | none |

### Cognito app clients

| Client | Used by |
|--------|---------|
| `admin-completeautomate` | Admin dashboard |
| `wiki-completeautomate` | Wiki (athena) |
| `krishivmenon` | Unmapped — personal app? (has `phone` scope) |

### Scopes checklist (per-app authorization)

- [ ] Create a Cognito **resource server** (e.g. `https://api.completeautomate.com`)
- [ ] Define scopes — one per app (`admin`, `wiki`, `personal`)
- [ ] Add each scope to its app client's `AllowedOAuthScopes`
- [ ] Frontend: request the scope (Amplify / Next.js config)
- [ ] Backend: verify the `scope` claim in addition to the group

## 🔑 Secrets Management

Secrets use **self-hosted Infisical** (`secrets.completeautomate.com`) with
Kubernetes auth. `InfisicalSecret` CRs in `services/secrets/infisical-secrets.yaml`
sync secrets into the cluster.

| Managed secret | Namespace | Used By |
|----------------|-----------|---------|
| `aws-dynamo-creds` | microservices | clio, atlas, backups |
| `email-smtp-creds` | microservices | iris |
| `grafana-admin` | monitoring | Grafana |
| `vaultwarden-secrets` | vaultwarden | Vaultwarden |
| `n8n-secret` | n8n | n8n |
| `paperless-secrets` | paperless | Paperless |
| `authelia-secrets` | authelia | Authelia |
| `linkwarden-secrets` | linkwarden | Linkwarden |
| `semaphore-secrets` | semaphore | Semaphore |
| `hestia-secrets` | microservices | Hestia |
| `cloudflare-token` | arachne, cert-manager, microservices | Arachne (Cloudflare tunnel) |
| `telegram-bot-creds` | microservices, bad-request-report | Hermes, bad-request-report |
| `pihole-secret` | default | Pi-hole |
| `youtube-oauth` | microservices | Orpheus |
| `messages-admin-auth` / `messages-auth-secret` | microservices | Angelos |

## 🏗️ Adding a New Service

Every service follows the same GitOps pipeline. Reference the **Hestia** deployment for a complete example → [`services/hestia/README.md`](services/hestia/README.md)

| Step | What | Where |
||---|---|---|
| 1 | Create k8s manifests | `services/<name>/deployment.yaml`, `service.yaml`, `ingress.yaml`, `kustomization.yaml` |
| 2 | Register ArgoCD app | `apps/<name>.yaml` — points `source.path` at `services/<name>/` |
| 3 | List in App-of-Apps | Add `- <name>.yaml` to `apps/kustomization.yaml` |
| 4 | Add DNS | Cloudflare CNAME record → tunnel UUID (proxied) |
| 5 | Document | Update "What's Deployed", "Repo Structure", "Public URLs" tables + service-level README |
| 6 | Push & verify | ArgoCD auto-syncs; Arachne refreshes tunnel config |

### DNS Setup

1. Go to Cloudflare dashboard → DNS → `completeautomate.com`
2. Add a **CNAME** record: `<name>` → `011a9625-236e-42dc-b716-e5de75390eaa.cfargotunnel.com`
3. Ensure **Proxied** (orange cloud) is ON
4. Verify: `dig <name>.completeautomate.com @1.1.1.1` returns Cloudflare edge IPs

### Service-Level README

Each service directory should have its own `README.md` documenting:
- What it does and its stack
- Live endpoints and their URLs
- DNS records and how they were configured
- k8s manifest structure
- Environment variables and their sources
- Monitoring hooks (health probes, metrics, logs)

See [`services/hestia/README.md`](services/hestia/README.md) as a template.

### Automation Scripts (`tools/`)

For a faster path through steps 1–5, the [`tools/`](tools/README.md) directory provides:

- **[`add-subdomain.sh`](tools/add-subdomain.sh)** — Creates k8s manifests, registers the ArgoCD Application, adds the Cloudflare DNS CNAME, and appends the tunnel ingress route.
- **[`adding-new-subdomains.md`](tools/adding-new-subdomains.md)** — Full manual reference with API calls, example manifests, and a common-issues troubleshooting table.

Both are documented in [`tools/README.md`](tools/README.md).

## 🔗 Related Repos

- **[micro-army](https://github.com/vimalmenon/micro-army)** — Source code & Dockerfiles for the microservices (clio, atlas, iris, angelos, hestia, hermes, pythia, sophia, horae, mnemosyne, athena, orpheus, argus, rag-orchestrator, agora, arachne). CI pushes to `ghcr.io/vimalmenon/micro-army/*`.
- **[web](https://github.com/vimalmenon/web)** — Frontend apps: admin dashboard (Helios), marketing site, portfolio. The admin image is pushed to `ghcr.io/vimalmenon/web-admin`.

---

[^kr]: kube-router runs with `--run-firewall=false` after a v2.10.0 ipset bug made policy enforcement unstable. See [`docs/network/kube-router.md`](docs/network/kube-router.md) for the full incident log.

Built with 🫘 and 🥧 on a kitchen table somewhere.
