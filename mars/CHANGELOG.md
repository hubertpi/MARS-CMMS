# Changelog

## 0.10.1 — login hotfix

- Preserve same-origin browser login form submissions while still blocking cross-origin requests.
- Add regression checks for ordinary browser sign-in and origin/referrer validation.

## 0.10.0 — experimental

- Home Assistant app configuration, custom repository metadata and independent web UI on port 8787.
- Shared Docker and Home Assistant build context.
- Validated startup options, unprivileged service process, private persistent app data, cold backups and health watchdog.
- No ingress or production role authorization yet.

## 0.9.0 — development

- SQLite-backed shared browser state, record changes, backups and local administrator authentication.
