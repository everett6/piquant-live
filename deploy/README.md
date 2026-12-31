# PiQuant Systemd Service Files

This directory mirrors the live systemd units and drop-ins running on the Raspberry Pi 5:

- `piquant.service` + `piquant.service.d/` (`mft-on.conf`, `mft-off.conf`, `zz-piquant-resilience.conf`): Autonomous Paper Trading Engine (`piquant dryrun`).
- `piquant-collect.service` + `piquant-collect.service.d/zz-piquant-resilience.conf`: Tick + top-10 book recorder (`piquant collect`).
- `piquant-discover.service` + `piquant-discover.timer`: Nightly daily-data refresh, forward paper ledgers, shadow paper evaluation, then the idea search on 12 coins (PREREG89).
- `piquant-backfill.service`: Nightly tick gap backfill (run before `piquant-discover.service`).
- `piquant-governor.service`: sets the `ondemand` CPU governor on boot (slow clock when idle).
- `piquant-agent.service`, `piquant-dashboard.service`: not on the Pi today. `make install ROLE=...` and `scripts/install.sh` need them.

### Deployment
Use `scripts/deploy_pi.sh` from the desktop to cross-compile `cmd/piquant`, verify checksums, preserve rollback state, restart services, and verify health.
