# MARS product requirements and roadmap

## Operating model

MARS is an original, local-first CMMS. One installation can serve multiple locations and browser devices. Standalone Docker and optional Home Assistant app deployment must share the same server and data format; Home Assistant is not a data or authentication dependency. All branding and deployment details are configurable. Demo records must remain fictional; live maintenance records and credentials never belong in Git.

## Confirmed workflows

- Work: equipment, facility, janitorial, safety/compliance categories; work request, corrective, preventive, routine, inspection and project types. Simple status and numbered configurable priorities; warning threshold separate from due date. Actual dates remain visible. Comments editable with historical revisions. Role-sensitive navigation and assignment queues.
- Assets: location-scoped selector; stable IDs; search across stored fields, with matched field labels and values. Record-specific optional metadata, typed text/number with unit/date/long text/yes-no, field suggestions based on aliases and similar names; no field propagated to other records. Attachments, asset hierarchy, history and links between work, assets and inventory.
- Procedures: checkbox, text, number, options, dropdown, attachment, date, note; optional advanced workflow actions (start/assign work, signatures, approval, location) only after real workflows and access-control design. Reorder steps, required/optional answers, capture independent completion instances.
- Scheduling: calendar intervals (days/weeks/months/years, weekdays and ordinal patterns), runtime/threshold and combined conditions; actual server scheduling with duplicate prevention and recorded due time. Reusable templates with historical snapshots of executed instructions.
- Inventory: parts vs supplies over a common movement ledger. Minimum/target, stocking vs purchase units, pack rounding (e.g. 4 cases of 6 rolls = 24 rolls); track consumed stock on work orders, outstanding orders and partial receipts. Preferred vendor optional; low-stock recommendations and grouped purchase requests, no forced internal ERP purchase order.
- Purchasing: explicit requested quantity and unit/pack conversion. ERP PO or card purchase happens separately. Optional email with scoped acknowledgement links for ordered/received; token-protected confirmation, expiry, idempotency and stock transaction. Actual SMTP and acknowledgement links deferred until server-side access control exists.
- UI: responsive browser UI, per-user theme, configurable company branding, optional dashboard, sidebar, sorting and visible columns. Keep commonly used workflows compact.

## Implementation milestones

Current development status: v0.14.0 implements the first end-to-end operational milestone across the [functional gap audit](functional-gap-audit.md): named users, scoped record updates, attachments, background schedules/meters, inventory ledger/replenishment, SMTP links, reporting and dry-run import. See the [operational release checklist](operational-release.md) for known limitations and live acceptance work. This remains an experimental build, not a production-ready or AS9100-certified system.

1. Preserve tested v0.8 UI as a reproducible baseline.
2. Persistent local server: versioned data, database transactions, state validation, backups, safe synchronization; maintain zero-install static prototype mode.
3. Real users, role/location permissions, per-user settings, record-level operations and audit history; do not enable production access before these are verified.
4. Attachment store, background scheduler, stock ledger and purchase acknowledgement/email workflow.
5. Migration/import design for user-provided CMMS exports; validate counts, links, dates and attachments before import. Configurable locations/users/categories and templates.
6. Docker hardening, Home Assistant app packaging, backup/restore drills, multi-browser acceptance tests.

## Design principles

Core identity and workflow fields have consistent schemas. Optional fields belong to each record, not all assets or inventory. Avoid global template propagation. Retain historical associations and revision metadata. Start with the smallest dependable local deployment and preserve upgrade paths. Never silently overwrite another user's changes. Store file metadata separately from durable file content in the eventual production design; support coordinated snapshots and retention policies.
