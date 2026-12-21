# Complete Automate preview

nginx serves a static preview of `apps/completeautomate` from [vimalmenon/web](https://github.com/vimalmenon/web) at `home.completeautomate.com` (public) and `home.homelab.local` (LAN). There is no Authelia sign-in: Traefik uses only the `authelia-add-https` redirect and `completeautomate-preview-security-headers` middleware. TLS uses the existing Traefik wildcard certificate for `*.completeautomate.com`; that certificate does not cover the LAN hostname.

On every green `main` CI run, the web repo's `.github/workflows/completeautomate-preview-image.yml` publishes `ghcr.io/vimalmenon/web-completeautomate-preview:<sha>` and bumps the immutable `newTag` in [kustomization.yaml](kustomization.yaml). ArgoCD then syncs the preview. The initial all-zero pin is a placeholder until the first image is published.

**Preview rollback:** Restore an earlier `newTag` SHA in `kustomization.yaml`, commit and push to `main`, and let ArgoCD sync. Production (`completeautomate.com`) is separate and released on demand; see the [web README](https://github.com/vimalmenon/web#readme).

**Verify after rollout:**

```bash
curl -sSI http://home.completeautomate.com/
curl -fsSI https://home.completeautomate.com/
curl -fsS https://home.completeautomate.com/ | grep -oE '<title>[^<]*</title>'
```

Expect an HTTPS redirect, then a successful response with security headers and the Complete Automate page title.
