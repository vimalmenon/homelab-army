# COM-91 — Grooming pump moved to a 5-hour Hermes cron job

The hestia grooming pump (`groom_pump.py`: Apollo-analyse Todo stories without
an analysis, then POST `/internal/grooming/pass`) used to be called from the
host's `lane_watcher.py` only while idle lanes existed. That coupled grooming to
lane availability and could skip grooming entirely when the homelab lane was
idle and firing the story-finisher.

## Current ownership (host-side Hermes, profile `dev`)

- **Scheduler**: Hermes cron job `af117d8e0355` (`grooming-pump`) in
  `/home/hermes/.hermes/profiles/dev/cron/jobs.json`
  - schedule `0 */5 * * *` (Asia/Hong_Kong) — every 5 hours
  - `enabled: true`, `state: scheduled`, `deliver: origin` (Telegram Vimal Menon,
    matching story-finisher `c063bc10dac3`)
  - prompt instructs the agent to run exactly:
    `kubectl -n microservices exec -i deploy/hestia -- python3 - < /home/hermes/.hermes/profiles/dev/scripts/groom_pump.py`
- **`lane_watcher.py`** (`/home/hermes/.hermes/profiles/dev/scripts/lane_watcher.py`,
  systemd user service `lane-watcher.service`) no longer owns grooming:
  removed the `GROOM_EVERY` constant, `grooming_pump()` function, `last_groom`
  state, the `# 4) grooming buffer` call block, the unused `HESTIA_NS` /
  `HESTIA_DEPLOY` constants, and the docstring grooming bullet. Lane watcher now
  only fires the story-finisher, dispatches Mac lanes, recovers orphans, and runs
  the QA sweep.

## Verify / operate

```bash
# on homelab host
python3 -m py_compile /home/hermes/.hermes/profiles/dev/scripts/lane_watcher.py
grep -nE 'grooming_pump|GROOM_EVERY|last_groom|groom_pump|HESTIA_NS|HESTIA_DEPLOY' \
  /home/hermes/.hermes/profiles/dev/scripts/lane_watcher.py   # expect no matches
systemctl --user is-active lane-watcher.service                # expect active
hermes -p dev cron list | grep -A2 grooming-pump
hermes -p dev cron run af117d8e0355                            # optional manual run
```

## Rollback

Restore `lane_watcher.py` from `lane_watcher.py.bak-*` (if present), remove the
`grooming-pump` job with `hermes -p dev cron delete af117d8e0355`, then restart
`lane-watcher.service`. The Kubernetes 25-minute `grooming-pass` CronJob remains
unchanged and continues to call `/internal/grooming/pass`.
