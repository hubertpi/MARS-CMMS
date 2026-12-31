"""Container launcher for the shared standalone Docker and Home Assistant app."""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
import sys

from mars import main
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SERVICE_UID = 10001
SERVICE_GID = 10001


def hosts(value):
    """Accept exact browser hostnames or IPs (never '*' or a URL)."""
    if not isinstance(value, str):
        raise ValueError("allowed_hosts must be a comma-separated string.")
    result = {"localhost", "127.0.0.1"}
    for raw in value.split(","):
        host = raw.strip().lower()
        if not host:
            continue
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"(?=.{1,253}\Z)[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or ".." in host:
                raise ValueError("allowed_hosts must contain exact host names or IP addresses, not URLs, wildcards or ports.")
        result.add(host)
    return ",".join(sorted(result))


def addon_environment(options, data_root=Path("/data")):
    if not isinstance(options, dict):
        raise ValueError("Home Assistant options must be a JSON object.")
    password = options.get("admin_password")
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise ValueError("Set admin_password to a unique 12+ character password in the MARS app Configuration tab.")
    demo = options.get("demo_data", True)
    if type(demo) is not bool:
        raise ValueError("demo_data must be true or false.")
    zone = options.get("time_zone", os.getenv("TZ") or "America/Chicago")
    try:
        if not isinstance(zone, str):
            raise ValueError()
        ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("time_zone must be an IANA timezone, such as America/Chicago.") from exc
    return {
        "MARS_TIME_ZONE": zone,
        "MARS_ADMIN_PASSWORD": password,
        "MARS_ALLOWED_HOSTS": hosts(options.get("allowed_hosts", "")),
        "MARS_DEMO_DATA": "1" if demo else "0",
        "MARS_DATA_DIR": str(data_root / "mars"),
        "MARS_HOST": "0.0.0.0",
        "MARS_PORT": "8787",
        "MARS_INGRESS_PORT": "8099",
        "MARS_SMTP_HOST": str(options.get("smtp_host","")),
        "MARS_SMTP_PORT": str(options.get("smtp_port",587)),
        "MARS_SMTP_TLS": str(options.get("smtp_tls","starttls")),
        "MARS_SMTP_USERNAME": str(options.get("smtp_username","")),
        "MARS_SMTP_PASSWORD": str(options.get("smtp_password","")),
        "MARS_SMTP_FROM": str(options.get("smtp_from","")),
        "MARS_METER_TOKEN": str(options.get("meter_token","")),
    }


def prepare_data(directory, *, addon=False):
    directory = Path(directory)
    if directory.is_symlink():
        raise ValueError("The MARS data directory must not be a symlink.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.geteuid() == 0:
        # The Supervisor mount starts root-owned. Only change the dedicated app
        # directory, never options.json or unrelated Home Assistant files.
        if addon or directory == Path("/data"):
            os.chown(directory, SERVICE_UID, SERVICE_GID)
            os.chmod(directory, 0o700)
        os.setgroups([])
        os.setgid(SERVICE_GID)
        os.setuid(SERVICE_UID)
    if not os.access(directory, os.R_OK | os.W_OK | os.X_OK):
        raise ValueError("MARS cannot write its data directory; check volume ownership.")


def launch():
    os.umask(0o077)
    deployment = os.getenv("MARS_DEPLOYMENT", "standalone")
    addon = deployment == "home-assistant"
    if deployment not in {"standalone", "home-assistant"}:
        raise ValueError("Invalid MARS_DEPLOYMENT.")
    if addon:
        # Supervisor owns options.json; read it during bootstrap before dropping
        # privileges. Do not print its contents or change its permissions.
        options = json.loads(Path("/data/options.json").read_text(encoding="utf-8"))
        os.environ.update(addon_environment(options))
        os.environ.pop("MARS_ADMIN_PASSWORD_FILE", None)
        os.environ.pop("MARS_SECURE_COOKIE", None)
    else:
        os.environ["MARS_ALLOWED_HOSTS"] = hosts(os.getenv("MARS_ALLOWED_HOSTS", "localhost,127.0.0.1"))
        os.environ.pop("MARS_INGRESS_PORT", None)
    prepare_data(os.environ.get("MARS_DATA_DIR", "/data"), addon=addon)
    print(f"MARS deployment: {deployment}; database directory ready; web port {os.getenv('MARS_PORT', '8787')}.", flush=True)
    main([])


if __name__ == "__main__":
    try:
        launch()
    except (ValueError, OSError) as exc:
        print(f"MARS startup failed: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
