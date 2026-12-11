#!/usr/bin/env python3
"""
nwl_probe.py - checks the Northumbrian Water plugin can log in and read your account.

Run in Terminal:   python3 nwl_probe.py
It asks for your nwl.co.uk email and password (the password is not shown or saved)
and prints only the SHAPE of each response (counts, field names, yes/no) -
no balances, names, addresses or account numbers - so the output is safe to share.
"""
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nwl_client import NWLClient, fld  # noqa: E402


def shape(obj):
    if isinstance(obj, dict):
        return "{%s}" % ", ".join(sorted(k for k in obj if not k.startswith("<")))
    if isinstance(obj, list):
        return "list[%d]" % len(obj)
    return type(obj).__name__


def step(name, fn):
    try:
        result = fn()
        print("  OK   %s" % name)
        return result
    except Exception as exc:
        print("  FAIL %s -> %s: %s" % (name, type(exc).__name__, exc))
        return None


email = input("nwl.co.uk email: ").strip()
password = getpass.getpass("nwl.co.uk password (hidden): ")
c = NWLClient(email, password)
print("\nNorthumbrian Water probe")
step("login + save profile", c.login)
if not c.logged_in:
    sys.exit(1)
print("       profile fields:", shape(c.user_profile))
print("       has ProfilePageViewed:", bool((c.user_profile or {}).get("ProfilePageViewed")))

accounts = step("account summary", c.get_accounts) or []
print("       accounts found:", len(accounts))
if not accounts:
    sys.exit(1)
a = accounts[0]
d = step("account walk + details", lambda: c.bind_account(a["accountId"], a["premiseId"])) or {}
print("       sections:", shape(d))
meters = fld(d, "meters") or []
meter = meters[0] if meters else {}
acct = fld(d, "account") or {}
print("       meters:", len(meters), "| smartStatus:", repr(fld(meter, "smartStatus", "")),
      "| smartMeter flag:", fld(acct, "smartMeter"))

tx = step("bills and payments", lambda: c.get_bills_payments(a["accountId"])) or []
types = {}
for t in tx:
    types[fld(t, "transactionType")] = types.get(fld(t, "transactionType"), 0) + 1
print("       transactions:", len(tx), "| by type:", types)

serial = str(fld(meter, "badgeNumber", "") or "").strip()
reads = step("meter read history", lambda: c.get_meter_read_history(a["accountId"], a["premiseId"], serial))
print("       readings on record:", len(reads or []))
step("smart token", lambda: c._id_token_value(force=True))
daily = step("smart daily totals", lambda: c.get_daily_usage(a["accountId"], serial))
print("       daily totals:", shape(daily), ("first item: " + shape(daily[0])) if daily else "")
from datetime import date, timedelta
for n in (1, 2, 3):
    day = date.today() - timedelta(days=n)
    rows = step("hourly usage %s" % day, lambda: c.get_hourly_usage(a["accountId"], serial, day))
    print("       hours returned:", len(rows or []))
alert = step("smart alert status", lambda: c.get_smart_alert_status(a["accountId"], serial, fld(acct, "startDate", "")))
print("       alert status:", shape(alert))
prem = fld(d, "premise") or {}
pc = (fld(prem, "propertyAddress", "") or "").split(",")[-1].strip()
ev = step("area events", lambda: c.get_area_events(pc, fld(prem, "gisX"), fld(prem, "gisY")))
print("       area events:", shape(ev))
c.logout()
print("\nDone - paste everything above back to Claude.")
