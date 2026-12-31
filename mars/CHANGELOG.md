# Changelog

## 0.14.0 — Operational foundation

- Named local accounts, scope-enforced record patch API, per-account preferences, group assignments and server-attributed work/stock history; retain original admin recovery login.
- Durable photo/PDF attachments, backup coverage and legacy attachment migration.
- Enabled server PM scheduler, calendar and meter triggers, lead time, completion-relative schedules, copy procedure, expected labor and planned materials.
- Inventory lubricants classification, cycle count, transfers, usage/returns, opt-in replenishment drafts/tasks; partial-receipt ledger.
- Configurable SMTP and expiring direct-browser acknowledgement links with transactional receipts; optional request portal and review.
- Calendar/work filters/bulk operations, extra reliability and labor reports, CSV summaries and append-only JSON/CSV dry-run import.
- Existing MARS installation remains intact; existing free-text schedules require explicit review/enable.
- SMTP, actual export mapping, and live acceptance remain installation-specific.

## 0.13.1 — Ingress sign-in hotfix

- Use browser-bound, signed login challenges and session-bound request tokens on the Supervisor-only listener instead of depending on a proxy-rewritten public hostname.
- Reject cross-site and same-site cross-origin mutations, preserve the direct LAN origin checks, and show a recoverable sign-in error.
- Regression-test HTTPS Ingress with a rewritten upstream host and missing origin metadata.

## 0.13.0 — Home Assistant Ingress

- Open MARS in the Home Assistant sidebar and via Home Assistant Link (Nabu Casa) remote access.
- Separate Supervisor-only Ingress listener, path-aware API and login URLs, scoped session cookies, and same-origin iframe support. MARS's own password is still required.
- Preserve standalone and direct LAN access and the existing SQLite database.
- Add proxy security regression tests and an HTTPS Ingress iframe workflow test.

## 0.12.1 — application identity

- Original MARS app icon, Home Assistant store icon and detail-page logo, browser favicon, Apple touch icon, login branding, and default sidebar brand.
- Company logo and name remain independently configurable; no database changes.

## 0.12.0 — reliability and maintenance reporting

- On-demand global and per-asset reliability, labor, completion, workload, inventory and purchase-request statistics derived from SQLite-backed records.
- Optional asset operating-hours/week and tracking start date for clearly labeled uptime/availability and MTBF estimates; no assumed schedule.
- Save completion-time reporting context, creation date, and inventory usage date/cost snapshot for future reports. Preserve historical missing-data indicators and completion history.
- Reports stay separate from the optional startup overview; period and building filters, sortable columns.

## 0.11.1 — completion dialog layout

- Keep modal confirmation buttons outside the scrollable body, so compact browser windows can reach and select assets.

## 0.11.0 — work order completion and hold behavior

- On-hold work has no visible due date or overdue warning; release assigns the operational date.
- Acknowledge labor, unplanned downtime, asset association, incomplete instructions and optional notes before completion.
- Show completion history and remove duplicate building names from work order list cells.
- Configurable operational timezone, default America/Chicago.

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
