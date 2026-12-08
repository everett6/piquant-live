# PiQuant Systemd Service Files

This directory mirrors the live systemd units and drop-ins running on the Raspberry Pi 5:

- `piquant.service` + `piquant.service.d/` (`mft-on.conf`, `mft-off.conf`, `zz-piquant-resilience.conf`): Autonomous Paper Trading Engine (`piquant dryrun`).
- `piquant-collect.service` + `piquant-collect.service.d/zz-piquant-resilience.conf`: Tick + top-10 book recorder (`piquant collect`).
- `piquant-discover.service` + `piquant-discover.timer`: Nightly causal alpha discovery, shadow paper evaluation, and resting paper ledger update.
- `piquant-backfill.service`: Nightly tick gap backfill (run before `piquant-discover.service`).
- `piquant-governor.service`: CPU performance governor lock on boot.
- `piquant-factory.service`: always-on alpha factory (`research/quant_lab/factory.py`) for the mini PC, not
  installed anywhere yet. Before enabling it, take the auto_discover, shadow_paper_eval and resting_paper steps out
  of the Pi's `piquant-discover.service` and copy the Pi's `research/quant_lab/results/` (state, shadow queue, log)
  to the mini PC, so there is one trial counter and one shadow queue. Then
  `sudo install -m644 deploy/piquant-factory.service /etc/systemd/system/ && sudo systemctl daemon-reload &&
  sudo systemctl enable --now piquant-factory`. Copy `~/.config/piquant/openrouter.env` too. Alerts (3+ h of
  failing nightly steps, 24 h without a working round, OpenRouter quota used up) and the Monday summary are emailed
  via `~/.config/piquant/alert.env` (same format as the Go engine's; needs a Gmail app password), log-only without it.
- `piquant-agent.service`, `piquant-dashboard.service`: not on the Pi today. `make install ROLE=...` and `scripts/install.sh` need them.

### Deployment
Use `scripts/deploy_pi.sh` from the desktop to cross-compile `cmd/piquant`, verify checksums, preserve rollback state, restart services, and verify health.
