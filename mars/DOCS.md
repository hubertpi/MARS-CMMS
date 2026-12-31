# Using the MARS Home Assistant app

## First startup

1. Install MARS CMMS from the app store. It builds a container directly from the repository.
2. On the **Configuration** tab, set:
   - **admin_password**: a unique password of at least 12 characters.
   - **allowed_hosts**: comma-separated exact hostnames/IPs used in browser URLs, without protocol or port. Include your Home Assistant LAN IP (for example `192.168.1.50`) and/or its local DNS hostname.
   - **time_zone**: operational timezone (default America/Chicago); used for work order due dates and completions.
   - **demo_data**: leave enabled for fictional records; set to false *before first startup* for a blank test workspace. Changing it afterwards does not reset existing records.
3. Save the configuration, then start the app.
4. Select **Open Web UI**, or enable **Show in sidebar** and select MARS in Home Assistant. Sign in as username **admin** with your MARS password when prompted. Use Settings → Users & groups to create named accounts. Direct LAN browser access is still available at `http://<HA-IP>:8787/`. If port 8787 conflicts, choose another external port in the app Network configuration; the internal port remains 8787.

## Remote access via HA Link (Nabu Casa)

Open your existing Home Assistant Link HTTPS address, sign in to Home Assistant as an administrator, then select the MARS sidebar panel or open the app's Web UI. Sign in to MARS separately. The private Ingress listener (8099) only accepts Home Assistant Supervisor requests; it is not published to the LAN and must not be port-forwarded. No Nabu Casa hostname needs to be added to MARS's `allowed_hosts` list. Use the HA panel, rather than adding `:8787` to the remote URL. If the HA session expires, reopen the panel after signing back into Home Assistant.

Direct access does not require a Home Assistant account. If it reports an unrecognized host, add the exact name/IP from the browser address bar to `allowed_hosts`, save and restart. Password changes invalidate prior MARS sessions on restart. LAN and Ingress sessions are separate; their work records are shared.

## Data, backups and upgrades

The SQLite database is in the app's private `/data/mars/` directory, independent of the Home Assistant Recorder database. The app requests stopped-service (cold) backups so the data directory and SQLite WAL files are backed up consistently. Include MARS in Home Assistant backups, keep copies off the host and perform a restore test before trusting actual records. Do not delete the app when updating: install the new version in place. The standalone Docker version uses the same database format.

## Optional workflow configuration

- **SMTP**: configure smtp_host, smtp_port, smtp_tls (starttls/ssl), smtp_username, smtp_password and smtp_from in the app Configuration tab. In MARS Settings → Purchase request email, set the recipients and direct MARS base URL. Test with a fictional request first. The email explicitly lists cases/packs and total stock units.
- **Direct acknowledgement and request pages**: HA Ingress requires a Home Assistant sign-in. Use a direct MARS URL accessible on the company network (HTTPS reverse proxy recommended) for sign-in-free acknowledgement links and the optional /request portal. Do not expose port 8787 publicly.
- **Meter readings**: set an optional 24+ character meter_token to enable the authenticated direct LAN meter API. See the [operational guide](../docs/operational-release.md).
- **Schedules**: edit and enable existing schedules after reviewing their rules. Enabled schedules are checked every 30 seconds with no browser open. New and copied schedules should be reviewed before enabling automatic generation.
- **Migration**: use Settings → Import records, starting with an empty test installation and an authorized export. Keep demo/test records separate from production.

## Development limitations

MARS is still an experimental application. Named roles and attachment/schedule/purchase services have automated tests, but the live SMTP service, actual export mapping, restore drill and multi-user acceptance must be tested on your installation. Keep direct HTTP limited to trusted test clients. HA Ingress remains admin-only at the HA layer; ordinary MARS staff should access the direct application interface.

For a private Git repository, copy the **mars** folder into your Supervisor local app/add-on directory using a trusted local checkout. No GitHub token should be committed to configuration or put into a URL.
