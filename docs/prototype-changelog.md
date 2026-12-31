# MARS — Maintenance and Asset Reliability System

## Prototype v0.8

An original, local, browser-based prototype for manufacturing and facility maintenance operations. It uses synthetic example data; no live Limble connection, production credentials, email sending, or backend is included.

### Run

Open index.html or serve the directory locally:

```sh
python3 -m http.server 8787 --bind 127.0.0.1
```

Then open http://127.0.0.1:8787 in your browser.

The prototype uses plain HTML/CSS/JavaScript for a zero-install review and browser localStorage for demo persistence. All views work without internet access. To reset, use Settings > Reset demo data. The future production version will use a backend with database, file storage, authentication, backups, a scheduler, and HA add-on packaging; these are intentionally not simulated as secure production functions.

### Changes in v0.8

- Asset and inventory forms keep only operational/identity fields fixed. Descriptive metadata is managed under Additional fields; optional built-in metadata such as serial number, part number, manufacturer, category, bin and supplier is available on demand. Existing populated metadata remains attached to its record. Adding a field affects only that record, never unrelated existing or future records.
- Arbitrary record-local fields can be created, edited, renamed, removed, and left blank. Types are text, number (with optional unit), long text, date, and Yes/No. There is no configured field-count limit; browser-local storage capacity still limits the prototype.
- Local field name suggestions use a catalog derived from current asset and inventory records, common aliases (SN / Serial number, P/N / Part number, MFG / Manufacturer, etc.), abbreviation normalization, and fuzzy similarity. Choosing Use field reuses the label/type and an available unit, never copies a record value. Users can explicitly create a separate field despite a suggestion. Exact duplicate names on a single record are prevented. Reusing a built-in standard field retains its existing system behavior; a separate custom field remains independent.
- Existing asset/part numbers and inventory calculations remain compatible. A selected standard optional field may remain blank; removed fields no longer display. Unassigned asset areas are grouped explicitly.
- Custom field values and their actual labels appear in asset picker search results, linked work order search evidence, and inventory search evidence. Internal field IDs/types are not searched as user-entered values.

### Changes in v0.7

- Work orders, work requests, and scheduled task forms select a building before selecting an asset. The asset picker displays only assets in that building; choosing an asset never changes the location. Changing buildings clears an incompatible selection, and the save logic rejects cross-building or invalid asset associations.
- Search within the asset picker across all stored asset fields, including names, serial numbers, asset numbers, part numbers, model, make, notes, document metadata, and nested/custom fields. Multiple tokens may match different fields on the same asset. Every matching field and its value are displayed on the result rather than relying on the name alone. Existing facility/no-equipment options remain available.
- Optional asset part-number field is separate from serial and asset numbers. A fictional demo PN (DEMO-PN-140) illustrates an overlapping asset search with the example lathe's serial/asset number in fresh example data.
- Existing retired asset associations in the same building may be retained but retired assets are not offered as new selections. Existing area records are preserved. The picker stores the selected stable asset ID without re-resolving the name on save.

### Changes in v0.6

- Explicit checkbox painting avoids platform-native dark squares in light mode: white fill and blue-gray border unchecked, saturated blue fill and high-contrast white check when checked. Dark mode uses navy fill and a light outline. Native checkbox semantics, focus, keyboard interaction, and disabled states are preserved.
- Restrained company-blue undertones throughout the sidebar, header, section headers, tables, and dark mode. No functional changes from v0.5.

### Changes in v0.5

- Fixed a real event-delegation bug: the backdrop previously called preventDefault on clicks originating inside the work order drawer. Checkboxes, inputs, selectors and file controls now receive their normal click behavior. Checkboxes use native theme-aware rendering. Step responses update completion indicators and local storage without rebuilding the entire drawer.
- Dates use a typed MM/DD/YYYY or YYYY-MM-DD field plus a dedicated calendar dropdown, with date validation and month navigation. Applied to due dates, schedule start dates, date instruction responses and purchase request delivery dates.
- Linked assets in work order tables and drawers open the asset record. Recorded parts and supplies open the matching inventory item. Back returns to the originating work order, preserving the work queue underneath.
- Compact numbered instruction rows combine prompt, type, required flag and reorder/delete controls; measurement ranges and choices appear only where applicable.
- Distinct section headers, bordered work order blocks, alternating table rows, stronger light/dark surfaces, and separate instruction cards with completion indicators. Dark and light themes retain the same navigation and functionality.

### Changes in v0.4

