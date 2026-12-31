# Backend design history

For current v0.14 capabilities and configuration, see [operational release](operational-release.md). The sections below document earlier milestones and their original limitations; v0.14 supersedes the single administrator and browser-only role/schedule/attachment descriptions.

## Why SQLite first?

SQLite in WAL mode makes a single-container local installation practical and provides durable ACID transactions without requiring a second database service. This is an initial record-document bridge, not a claim that all production domain invariants are implemented. Each primary collection has its own table keyed by a stable numeric ID; payloads are JSON to preserve record-local metadata and the v0.8 UI. The schema version is in `meta`; a later migration can normalize operational fields and relationships without copying arbitrary custom fields to other records. PostgreSQL is an option if actual deployment needs exceed this topology, not a prerequisite for the prototype.

## Work order workflow (v0.11)

Held work is recognized by the On hold status (including legacy Waiting) or a numbered priority named On Hold. While held, the API derives today as its effective date but SQLite stores an empty due date, avoiding daily record edits/history churn. Releasing the hold sets the due date to the server's operational day, even across midnight or a restart, and excludes held work from urgency calculations. The time zone uses `MARS_TIME_ZONE` (Home Assistant option `time_zone`), then `TZ`, default America/Chicago.

Completion transitions now require a valid acknowledgement, including total labor minutes, explicit downtime decision with asset/duration if applicable, asset association or explicit no-asset choice, and acknowledgement of incomplete required steps. Historical completions from prior versions remain valid. Notes are optional. Record history preserves prior state before reopen; the UI also archives completion summaries when reopening. Labor is one total per completion for now; individual user time entries follow real accounts. The state bridge validates closure fields on a new completion and returns any authoritative due-date corrections.

## API

- `GET /healthz` — process health and version; no records.
- `GET /api/v1/state` — consistent database snapshot with a server revision.
- `PUT /api/v1/state` — authenticated, same-origin replacement bridge with expected revision. The transaction rejects stale writes, duplicate IDs, invalid stock values, invalid purchase quantities, missing asset links, and primary record removal. Changed documents are recorded in history with before/after content. Identical writes do not increment the revision.
- `POST /login` and `POST /api/v1/logout` — local admin gate and expiring, revocable opaque session cookie. The password is supplied at runtime; sessions are removed on a restart and from backups. Direct browser writes require same-origin checks. Ingress writes require signed browser/session-bound request proof instead; the data endpoint always requires a custom request header.

The UI serializes writes into one queue, reports pending/error/confirmed state, and cannot silently overwrite a newer database revision after a conflict. Refresh reads the latest state. Conflicting/failed local edits remain in memory and may be exported explicitly before discarding them. There is no background polling or automatic merge yet. UI preferences are stored separately per browser, not synchronized as global content.

## Data and security limits

This is a development preview for a trusted local machine. The bundled Docker Compose publishes only on `127.0.0.1`. The Home Assistant experimental app exposes a separate direct HTTP port for trusted test clients; do not forward this port or use actual company records. Production LAN access needs real role enforcement and TLS. The server uses a single administrator gate; UI roles remain previews. Admin can change any record through the bridge. Revision history is not a validated AS9100 audit system, nor is it immutable against a filesystem administrator. Record-level domain services, immutable stock events, individual user attribution, scoped authorization, attachment storage, server scheduler, meter integration and purchase-email acknowledgement remain to be implemented and validated. Small prototype attachments and brand logos still use JSON-embedded data URLs; they are not the proposed durable file architecture. Backup the database with the online backup command rather than copying the live database while SQLite WAL may have uncheckpointed data. Backups exclude active sessions. Restore only with service stopped after backing up the current database, and use a separate tested path first.

## Configuration

- `MARS_DATA_DIR` (default `data/` or `/data` in Docker)
- `MARS_HOST` (default `127.0.0.1` for Python), `MARS_PORT` (8787)
- `MARS_ADMIN_PASSWORD` or `MARS_ADMIN_PASSWORD_FILE` (at least 12 characters)
- `MARS_ALLOWED_HOSTS` (comma-separated exact host names/IP addresses, default localhost,127.0.0.1)
- `MARS_DEMO_DATA=1` enables fictional records on first creation only
- `MARS_SECURE_COOKIE=1` for a properly configured HTTPS reverse proxy; the bundled server itself does not terminate TLS
- `--dev-no-auth` explicit loopback-only development escape hatch

