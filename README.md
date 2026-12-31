# MARS — Maintenance and Asset Reliability System

A self-hosted, customizable computerized maintenance management system (CMMS) for manufacturing, facilities and janitorial operations. MARS prioritizes local operation, practical workflows and configurable screens over rigid enterprise software.

**Status: v0.8 interactive prototype. Not ready for production records.**

## Try the prototype

```sh
python3 -m http.server 8787 --bind 127.0.0.1 --directory web
```

Open `http://127.0.0.1:8787`. Alternatively, `docker compose up --build` serves the same client. The sample data is fictional and prototype changes are saved only in the current browser.

## Project scope

- Work orders, requests, asset records, and preventive schedules.
- Separate repair parts and consumable supplies; stock movements, pack sizes, replenishment and purchase requests.
- Record-specific typed metadata, searchable asset fields and local field-name suggestions.
- Configurable priorities, company branding, theme, columns and role previews.
- Local persistent backend, authentication, attachments, backups and automated scheduling planned.
- Standalone Docker deployment first, then optional Home Assistant app packaging.

See [requirements and architecture](docs/requirements.md) and the [prototype changelog](docs/prototype-changelog.md).

Do not commit real maintenance databases, company files, credentials or local configuration. A software distribution license has not yet been selected.
