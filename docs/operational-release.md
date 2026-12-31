# MARS 0.14 — operational milestone and acceptance checklist

This release implements the core workflows identified by the functional audit in an original MARS UI. It is an experimental milestone, not a production cutover. It deliberately omits GL/budgets, tax/shipping/discount administration, ERP PO management, geolocation, a custom dashboard builder and multi-stage approval workflows.

## Upgrade and configuration

Back up the existing MARS app, then update in place (do not uninstall or reset). SQLite migrations add local user, attachment, stock-event and acknowledgement tables and preserve existing record IDs. The original username is **admin**, using the existing app password. It remains a recovery account. Individual users have PBKDF2-hashed credentials, group names and a role. The account manager can disable/reset an account; this revokes its sessions. Display names are stable assignment labels in this version; disabling a person does not remove historical attribution. Appearance preferences follow a named account. The role preview in static mode is not authorization.

Managers see all records. Technicians see their assignments, Technician/All maintenance and their configured groups, except janitorial work; janitorial users see their own/team janitorial work and supply inventory. Purchasers see purchase requests and inventory, not maintenance work. Requesters see only their own requests and minimal asset directory names. Access scopes are enforced in the server. Group creation is simply entering group names on an account. Ingress retains the existing separate session and CSRF protection; HA administrator access remains required. Direct access is intended for ordinary staff. Do not expose the unencrypted direct port to an untrusted network.

## Attachments and history

Use a record's Attachments area for photos and PDFs up to 10 MB. The original files reside in a separate SQLite BLOB table, not in every shared record snapshot. This makes the database backup self-contained. File access is scoped by record visibility. Image tiles show a scaled preview; dedicated server-generated thumbnail variants and file retention management are not implemented yet. The supported legacy inline image/PDF instruction attachments migrate to the file table. Demo document names without actual files cannot be recovered. The configured logo remains a small embedded image. User attribution and original record history persist. Prior work status transitions, stock movements and measured labor are never fabricated.

## Scheduling and meters

Open a schedule, set a calendar rule, lead time and fixed-date or completion-relative basis, and enable it. Legacy free-text schedules are disabled until reviewed. The server runs every 30 seconds, independent of browsers. A missed fixed-date series generates one catch-up task then advances to the first future recurrence; the scheduler does not create a second open WO from the same PM. A completion-relative schedule waits for its last generated task to complete. Copy Schedule creates a disabled copy; edit it to assign another asset, then enable. Planned quantities/tools are copied to WO instructions without automatically consuming physical stock.

Enter meter readings on an asset. A runtime schedule establishes its initial baseline from the first available reading, then generates after its interval; a lower counter value starts a new baseline. Threshold checks latch until a reading clears the condition; no continuous duplicate tasks. For an integration, configure a unique 24+ character meter_token in HA or MARS_METER_TOKEN for Docker. Send timestamped readings to the **direct** MARS address:

```http
POST /api/v1/meter-readings
Authorization: Bearer <configured meter token>
Content-Type: application/json

{"assetId":201,"name":"Operating hours","value":1337.5,"unit":"hours","id":"controller-2026-12-31T18:00Z","at":"2026-12-31T18:00:00Z"}
```

Use a stable unique reading ID for retries and keep the token private. A duplicated reading ID returns success without adding another reading. This API accepts measurements; it does not automatically discover HA entities.

## Stock and purchase requests

A stock unit, purchase unit and pack size are separate. For example, 24 rolls in 6-roll cases means requesting **4 CASES**. Choose Queue only, Draft purchase request or (for repair parts/lubricants) Work order for a below-minimum item. Automatic drafts count open requests against the target and never send without review. Supplies are kept in the replenishment workflow rather than auto-generating equipment WOs. Cycle count, transfer between matching item records, WO usage, return and partial receipt create attributed stock events. Current stock cannot become negative. Historical unit-cost snapshots are estimates, not ERP accounting.

Set the SMTP connection in app configuration (TLS required). Set purchasing recipient(s) and the direct MARS base URL in Settings. A direct URL must be accessible to purchasing staff without HA sign-in; use an internal HTTPS reverse proxy for production. The HA Link itself cannot provide the anonymous order/receipt page. Send Email generates distinct expiring secret links. Opening one does not change anything; explicitly confirm. Repeated form submissions are rejected or no-op; partial receipt updates stock transactionally in purchase packs. Reopen the original receipt link for subsequent deliveries. Links expire after 30 days. SMTP delivery is not exactly-once across external mail server failures: an unconfirmed attempt must be reviewed before retrying. No actual mail was delivered during automated tests.

## Requests and reporting

Enable the optional public request portal in Settings; employees visit the direct address followed by /request. The form accepts name, contact, building, description and optional photo. It exposes no record listing, and submits a pending request for manager review. A manager can accept it as corrective work or decline it; no mandatory multi-stage approval. Use only an internal network; a basic submission throttle is not an internet-facing anti-abuse service.

Reports capture the real inputs behind the calculations, including per-person time, completion totals, optional costs and exact outage start/end. Exact known incident intervals are merged per asset to avoid double counting; older duration-only events remain estimated. Expected operating hours/week and coverage start are required for estimated uptime and MTBF. No live telemetry or shift/holiday calendar is assumed. The reporting period groups outages by completion day; exact intervals that span reporting periods and individual shifts are not fully allocated. Status-duration averages only use recorded events. Costs exclude absent historical data and are estimates. Calendar view, filters, bulk open-work assignment/status changes, CSV exports and the regular lists remain optional; no mandatory dashboard.

## Migration

Import only files supplied or exported by the operator. Settings → Import records supports MARS-shaped JSON collection exports and generic mapped CSV columns (for assets, inventory, vendors, tasks, schedules and purchase requests). CSV complex fields such as instructions/comments/lines are JSON in a cell; actual Limble export column/date formats and related attachment bundles must be mapped and verified against sample files. Stable source IDs and source name are required. Existing imported IDs are skipped on a repeat import; unknown cross-references are errors. Historical completion measurements are never fabricated. Imported PMs are disabled. Dry run is read-only; commit requires the same database revision and appends new records. Importing inventory opening balances and historical receipt records does not add receipt quantities a second time. Legacy attachment names without file contents are reported for separate upload. Use an empty isolated test database, not the live demo database, for migration rehearsals.

## Verification still required before operational cutover

- Automated unit/HTTP/role/receipt/backup tests and existing Docker browser regression are the first gate.
- Update a test HA installation in place, create representative roles, exercise two simultaneous browsers and verify genuine SMTP delivery and direct link reachability.
- Rehearse actual Limble export mapping, link validation and attached-file migration. Check counts, date and unit conversions; preserve legacy export separately.
- Restore a copy of the actual HA app backup to an isolated instance; verify users, work history and image retrieval.
- Obtain operator acceptance and use a backed-up, reversible cutover. Do not terminate the prior CMMS until accepted.

Open refinements: dedicated generated thumbnails and attachment retention, richer hierarchical location IDs (building and area labels today), per-location access policies if required, exact shift/holiday uptime denominators, and actual export-specific field mapping. Advanced signature/approval/geolocation/automatic instruction action types are deliberately not enabled as real workflow actions; basic instructions work.
