"""Purchase request acknowledgement and SMTP delivery helpers."""
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import os
import re
import smtplib
import ssl
from urllib.parse import urlsplit

def public_base(value):
    value=str(value or "").rstrip("/")
    try:
        u=urlsplit(value)
        if u.scheme not in {"http","https"} or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in {"","/"} or not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+",u.netloc):
            raise ValueError()
    except ValueError as exc:
        raise ValueError("Set the purchase acknowledgement URL to the direct MARS address, e.g. https://mars.example.com (not HA Ingress).") from exc
    return value

def recipients(value):
    emails=[x.strip() for x in str(value or "").replace(";",",").split(",") if x.strip()]
    if not emails or len(emails)>20 or any(not re.fullmatch(r"[^\s@<>;,]+@[^\s@<>;,]+\.[^\s@<>;,]+",x) for x in emails):
        raise ValueError("Enter a valid purchasing email address.")
    return emails

def pack_label(unit,qty):
    unit=str(unit or "each")
    plural={"box":"boxes","case":"cases","each":"each","roll":"rolls","pack":"packs","bottle":"bottles","pail":"pails"}
    return unit if qty==1 else plural.get(unit.lower(),unit if unit.endswith("s") else unit+"s")

def email_message(p, company, address, links, images=()):
    msg=EmailMessage()
    sender=os.getenv("MARS_SMTP_FROM","")
    if not sender or "\n" in sender or "\r" in sender: raise ValueError("Configure the SMTP sender.")
    msg["From"]=sender;msg["To"]=", ".join(recipients(address))
    msg["Subject"]=f"Purchase Request PR-{p['id']}"
    lines=[str(company),f"Purchase Request PR-{p['id']}","",f"Requested by: {p.get('requestedBy','Maintenance')}",f"Location: {p.get('loc','')}",f"Vendor: {p.get('vendor') or 'Not specified'}",""]
    for l in p["lines"]:
        q=l["qty"];pack=l.get("pack",1);units=q*pack
        lines.extend([str(l.get("name","Item")),f"Part number: {l.get('pn') or 'Not specified'}",f"ORDER: {q} {pack_label(l.get('purchase'),q).upper()} ({pack} {pack_label(l.get('unit'),pack)} per {l.get('purchase','each')})",f"Total: {units} {pack_label(l.get('unit'),units)}"])
        if l.get("productUrl"):lines.append(str(l["productUrl"]))
        lines.append("")
    lines.extend([str(p.get("notes","")),"","Confirm order placed: "+links["order"],"Confirm receipt / partial receipt: "+links["receive"],"Links expire in 30 days. Open a link and confirm on the acknowledgement page."])
    msg.set_content("\n".join(lines))
    for name,mime,raw in images:
        subtype=mime.split("/",1)[1]
        msg.add_attachment(raw,maintype="image",subtype=subtype,filename=name)
    return msg

def deliver(msg):
    host=os.getenv("MARS_SMTP_HOST","")
    if not host: raise ValueError("SMTP is not configured. Configure it in the add-on settings or Docker environment.")
    tls=os.getenv("MARS_SMTP_TLS","starttls")
    if tls not in {"starttls","ssl"}: raise ValueError("SMTP requires STARTTLS or SSL.")
    port=int(os.getenv("MARS_SMTP_PORT","465" if tls=="ssl" else "587"))
    context=ssl.create_default_context()
    connection=smtplib.SMTP_SSL(host,port,timeout=15,context=context) if tls=="ssl" else smtplib.SMTP(host,port,timeout=15)
    with connection as smtp:
        if tls=="starttls":
            smtp.ehlo();smtp.starttls(context=context);smtp.ehlo()
        if os.getenv("MARS_SMTP_USERNAME"):smtp.login(os.environ["MARS_SMTP_USERNAME"],os.getenv("MARS_SMTP_PASSWORD",""))
        refused=smtp.send_message(msg)
        if refused:raise RuntimeError("Some recipients were rejected by the SMTP server.")