- Asset dropdown uses named building groups, stable asset IDs, and facility/no-asset options. Choosing an asset automatically selects its building.
- Visible checkbox state is explicit in both themes.
- Right-click a sortable column header or use Columns to choose fields displayed in the table. Preferences persist per table; temporary search evidence remains visible.
- Priority count and names are configurable in Settings; existing numeric records and retired labels are retained. Initial labels follow the demo priority configuration (1–2 High Priority, 3–4 Medium Priority, 5 Low Priority, 6 PM, 7 On Hold).
- Instructions support checkbox, text, numeric measurement and optional reference range, option list, dropdown, file/image attachment, date, and note. Work orders store actual demo responses. Steps can be reordered, removed, and marked required/optional. Advanced types (Assign PM, Start Work Order, Capture Signature, Request Approval, Reassign Task, Verify Location) are configuration previews only; they do not perform real workflow actions or identity/location verification.
- Scheduled tasks use a structured calendar, runtime, threshold, or combined trigger editor, with daily/weekly/monthly/yearly intervals, weekday choices, month patterns, due times, and rule summaries. First due date is explicit. Run schedule check generates calendar-due work orders and moves their next occurrence forward, one due occurrence per template per check; it does not run in the background. Runtime and threshold triggers require future meter integration.
- Browser-local instruction attachments are limited to 700 KB each; localStorage is for prototyping, not an archival file store.

### Changes in v0.3

- Work order search reveals temporary, sortable columns named for matching fields not normally displayed (such as Serial number, Asset number, Manufacturer, or a custom asset field). The columns contain the matched values, highlight the evidence, and disappear when the search is cleared. Sorting a temporary column does not overwrite the normal table sort preference.
- Sidebar toggle uses a directional chevron and hamburger bars; direction changes as the sidebar expands or collapses.
- Actual due dates remain visible alongside the relative due-soon, today, or overdue indicator.

### Changes in v0.2

- Light theme now includes navigation and coherent native form control colors; updated text contrast.
- Hamburger toggles the desktop sidebar and opens/closes mobile navigation.
- Overview is hidden by default; enable in Settings > Appearance > Overview dashboard.
- Sortable column titles with ascending/descending indicators and saved preferences for each table; separate work order and asset columns.
- Work order, scheduled-task and asset search includes linked asset fields (serial numbers, IDs, make/model, notes, custom field values and document names), and handles serial numbers with or without punctuation.
- Work order and schedule asset links are resolved by asset ID when available; asset renames preserve the association.

### Try

- Change between light and dark themes, company name, row density, and role preview in Settings.
- Filter work by category, location, assignment, type and status. Click column headings to sort; search a linked asset’s serial number even if it is not shown in the table.
- Open a task, edit comments, change status or priority, tick instructions, and record inventory usage.
- Open supplies or parts inventory, adjust stock, review replenishment suggestions.
- Select low-stock items and create draft requests grouped by vendor and location.
- Review a purchase request email preview. Mark it ordered and enter a partial or complete receipt. Inventory automatically increases by purchase quantity × pack size. No email is sent.
- Inspect assets, related history, and schedule definitions.
- View the request portal by choosing the Requester role in Settings.

All sample data is fictional or representative, not an export from Limble. Priority defaults provide example labels and may be configured. Role preview is not access control. Replenishment considers outstanding draft, submitted, ordered, or partially received request lines. The prototype stores asset document metadata and small instruction attachments locally; durable file storage and safe external acknowledgement links require the backend.

### Requirements baseline

- Standalone local Docker application with optional Home Assistant add-on support.
- PostgreSQL relational records; local attachments and coordinated backups; no cloud dependency by default.
- Configurable company branding and per-user light/dark preference.
- Compact, responsive, role-appropriate UI with simple defaults and optional advanced settings.
- Work categories separate equipment, facilities, janitorial, and safety/compliance work, backed by a common task system.
- Preserve numbered AS9100-aligned priority definitions; separate priority from due-date urgency.
- Editable comments and historical changes retained in the background; corrections without excessive workflows.
- Preventive schedule rules: calendar, runtime, thresholds; reusable revisioned procedures, historical snapshots.
- Parts and supplies are separate inventory views over a common stock movement ledger.
- Simple min/target thresholds; order multiple, stock unit, purchase unit, supplier-specific package options; explicit purchase quantity **and** unit and total stock quantity.
- Replenishment queue, requests grouped by vendor/location, duplicate prevention using outstanding requests.
- Purchase requisitions instead of ERP accounting POs. Optional vendor, PN, cost, notes, product/photo attachment, ERP PO reference and expected delivery.
- Draft / submitted / ordered / partial receipt / received / cancelled statuses. Receiving must atomically update stock and be idempotent in production.
- Email acknowledgement via scoped, revocable, short-lived request tokens; confirmation page and POST mutation rather than GET mutation; no login required for scoped acknowledgement, no public internet dependency on LAN. No live tokens or emails are implemented here.
- Import existing Limble records after data mapping and validation.

### Next development phase

Confirm UX, exact priority names/definitions, asset custom fields, role matrix, work request submission, schedule behavior, and inventory consumption/reordering. Then implement a production API/database, attachments, user management and audit history; test deployments and migration.
