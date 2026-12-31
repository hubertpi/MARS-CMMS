# MARS — Maintenance and Asset Reliability System

A self-hosted, customizable computerized maintenance management system (CMMS) for manufacturing, facilities, and janitorial operations. MARS prioritizes local operation, practical workflows, and configurable screens.

**Status: v0.14.0 — experimental, persistent development preview, not yet production-ready.**

## Run on a test PC

### Home Assistant app / add-on

On a Home Assistant test system that supports apps/add-ons, add this repository in the app store's **Repositories** menu:

```text
https://github.com/hubertpi/MARS-CMMS
```

Install **MARS CMMS**, set `admin_password` (12+ characters), and add the HA machine's actual LAN IP or hostname to `allowed_hosts` if using direct LAN access. Start the app. Use **Open Web UI** or enable **Show in sidebar** for Home Assistant Ingress; it also works through the HA Link (Nabu Casa) remote HTTPS address. Home Assistant administrator access and the separate MARS password are required. Direct browser access remains available at `http://<HA-IP>:8787/`. Keep demo data enabled for testing. The database is stored inside the private app data directory, included in HA cold backups. More details: [app documentation](mars/DOCS.md).

A private repository cannot be cloned anonymously by Supervisor. In that case, copy the `mars/` directory from an authenticated local checkout to the Supervisor local app directory and install it under Local apps. Do not put GitHub credentials in a repository URL.

### Standalone Docker

Copy `.env.example` to `.env` and set a unique administrator password of at least 12 characters. Then run:

```sh
docker compose up --build -d
```

Open **http://localhost:8787** and sign in. The database is stored in the `mars-data` Docker volume. Only fictional demo data is initialized by default, and only on a new database. Set `MARS_DEMO_DATA=0` before first startup to initialize an empty development workspace.

The supplied Compose file binds to localhost, not your LAN. Do not store production records or expose this development server to the internet. Named accounts, scoped record operations and attachments are available. Direct LAN TLS and production acceptance testing remain prerequisites.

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

## What works in v0.14

- Local manager, technician, janitorial, purchaser and requester accounts with server-enforced scope, individual preferences and editable comments with revision history. Sign in as **admin** with the existing configured password for recovery and initial account creation.
- Calendar and meter-driven scheduling, enabled individually, with server-side duplicate prevention, fixed-date or completion-relative recurrence, lead time, copied procedures and planned materials.
- Photos and PDFs (up to 10 MB), persisted separately from record snapshots in SQLite so the online backup includes files.
- Parts, lubricants, supplies, stock movements and cycle counts, transfers, usage and returns, purchase pack conversions and optional replenishment tasks/drafts.
- Purchase request SMTP email with scoped order and partial receipt confirmation links, and an optional public work-request form. No ERP purchase-order accounting.
- On-demand reliability, workload, status-duration, labor and estimated maintenance-cost reports; CSV export and reviewable JSON/CSV import.
- Existing direct LAN and Home Assistant Ingress routes, cold backups, revision conflict detection and simple hold/completion behavior.

See the [v0.14 operating guide and acceptance checklist](docs/operational-release.md) for configuration, limitations and migration. The direct application port uses plain HTTP by default. Restrict it to a trusted test network; never port-forward it. Use HTTPS for production. No live company records until acceptance testing and restore drills are complete.

See [requirements and roadmap](docs/requirements.md), [functional gap audit](docs/functional-gap-audit.md) and [backend design](docs/backend.md).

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
