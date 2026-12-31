# Functional gap audit — 2026-12-31

Baseline: MARS v0.13.1, live demo instance accessed through Home Assistant Link; functional review of an authenticated existing CMMS installation. This document contains only generic functionality and fictional test results, not customer records, identifiers, URLs, credentials, prices, or exported data.

## Verified through the live remote MARS interface

- Login, read state, create and persist a fictional WO, complete a checkbox, add and edit a comment.
- Location-scoped asset picker; querying a serial number in the wrong building produces no results, and querying in the correct building shows the matching field.
- Hold shows an empty due date; release assigns today's operational date.
- Completion asks for labor, downtime flag and conditional hours/minutes, and an explicit equipment association decision. Completion persisted. No fictional equipment downtime or stock consumption was added.
- The remaining areas below are a comparison of observed controls and source behavior, not a claim that all live workflows were exercised.

## Priorities

### 1. Production foundation

- Individual local accounts: manager, technician, janitorial, requester and purchaser roles, configurable groups, assignment permissions, user attribution, and per-account UI preferences. Preserve the independent LAN/Ingress access paths. Avoid unnecessarily restrictive workflow rules.
- Stable, record-specific mutation APIs and append-only operational events (with editable comments and recorded prior values); retain conflict detection. Explicit create/update/complete/reopen history and UTC timestamps with operational-local display.
- Configurable building/area hierarchy, categories, personnel, and optionally archive records without deleting their linked history.
- Durable attachment store under persistent data, independently typed metadata, authenticated retrieval, image thumbnails, photos/manuals/inspection documents, backup/restore verification. No full files in shared state snapshots.
- Test backups/restores and multiple simultaneous users before live data migration.

### 2. Scheduled work and operational workflows

- Server-side recurrence running with no browser present; transactional duplicate prevention, persisted generation and next due, missed-run policy, operational timezone, and fixed-date versus completion-relative schedules.
- Calendar days/weeks/months/years, weekdays, ordinal patterns, optional due time, generated-at/lead time, manual trigger, enable/disable. Keep the existing compact recurrence editor.
- Manual meter readings and timestamped readings imported from Home Assistant or other integrations, cumulative intervals and above/below thresholds, configurable reset/baseline and rearm behavior. Threshold triggers must not generate duplicates continuously.
- Reusable PM/procedure templates, optionally copied or applied to multiple assets; snapshot instructions on generated WO. Include optional standard parts quantities and tools, expected labor, and default priority.
- External work request portal with location/asset/description/contact/optional image, manager review, assignment and link to resulting WO; no administrative access for submitters.
- Optional calendar and user workload views; filters by created/due/completed dates, plus selected records' bulk assignment or status changes. Keep category-separated work views and simple hold logic.

### 3. Inventory and purchasing

- Separate parts, lubricants and janitorial supplies through classification, not disconnected databases.
- Reliable stock event ledger: who/when/why, WO consumption, returns, adjustments, transfers and partial receipts; preserve historical unit costs. Cycle count and reconciliation workflow. Show linked asset compatibility, vendors and purchase/usage history.
- Keep stock unit, purchase unit and pack size distinct. Minimum/target recommendations account for existing open requests and incoming stock; round to entire packs (e.g. 4 cases = 24 rolls). Optional automated threshold tasks for repair parts; a separate supply replenishment queue.
- Purchase requests instead of ERP PO accounting. Optional external reference, requesting person, expected delivery, part number, image, vendor/product link, explicit pack quantity and description; history of requests linked to work. Record per-line partial receipts and their stock events.
- Send real email through configurable SMTP. Short-lived scoped tokens enable ordered and receive acknowledgement pages without MARS login, with explicit confirmation, idempotency, audit event and no mutation from opening a link. Receipt is transactional with stock update. No duplicate order on retry.

### 4. Metrics

Preserve existing on-demand MARS reports, do not require a dashboard startup or recreate the other system's interface. Capture data even if user hides charts.

- Existing: open/held/overdue/due soon, work breakdown, labor minutes, logged downtime, availability based on declared operating schedule and tracking start, per-asset MTBF/MTTR proxy, on-time completion, estimated inventory/usage/request value.
- Add source events: created/assigned/start/pause/hold/release/complete/reopen timestamps; who performed work separate from assignee; individual elapsed labor entries and optional cost rates; actual downtime start/end separate from labor; scheduled operating hours/calendar; cost snapshots for parts; externally billed contractor/invoice costs (optional).
- Derive: counts of planned/unplanned PMs/WOs/requests, failure incidents and assets with outages, time-in-status mean and median, elapsed time to close, average labor per WO and asset, estimated upcoming workload, on-time/overdue completion per user, separate parts/labor/external service costs and total maintenance cost by asset/building/period, inventory consumed quantity/value and purchase/receipt counts/value.
- Use meaningful definitions for MTBF and MTTR. Do not treat downtime as technician labor or zero downtime from missing reports; avoid double counting overlapping equipment outage events. Do not assume continuous 24/7 equipment operation. Aggregate with coverage and denominator shown. Keep clear simple date and location filters and exportable summaries.

### 5. Migration and acceptance

- Import user-authorized exports, not scrape proprietary database internals. Preserve legacy IDs, asset hierarchy, optional per-record fields, completed work and instructions, dates, comments, inventory and purchasing history where exportable; deduplicate and validate links. Report unmapped records and missing attachment files rather than silently inventing data.
- Dry-run counts and cross-reference validation in a separate demo instance, then operator acceptance and a reversible cutover after backup/restore testing.

## Deliberately excluded unless requested

Full ERP accounting, GL/budgets, tax/discount/shipping invoice administration, geolocation enforcement, a complex user-configurable dashboard builder, and rigid multi-stage approval systems. Those are additional complexity, not required to replace the owner's daily maintenance workflows.