## Shared deployment

The `mars/` folder is the canonical build context for both Docker Compose and Home Assistant Supervisor. The container bootstrap reads HA options only when `MARS_DEPLOYMENT=home-assistant`, creates the dedicated `/data/mars` directory, drops root privileges before serving, and never writes to options.json. Standalone deployment retains the original `/data/mars.sqlite3` path for existing Docker volumes. HA's cold backup includes the database directory, and the HTTP watchdog checks a data-free health endpoint. The two deployments use identical database schemas and source code. A stopped-service restore drill remains to be performed on a real HA installation.

## Validation status

Python tests cover persistence, revision conflict, invalid inventory/purchase transactions, record retention, custom field isolation, backup, sessions, and password throttling. JavaScript VM checks exercise static rendering, shared load, browser-local preference changes, serialized saves, and retained local edits after conflict. v0.10 includes deployment/host validation and byte-stream HTTP handler tests for health, login, session, revision updates, cross-origin rejection, stale changes and logout. Docker and actual listening HTTP/browser integration still require a host permitting socket binding; this development environment denied localhost binds.

### Reporting

MARS v0.12 derives report results on demand in `mars/web/metrics.js` from SQLite-backed work orders and completion histories, rather than storing stale aggregates. Each new completion retains the due date, category, type, assigned person/team, location and known creation date in `completion.reportContext`. Previous completion acknowledgements remain in the work order's history when reopened. Inventory usage snapshots date, location and estimated stock-unit cost. Legacy records with missing measurements are explicitly excluded from relevant averages.

Asset reliability settings (`weeklyOperatingHours`, `statsSince`) are optional. Reliability is a **logged-data estimate**: expected operating minutes = covered calendar days × weekly hours × 60 / 7. Coverage starts no earlier than the chosen tracking date. Reported unplanned downtime is attributed to completion day; today's full day is included. Estimated uptime = expected minutes minus logged downtime, estimated availability = uptime / expected minutes, and estimated MTBF = uptime / reported incidents. Mean downtime per incident is a recovery-time proxy. Missing context or invalid coverage does not generate an assumed runtime; no estimate is shown when covered completions lack downtime data or logged downtime exceeds expected hours. Open/unreported outages, actual runtime meters, shift/holiday calendars, overlapping downtime intervals, planned downtime, and actual ERP spending are not yet modeled.

Planned and unplanned work counts use documented work-type classifications. On-time completion uses the acknowledgement's due date (held work resumes today under the existing rule); completion counts include previous acknowledgement events separately, while unique task counts do not. Assignee totals are not individual technician time tracking. Reported cost values are estimates, not accounting totals.

### Home Assistant Ingress (v0.13)

HA deployment starts an additional private HTTP listener on internal port 8099, shared with the existing direct listener's Store and AdminAuth. The ingress-only listener requires the immediate Supervisor source address (172.30.32.2) and a valid HA-generated ingress prefix plus forwarded host/protocol. Direct requests never use forwarded headers. The prefix is used for form actions, static login assets, redirects, session cookie paths and API URLs. Ingress uses a separate HttpOnly, SameSite=Strict cookie scoped to the app prefix; HTTPS sign-ins set Secure. Ingress allows same-origin framing while direct access retains frame denial. Both routes require the independent MARS password; the HA panel is admin-only. The private listener is not published. Deployment checks simulate Core/Supervisor routing, HTTPS framing and an untrusted peer; actual HA Link testing still requires a live HA installation.

Ingress CSRF: the trusted private listener uses a short-lived, path-scoped HttpOnly challenge cookie and HMAC-signed hidden login field; authenticated mutations require an HMAC proof bound to the live session and ingress prefix in the X-MARS-CSRF header. Explicit cross-origin Fetch Metadata is rejected, and no origin header alone grants access. A missing or rewritten origin/proxy hostname therefore cannot break a legitimate signed request. Direct LAN requests retain strict origin checks. Secrets and tokens are not logged.
