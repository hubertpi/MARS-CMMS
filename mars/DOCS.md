# Using the MARS Home Assistant app

## First startup

1. Install MARS CMMS from the app store. It builds a container directly from the repository.
2. On the **Configuration** tab, set:
   - **admin_password**: a unique password of at least 12 characters.
   - **allowed_hosts**: comma-separated exact hostnames/IPs used in browser URLs, without protocol or port. Include your Home Assistant LAN IP (for example `192.168.1.50`) and/or its local DNS hostname.
   - **time_zone**: operational timezone (default America/Chicago); used for work order due dates and completions.
   - **demo_data**: leave enabled for fictional records; set to false *before first startup* for a blank test workspace. Changing it afterwards does not reset existing records.
3. Save the configuration, then start the app.
4. Select **Open Web UI**, or browse to `http://<HA-IP>:8787/` from your test computer. If port 8787 conflicts, choose another external port in the app Network configuration; the internal port remains 8787.

MARS requires its own password and does not use HA ingress. A separate web address allows non-HA browser clients. If you receive an unrecognized host error, add the exact name/IP in your browser address bar to `allowed_hosts`, save and restart. Password changes invalidate prior sessions on restart.

## Data, backups and upgrades

The SQLite database is in the app's private `/data/mars/` directory, independent of the Home Assistant Recorder database. The app requests stopped-service (cold) backups so the data directory and SQLite WAL files are backed up consistently. Include MARS in Home Assistant backups, keep copies off the host and perform a restore test before trusting actual records. Do not delete the app when updating: install the new version in place. The standalone Docker version uses the same database format.

## Development limitations

The current preview uses an administrator gate, not individual accounts or genuine role permissions. It serves HTTP directly. Limit it to trusted test clients, do not forward the port or expose it publicly, and do not enter actual company records. Image files, automated scheduling, purchase email links, role authorization and TLS deployment still require further work. Home Assistant ingress is intentionally disabled.

For a private Git repository, copy the **mars** folder into your Supervisor local app/add-on directory using a trusted local checkout. No GitHub token should be committed to configuration or put into a URL.
