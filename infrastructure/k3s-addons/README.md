# k3s-bundled addons: HA tweaks

k3s ships Traefik and CoreDNS as auto-applied addons. Neither lives in an ArgoCD
Application, so their HA settings are recorded here and applied out of band.

## Traefik — 2 replicas, one per node, no node pin

Applied cluster-side:

```bash
kubectl apply -f infrastructure/k3s-addons/helmchartconfig-traefik.yaml
```

- `deployment.replicas: 2`
- preferred pod anti-affinity on `kubernetes.io/hostname` (soft, so a node outage
  still lets the surviving replica schedule)
- `nodeSelector.kubernetes.io/hostname: null` clears the old single-node pin
  (Helm 3 upgrade reuses the previous release values, so the pin must be nulled
  explicitly, not just omitted)
- the Cloudflare tunnel on homelab01 targets the Traefik VIP `192.168.10.200`,
  so the ingress controller can run on any node

Check: `kubectl -n kube-system get pods -l app.kubernetes.io/name=traefik -o wide`

## CoreDNS — 2 replicas

`kubectl scale` is not durable for k3s addons (the manifest is re-applied from
`/var/lib/rancher/k3s/server/manifests/coredns.yaml`). Set `replicas: 2` in that
file on the control-plane node (homelab01) instead; the manifest already carries
`topologySpreadConstraints` on `kubernetes.io/hostname` with `DoNotSchedule`.

Check: `kubectl -n kube-system get pods -l k8s-app=kube-dns -o wide`
