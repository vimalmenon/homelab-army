#!/usr/bin/env python3
"""Keep infrastructure/cloudflare/config.yml honest against the live tunnel.

Why this exists
---------------
The tunnel is API-managed (remote mode: cloudflared runs with --token, and
Cloudflare serves the ingress config from its own store). config.yml in this
directory is therefore a *reference copy* — nothing applies it. That means it
drifts silently every time a host is added or removed through the API, and a
stale reference is worse than none: it is a document that looks authoritative
and isn't.

This script is the fix. Run it with --check to prove the file matches, or
--write to regenerate it from the API.

Usage
-----
    ./sync-tunnel-config.py            # check, exit 1 on drift
    ./sync-tunnel-config.py --write    # rewrite config.yml from live
    ./sync-tunnel-config.py --check --quiet   # exit code only

Token resolution, in order: the tunnel-sync k8s secret (the same credential
cert-manager uses), then $CLOUDFLARE_API_TOKEN as a fallback for running off
this host. The env var is not trusted first because a malformed one in a
shell profile returns 400 for every call.

Exit codes: 0 in sync, 1 drift, 2 could not check (no token / API error).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID", "3fffdd2b812bcd8b1ee70fb599de63b7")
TUNNEL_ID = os.environ.get("CF_TUNNEL_ID", "011a9625-236e-42dc-b716-e5de75390eaa")
DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yml")
API = "https://api.cloudflare.com/client/v4"


def token() -> str:
    try:
        raw = subprocess.run(
            ["kubectl", "get", "secret", "-n", "tunnel-sync", "cloudflare-token",
             "-o", "jsonpath={.data.CLOUDFLARE_API_TOKEN}"],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout
        tok = base64.b64decode(raw).decode().strip()
        if tok:
            return tok
    except (subprocess.SubprocessError, FileNotFoundError, ValueError):
        pass
    tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if tok:
        return tok
    sys.exit(2)


def live_rules(tok: str) -> list[dict]:
    req = urllib.request.Request(f"{API}/accounts/{ACCOUNT_ID}/cfd_tunnel/{TUNNEL_ID}/configurations")
    req.add_header("Authorization", f"Bearer {tok}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())["result"]["config"]["ingress"]
    except (urllib.error.URLError, KeyError, json.JSONDecodeError) as exc:
        print(f"could not read the tunnel config: {exc}", file=sys.stderr)
        sys.exit(2)


def parse_file(path: str) -> tuple[list[dict], list[str]]:
    """Parse config.yml, additionally returning structural complaints.

    The structural check matters: a rule whose `service:` line is indented as a
    continuation of the previous rule parses fine (duplicate key, last wins) and
    the host list still matches live — so a plain host-name comparison sails
    past a file that is actually routing a host to http_status:404.
    """
    import yaml

    lines = open(path).read().splitlines()
    problems: list[str] = []
    current: dict | None = None
    for i, line in enumerate(lines, 1):
        if line.startswith("  - "):
            current = {}
        elif line.startswith("    ") and not line.startswith("     "):
            key = line.strip().split(":", 1)[0]
            if key in ("service", "hostname") and current is not None:
                if key in current:
                    problems.append(f"line {i}: duplicate '{key}:' inside one rule (bad indentation)")
                current[key] = True
    doc = yaml.safe_load("\n".join(lines)) or {}
    return doc.get("ingress", []), problems


def summarise(rules: list[dict]) -> list[tuple[str, str]]:
    out = []
    for r in rules:
        host = r.get("hostname")
        if host:
            out.append((host, r.get("service", "")))
    has_catchall = bool(rules) and not rules[-1].get("hostname")
    if has_catchall:
        out.append(("(catch-all)", rules[-1].get("service", "")))
    return out


def write_file(path: str, rules: list[dict]) -> None:
    lines = open(path).read().splitlines()
    header_end = next(i for i, line in enumerate(lines) if line.startswith("ingress:"))
    body = []
    for rule in rules:
        first = True
        if rule.get("hostname"):
            body.append(f"  - hostname: {rule['hostname']}")
            first = False
        if rule.get("service"):
            body.append(f"  - service: {rule['service']}" if first else f"    service: {rule['service']}")
            first = False
        if rule.get("originRequest"):
            body.append("    originRequest: " + json.dumps(rule["originRequest"]))
    open(path, "w").write("\n".join(lines[: header_end + 1] + body) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help="regenerate config.yml from the live tunnel")
    ap.add_argument("--check", action="store_true", help="compare and exit 1 on drift (default)")
    ap.add_argument("--file", default=DEFAULT_PATH, help=f"path to config.yml (default {DEFAULT_PATH})")
    ap.add_argument("--quiet", action="store_true", help="only print on drift")
    args = ap.parse_args()

    rules = live_rules(token())

    if args.write:
        write_file(args.file, rules)
        print(f"wrote {args.file}: {len(rules)} rules "
              f"({sum(1 for r in rules if r.get('hostname'))} hosts + catch-all)")
        return 0

    file_rules, problems = parse_file(args.file)
    have, want = summarise(file_rules), summarise(rules)

    have_map, want_map = dict(have), dict(want)
    missing = [h for h in want_map if h not in have_map]
    extra = [h for h in have_map if h not in want_map]
    wrong = [h for h in want_map if h in have_map and have_map[h] != want_map[h]]
    reordered = not missing and not extra and [h for h, _ in have] != [h for h, _ in want]

    if not (problems or missing or extra or wrong or reordered):
        if not args.quiet:
            print(f"in sync: {len(want)} rules ({len(want) - 1} hosts + catch-all)")
        return 0

    print(f"DRIFT vs live tunnel ({len(want)} rules live, {len(have)} in {args.file}):")
    for p in problems:
        print(f"  malformed: {p}")
    for h in missing:
        print(f"  missing from file: {h} -> {want_map[h]}")
    for h in extra:
        print(f"  not in live tunnel: {h} -> {have_map[h]}")
    for h in wrong:
        print(f"  wrong service: {h}: file says {have_map[h]!r}, live says {want_map[h]!r}")
    if reordered:
        print("  rule order differs (live order is what cloudflared evaluates)")
    print(f"\nfix: {os.path.basename(sys.argv[0])} --write")
    return 1


if __name__ == "__main__":
    sys.exit(main())
