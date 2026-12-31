# Using the MARS Home Assistant app

## First startup

1. Install MARS CMMS from the app store. It builds a container directly from the repository.
2. On the **Configuration** tab, set:
   - **admin_password**: a unique password of at least 12 characters.
   - **allowed_hosts**: comma-separated exact hostnames/IPs used in browser URLs, without protocol or port. Include your Home Assistant LAN IP (for example `192.168.1.50`) and/or its local DNS hostname.
   - **time_zone**: operational timezone (default America/Chicago); used for work order due dates and completions.
   - **demo_data**: leave enabled for fictional records; set to false *before first startup* for a blank test workspace. Changing it afterwards does not reset existing records.
3. Save the configuration, then start the app.
4. Select **Open Web UI**, or enable **Show in sidebar** and select MARS in Home Assistant. Sign in with your MARS password when prompted. Direct LAN browser access is still available at `http://<HA-IP>:8787/`. If port 8787 conflicts, choose another external port in the app Network configuration; the internal port remains 8787.

## Remote access via HA Link (Nabu Casa)

Open your existing Home Assistant Link HTTPS address, sign in to Home Assistant as an administrator, then select the MARS sidebar panel or open the app's Web UI. Sign in to MARS separately. The private Ingress listener (8099) only accepts Home Assistant Supervisor requests; it is not published to the LAN and must not be port-forwarded. No Nabu Casa hostname needs to be added to MARS's `allowed_hosts` list. Use the HA panel, rather than adding `:8787` to the remote URL. If the HA session expires, reopen the panel after signing back into Home Assistant.

Direct access does not require a Home Assistant account. If it reports an unrecognized host, add the exact name/IP from the browser address bar to `allowed_hosts`, save and restart. Password changes invalidate prior MARS sessions on restart. LAN and Ingress sessions are separate; their work records are shared.

## Data, backups and upgrades

The SQLite database is in the app's private `/data/mars/` directory, independent of the Home Assistant Recorder database. The app requests stopped-service (cold) backups so the data directory and SQLite WAL files are backed up consistently. Include MARS in Home Assistant backups, keep copies off the host and perform a restore test before trusting actual records. Do not delete the app when updating: install the new version in place. The standalone Docker version uses the same database format.

## Development limitations

The current preview uses an administrator gate, not individual accounts or genuine role permissions. Restrict direct HTTP access to trusted test clients, never forward the port publicly, and use fictional records for testing through Ingress. Image files, automated scheduling, purchase email links, role authorization and production deployment validation still require further work. Ingress is admin-only in HA while MARS account management is being developed.

For a private Git repository, copy the **mars** folder into your Supervisor local app/add-on directory using a trusted local checkout. No GitHub token should be committed to configuration or put into a URL.
