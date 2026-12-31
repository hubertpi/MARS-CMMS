# MARS — Maintenance and Asset Reliability System

A self-hosted, customizable computerized maintenance management system (CMMS) for manufacturing, facilities, and janitorial operations. MARS prioritizes local operation, practical workflows, and configurable screens.

**Status: v0.12.1 — experimental, persistent development preview, not yet production-ready.**

## Run on a test PC

### Home Assistant app / add-on

On a Home Assistant test system that supports apps/add-ons, add this repository in the app store's **Repositories** menu:

```text
https://github.com/hubertpi/MARS-CMMS
```

Install **MARS CMMS**, set `admin_password` (12+ characters) and add the HA machine's actual LAN IP or hostname to `allowed_hosts` in the Configuration tab, then start it. Use **Open Web UI** or browse to `http://<HA-IP>:8787/`. Keep the demo-data option enabled for testing. The database is stored inside the private app data directory, included in HA cold backups. More details: [app documentation](mars/DOCS.md).

A private repository cannot be cloned anonymously by Supervisor. In that case, copy the `mars/` directory from an authenticated local checkout to the Supervisor local app directory and install it under Local apps. Do not put GitHub credentials in a repository URL.

### Standalone Docker

Copy `.env.example` to `.env` and set a unique administrator password of at least 12 characters. Then run:

```sh
docker compose up --build -d
```

Open **http://localhost:8787** and sign in. The database is stored in the `mars-data` Docker volume. Only fictional demo data is initialized by default, and only on a new database. Set `MARS_DEMO_DATA=0` before first startup to initialize an empty development workspace.

The supplied Compose file binds to localhost, not your LAN. Do not store production records or expose this development server to the internet. Real user/role permissions, TLS deployment, record-level API operations and a production attachment store are future milestones.

### Python development (no Docker)

Python 3.11+ with standard-library SQLite is sufficient. For a loopback-only UI test with fictional data:

```sh
python3 mars/server/mars.py --demo --dev-no-auth
```

Open `http://127.0.0.1:8787`. Data is stored in `data/mars.sqlite3` (git-ignored). For password protection, set `MARS_ADMIN_PASSWORD` or `MARS_ADMIN_PASSWORD_FILE` and omit `--dev-no-auth`.

### Static prototype mode

```sh
python3 -m http.server 8787 --bind 127.0.0.1 --directory mars/web
```

The static UI uses the original browser-local demo storage and never silently imports it into the shared database.

## What works in v0.12

- Reports: date/building filters, per-asset logged downtime, labor, on-time completion, estimated uptime/availability/MTBF with optional operating-hours settings, work breakdown and estimated inventory/purchase values. Measurements are persisted, aggregates are calculated when viewed.

- v0.8 work order, asset, scheduled task, inventory, purchase-request and record-local metadata UI.
- Shared SQLite record tables, transaction commits, and revision-based stale-write rejection.
- Record change history (before/after documents); a single administrator password gate for local development. Role preview is **not** access control.
- Browser-local preferences, visible save status, safe retry/refresh/export of unsaved edits after errors.
- SQLite online backup, including transactionally committed data.
- On-hold tasks have blank due dates and resume due today; completion acknowledgements record labor, downtime, asset choice and notes.
- Shared Docker/Home Assistant app packaging; independent password-protected web UI, HA cold backup and health watchdog.

The application uses plain HTTP by default. Restrict the HA port to a trusted test network. HA integration is intentionally not ingress-dependent; no production records until role permissions, TLS, backup restore drills, and real attachment storage have been verified.

See [requirements and roadmap](docs/requirements.md), [backend design and deployment limitations](docs/backend.md), and [prototype changelog](docs/prototype-changelog.md).

## Tests

```sh
python3 -m unittest discover -s tests -v
```

## Backup

For a direct Python server, with the same data directory:

```sh
python3 mars/server/mars.py --backup backups/mars-2026-12-31.sqlite3
```

For Docker, generate and copy a snapshot to a separate safe backup destination:

```sh
docker compose exec --user mars mars python server/mars.py --backup /data/mars-backup.sqlite3
docker compose cp mars:/data/mars-backup.sqlite3 ./mars-backup.sqlite3
```

Use a unique dated filename for each backup. Never commit backups. The backup command refuses to overwrite an existing file. Keep the database and its backup files private.

Do not commit actual maintenance records, credentials, employee information, company attachments, or local configuration. No software distribution license has been selected.
