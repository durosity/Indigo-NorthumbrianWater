#! /usr/bin/env python
# -*- coding: utf-8 -*-
"""
Northumbrian Water - Indigo plugin
Account, billing and notifications per nwl.co.uk login, plus smart meter usage.
Each NWL Account device holds its own login, so several accounts can be monitored.

MIT License - https://github.com/durosity/Indigo-NorthumbrianWater
"""

import json
import threading
import time
from datetime import datetime, timedelta

import indigo  # noqa

from nwl_client import NWLClient, NWLAuthError, NWLError, fld, parse_date, local_day

TX_TYPES = {1: "Bill", 2: "Payment", 4: "Cancelled bill"}

NOISY_STATES = {
    "nwlAccount": ["transactionsJson", "notificationsJson", "lastUpdated", "status"],
    "nwlSmartMeter": ["dailyUsageJson", "hourlyUsageJson", "lastSmartCheck", "lastUpdated"],
}


def _money(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return 0.0


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _day(value):
    d = parse_date(value)
    return d.strftime("%Y-%m-%d") if d else ""


def local_day_time(dt_utc):
    """Aware UTC datetime -> 'YYYY-MM-DD HH:MM' UK local (interval start)."""
    try:
        from nwl_client import SITE_TZ
        return dt_utc.astimezone(SITE_TZ).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return dt_utc.strftime("%Y-%m-%d %H:%M")


def _now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Plugin(indigo.PluginBase):

    def __init__(self, pluginId, pluginDisplayName, pluginVersion, pluginPrefs, **kwargs):
        super().__init__(pluginId, pluginDisplayName, pluginVersion, pluginPrefs, **kwargs)
        self.debug = bool(pluginPrefs.get("showDebugInfo", False))
        self.lock = threading.Lock()
        self.clients = {}          # account device id -> NWLClient
        self.next_poll = {}        # account device id -> epoch
        self.next_smart = {}       # smart meter device id -> epoch
        self.last_error = {}       # account device id -> last error text
        self.login_failed_fired = set()
        self.triggers = {}
        self.account_cache = {}    # device id (config dialog) -> [(accountId, label)]
        try:
            self.notif_state = json.loads(pluginPrefs.get("notificationState", "{}") or "{}")
        except ValueError:
            self.notif_state = {}
        if self.notif_state and not all(isinstance(v, dict) and all(isinstance(i, dict) for i in v.values())
                                        for v in self.notif_state.values()):
            self.notif_state = {}   # 1.00.x single-account format: start afresh

    # ---------------------------------------------------------------- lifecycle
    def startup(self):
        self.logger.info("Northumbrian Water plugin started")

    def shutdown(self):
        self._save_notif_state()
        for client in self.clients.values():
            client.logout()

    def closedPrefsConfigUi(self, valuesDict, userCancelled):
        if not userCancelled:
            self.debug = bool(valuesDict.get("showDebugInfo", False))

    def deviceStartComm(self, dev):
        dev.stateListOrDisplayStateIdChanged()
        noisy = ",".join(NOISY_STATES.get(dev.deviceTypeId, []))
        props = dev.sharedProps
        if noisy and props.get("sqlLoggerIgnoreStates", "") != noisy:
            props["sqlLoggerIgnoreStates"] = noisy
            dev.replaceSharedPropsOnServer(props)

        if dev.deviceTypeId == "nwlAccount":
            props = dev.pluginProps
            email = (props.get("email") or "").strip()
            password = props.get("password") or ""
            if email and password:
                self.clients[dev.id] = NWLClient(email, password, self.logger)
                self.next_poll[dev.id] = time.time() + 3
                dev.updateStateOnServer("status", "Starting")
            else:
                self.clients.pop(dev.id, None)
                dev.updateStateOnServer("status", "Enter login details")
                self.logger.warning("%s: enter the nwl.co.uk email and password in the device settings" % dev.name)
            self._update_notification_states(dev)
        elif dev.deviceTypeId == "nwlSmartMeter":
            self.next_smart[dev.id] = 0
            acct_id = self._smart_account_id(dev)
            if acct_id:
                self.next_poll[acct_id] = min(self.next_poll.get(acct_id, 0) or time.time() + 5, time.time() + 5)
            else:
                dev.updateStateOnServer("displayState", "Choose an account")

    def deviceStopComm(self, dev):
        if dev.deviceTypeId == "nwlAccount":
            client = self.clients.pop(dev.id, None)
            if client:
                client.logout()
            self.next_poll.pop(dev.id, None)
        else:
            self.next_smart.pop(dev.id, None)

    def deviceDeleted(self, dev):
        super().deviceDeleted(dev)
        if dev.deviceTypeId == "nwlAccount" and str(dev.id) in self.notif_state:
            del self.notif_state[str(dev.id)]
            self._save_notif_state()

    def validateDeviceConfigUi(self, valuesDict, typeId, devId):
        errors = indigo.Dict()
        if typeId == "nwlAccount":
            if not (valuesDict.get("email") or "").strip():
                errors["email"] = "Enter the nwl.co.uk email address"
            if not valuesDict.get("password"):
                errors["password"] = "Enter the nwl.co.uk password"
            label = dict(self.account_cache.get(devId, [])).get(valuesDict.get("accountId", ""), "")
            valuesDict["address"] = label
        elif typeId == "nwlSmartMeter":
            if not valuesDict.get("accountDevice"):
                errors["accountDevice"] = "Choose the NWL account device this meter belongs to"
        if len(errors):
            return False, valuesDict, errors
        return True, valuesDict

    def triggerStartProcessing(self, trigger):
        self.triggers[trigger.id] = trigger

    def triggerStopProcessing(self, trigger):
        self.triggers.pop(trigger.id, None)

    def _fire(self, event_id, acct_dev_id):
        for trigger in list(self.triggers.values()):
            if trigger.pluginTypeId != event_id:
                continue
            wanted = trigger.pluginProps.get("accountDevice", "any")
            if wanted in ("", "any") or wanted == str(acct_dev_id):
                indigo.trigger.execute(trigger)

    def runConcurrentThread(self):
        try:
            while True:
                now = time.time()
                for dev in self._devices("nwlAccount"):
                    if dev.id in self.clients and now >= self.next_poll.get(dev.id, 0):
                        hours = float(dev.pluginProps.get("pollHours", 12) or 12)
                        self.next_poll[dev.id] = now + hours * 3600
                        self.refresh_account(dev.id)
                self.sleep(20)
        except self.StopThread:
            pass

    # ------------------------------------------------------------ config menus
    def findAccountsButton(self, valuesDict, typeId, devId):
        email = (valuesDict.get("email") or "").strip()
        password = valuesDict.get("password") or ""
        errors = indigo.Dict()
        if not email or not password:
            errors["email"] = "Enter the email and password first"
            return valuesDict, errors
        try:
            client = NWLClient(email, password, self.logger)
            accounts = client.get_accounts()
            client.logout()
        except Exception as exc:
            errors["email"] = "Login failed: %s" % exc
            return valuesDict, errors
        self.account_cache[devId] = [(a["accountId"], "%s - %s" % (a["accountId"], (a["address"] or "").strip()))
                                     for a in accounts]
        self.logger.info("Found %d account(s) on this login" % len(accounts))
        if accounts and valuesDict.get("accountId", "first") in ("", "first"):
            valuesDict["accountId"] = accounts[0]["accountId"]
        return valuesDict

    def accountMenu(self, filter="", valuesDict=None, typeId="", targetId=0):
        items = [("first", "First account on this login")]
        cached = self.account_cache.get(targetId, [])
        current = (valuesDict or {}).get("accountId", "")
        if current and current != "first" and current not in dict(cached):
            items.append((current, "%s %s" % (current, (valuesDict or {}).get("address", "")).strip()))
        return items + cached

    def accountDeviceMenu(self, filter="", valuesDict=None, typeId="", targetId=0):
        return [(str(d.id), d.name) for d in indigo.devices.iter("self.nwlAccount")]

    def accountDeviceMenuAny(self, filter="", valuesDict=None, typeId="", targetId=0):
        return [("any", "Any account")] + self.accountDeviceMenu()

    # ------------------------------------------------------------------ refresh
    def _devices(self, type_id):
        return [d for d in indigo.devices.iter("self." + type_id) if d.enabled]

    def _smart_account_id(self, sdev):
        try:
            return int(sdev.pluginProps.get("accountDevice", 0) or 0)
        except ValueError:
            return 0

    def _error(self, dev, msg):
        if msg != self.last_error.get(dev.id):
            self.logger.error("%s: %s" % (dev.name, msg))
            self.last_error[dev.id] = msg
        else:
            self.logger.debug("%s: %s" % (dev.name, msg))
        dev.updateStatesOnServer([{"key": "status", "value": msg[:200]},
                                  {"key": "displayState", "value": "Error"}])
        dev.setErrorStateOnServer("error")

    def refresh_account(self, dev_id, force_smart=False):
        dev = indigo.devices.get(dev_id)
        client = self.clients.get(dev_id)
        if dev is None or client is None or not dev.enabled:
            return
        with self.lock:
            try:
                accounts = client.get_accounts()
                if not accounts:
                    self._error(dev, "no accounts found on this login")
                    return
                wanted = dev.pluginProps.get("accountId", "first")
                if wanted in ("", "first"):
                    wanted = ""
                acct = next((a for a in accounts if a["accountId"] == wanted), None) if wanted else accounts[0]
                if acct is None:
                    self._error(dev, "account %s not found on this login" % wanted)
                    return
                detail = client.bind_account(acct["accountId"], acct["premiseId"])
                transactions = client.get_bills_payments(acct["accountId"])
            except NWLAuthError as exc:
                self._error(dev, "login failed: %s" % exc)
                if dev.id not in self.login_failed_fired:
                    self.login_failed_fired.add(dev.id)
                    self._fire("loginFailed", dev.id)
                return
            except Exception as exc:
                self._error(dev, "update failed: %s" % exc)
                self.logger.debug("detail", exc_info=True)
                return

            self.login_failed_fired.discard(dev.id)
            if self.last_error.pop(dev.id, None):
                self.logger.info("%s: updated OK" % dev.name)
            dev.setErrorStateOnServer(None)
            self._update_account(dev, detail, transactions)

            alert = None
            for sdev in self._devices("nwlSmartMeter"):
                if self._smart_account_id(sdev) != dev.id:
                    continue
                hours = float(sdev.pluginProps.get("smartCheckHours", 12) or 12)
                if force_smart or time.time() >= self.next_smart.get(sdev.id, 0):
                    self.next_smart[sdev.id] = time.time() + hours * 3600
                    try:
                        alert = self._check_smart(sdev, client, acct, detail, dev.id)["alert"]
                    except Exception as exc:
                        self.logger.error("%s: smart meter check failed: %s" % (sdev.name, exc))
                        self.logger.debug("detail", exc_info=True)
                if alert is None:
                    alert = indigo.devices[sdev.id].states.get("usageAlert", "none")

            events = self._area_events(client, detail) if dev.pluginProps.get("checkAreaEvents", True) else []
            self._update_notifications(dev, client, detail, alert or "none", events)

    def _update_account(self, dev, detail, transactions):
        account = fld(detail, "account") or {}
        payment = fld(detail, "payment") or {}
        premise = fld(detail, "premise") or {}

        txs = []
        for t in transactions:
            ttype = fld(t, "transactionType")
            try:
                ttype = int(ttype)
            except (TypeError, ValueError):
                pass
            txs.append({
                "date": _day(fld(t, "date")),
                "type": TX_TYPES.get(ttype, "Adjustment"),
                "typeCode": ttype,
                "amount": _money(fld(t, "amount")),
                "balance": _money(fld(t, "accountBalance")),
                "method": fld(t, "tenderType") or "",
                "billId": fld(t, "billId") or "",
                "printed": _day(fld(t, "datePrinted")),
            })
        txs.sort(key=lambda x: x["date"], reverse=True)

        last_bill = next((t for t in txs if t["typeCode"] == 1), None)
        last_pay = next((t for t in txs if t["typeCode"] == 2), None)

        balance = fld(payment, "accountBalance")
        balance = _money(balance) if balance is not None else (txs[0]["balance"] if txs else 0.0)
        if balance < 0:
            balance_text = u"£%.2f in credit" % abs(balance)
        elif balance > 0:
            balance_text = u"£%.2f owed" % balance
        else:
            balance_text = u"£0.00"

        bill_id = last_bill["billId"] if last_bill else ""
        pay_key = ("%s|%.2f" % (last_pay["date"], last_pay["amount"])) if last_pay else ""

        if True:
            prev_bill = dev.states.get("lastBillId", "")
            prev_pay = "%s|%.2f" % (dev.states.get("lastPaymentDate", ""),
                                    -abs(_num(dev.states.get("lastPaymentAmount", 0))))
            prev_pay_known = bool(dev.states.get("lastPaymentDate", ""))

            dev.updateStatesOnServer([
                {"key": "status", "value": "OK"},
                {"key": "accountBalance", "value": balance},
                {"key": "balanceText", "value": balance_text},
                {"key": "inCredit", "value": balance < 0},
                {"key": "lastBillDate", "value": last_bill["date"] if last_bill else ""},
                {"key": "lastBillAmount", "value": last_bill["amount"] if last_bill else _money(fld(account, "lastBillAmount"))},
                {"key": "lastBillId", "value": bill_id},
                {"key": "lastBillPeriodStart", "value": _day(fld(account, "lastBillPeriodStart"))},
                {"key": "lastBillPeriodEnd", "value": _day(fld(account, "lastBillPeriodEnd"))},
                {"key": "nextBillDueDate", "value": _day(fld(account, "nextBillDueDate"))},
                {"key": "lastPaymentDate", "value": last_pay["date"] if last_pay else ""},
                {"key": "lastPaymentAmount", "value": abs(last_pay["amount"]) if last_pay else 0.0},
                {"key": "lastPaymentMethod", "value": last_pay["method"] if last_pay else ""},
                {"key": "nextInstalmentAmount", "value": _money(fld(payment, "nextInstalmentAmount"))},
                {"key": "nextInstalmentDate", "value": _day(fld(payment, "nextInstalmentDate"))},
                {"key": "directDebit", "value": str(fld(payment, "accountAutopayType", "")) not in ("", "0", "None")},
                {"key": "eBilling", "value": bool(fld(account, "eBilling", False))},
                {"key": "measured", "value": bool(fld(premise, "measured", False))},
                {"key": "numberOfOccupiers", "value": _num(fld(account, "numberOfOccupiers"))},
                {"key": "transactionCount", "value": len(txs)},
                {"key": "transactionsJson", "value": json.dumps(txs)[:30000]},
                {"key": "lastUpdated", "value": _now_str()},
                {"key": "displayState", "value": balance_text},
            ])

            if bill_id and prev_bill and bill_id != prev_bill:
                self.logger.info(u"%s: new bill" % dev.name + u" £%.2f (%s)" % (last_bill["amount"], last_bill["date"]))
                self._fire("newBill", dev.id)
            if pay_key and prev_pay_known and pay_key != prev_pay:
                self.logger.info(u"%s: new payment" % dev.name + u" £%.2f (%s)" % (abs(last_pay["amount"]), last_pay["date"]))
                self._fire("newPayment", dev.id)

    # -------------------------------------------------------------------- smart
    def _fetch_hourly(self, client, account_id, serial, days):
        """Hourly rows for the given local days; failures on single days are skipped."""
        rows = []
        for day in days:
            try:
                rows.extend(client.get_hourly_usage(account_id, serial, day))
            except NWLError as exc:
                self.logger.debug("Hourly usage for %s failed: %s" % (day, exc))
        return rows

    def _check_smart(self, sdev, client, acct, detail, acct_dev_id):
        """Updates smart meter devices; returns alert info for notifications."""
        meters = fld(detail, "meters") or []
        meter = meters[0] if meters else {}
        serial = str(fld(meter, "badgeNumber", "") or "").strip()
        smart_status = str(fld(meter, "smartStatus", "") or "")
        account_id = acct["accountId"]
        today = datetime.now().date()
        lookback = int(sdev.pluginProps.get("lookbackDays", 7) or 7)

        was_available = bool(sdev.states.get("smartDataAvailable", False))
        hourly, portal_daily, alerts, reads = [], [], [], []
        if serial:
            if was_available:
                days = [today - timedelta(days=n) for n in range(lookback, -1, -1)]
            else:
                # cheap check while waiting: the last three days only
                days = [today - timedelta(days=n) for n in (3, 2, 1)]
            hourly = self._fetch_hourly(client, account_id, serial, days)
            try:
                portal_daily = client.get_daily_usage(account_id, serial)
            except NWLError as exc:
                self.logger.debug("Daily usage check failed: %s" % exc)
            if hourly and not was_available and lookback > 3:
                # data has just appeared: fill in the rest of the window
                extra = [today - timedelta(days=n) for n in range(lookback, 3, -1)] + [today]
                hourly.extend(self._fetch_hourly(client, account_id, serial, extra))
            try:
                status = client.get_smart_alert_status(
                    account_id, serial, fld(fld(detail, "account") or {}, "startDate", "") or "")
                if isinstance(status, dict):
                    alerts = status.get("usageAlertState") or []
            except NWLError as exc:
                self.logger.debug("Smart alert check failed: %s" % exc)
            try:
                reads = client.get_meter_read_history(account_id, acct["premiseId"], serial)
            except NWLError as exc:
                self.logger.debug("Meter read history failed: %s" % exc)

        # de-duplicate by hour, then total by UK local day
        by_hour = {}
        for r in hourly:
            by_hour[r["start"]] = r
        hours = [by_hour[k] for k in sorted(by_hour)]
        daily = {}
        for r in hours:
            d = local_day(r["start"]).isoformat()
            tot = daily.setdefault(d, {"date": d, "litres": 0.0, "cost": 0.0, "hours": 0, "estimatedHours": 0})
            tot["litres"] += r["litres"]
            tot["cost"] += r["cost"]
            tot["hours"] += 1
            tot["estimatedHours"] += 1 if r["estimated"] else 0
        daily_list = []
        for d in sorted(daily):
            tot = daily[d]
            tot["litres"] = round(tot["litres"], 1)
            tot["cost"] = round(tot["cost"], 2)
            daily_list.append(tot)

        complete = [x for x in daily_list if x["hours"] >= 23]
        last_day = complete[-1] if complete else (daily_list[-1] if daily_list else None)
        yesterday = daily.get((today - timedelta(days=1)).isoformat())
        week = [x for x in daily_list if x["date"] >= (today - timedelta(days=7)).isoformat()
                and x["date"] < today.isoformat()]
        latest = hours[-1] if hours else None

        alert = "none"
        codes = [str(a) for a in alerts]
        if "0" in codes:
            alert = "leak"
        elif "1" in codes:
            alert = "high"

        available = bool(hours) or bool(portal_daily) or smart_status.upper() == "COMM"

        hourly_json = [{"start": local_day_time(r["start"]), "litres": r["litres"],
                        "cost": r["cost"], "estimated": r["estimated"]} for r in hours[-48:]]

        dev = sdev
        if True:
            dev_was = bool(dev.states.get("smartDataAvailable", False))
            prev_alert = dev.states.get("usageAlert", "none") or "none"
            since = dev.states.get("smartDataAvailableSince", "")
            if available and not dev_was:
                since = _now_str()
            if alert == "leak":
                display = "Leak alert"
            elif alert == "high":
                display = "High usage alert"
            elif last_day:
                display = "%s: %.0f L" % (last_day["date"][5:], last_day["litres"])
            elif available:
                display = "Smart meter live"
            else:
                display = "Awaiting smart data"

            dev.updateStatesOnServer([
                {"key": "smartDataAvailable", "value": available},
                {"key": "smartDataAvailableSince", "value": since if available else ""},
                {"key": "smartStatus", "value": smart_status},
                {"key": "smartStatusDate", "value": _day(fld(meter, "smartStatusDate"))},
                {"key": "meterSerial", "value": serial},
                {"key": "meterInstalledDate", "value": _day(fld(meter, "meterInstalledDate"))},
                {"key": "meterLocation", "value": str(fld(meter, "meterLocation", "") or "").strip()},
                {"key": "lastReading", "value": _num(fld(meter, "lastRead"))},
                {"key": "lastReadingDate", "value": _day(fld(meter, "lastReadDate"))},
                {"key": "lastActualReading", "value": _num(fld(meter, "lastActualRead"))},
                {"key": "readingCount", "value": len(reads)},
                {"key": "meterReadDue", "value": bool(fld(meter, "mustRead", False))},
                {"key": "lastDataDate", "value": last_day["date"] if last_day else ""},
                {"key": "lastDayLitres", "value": last_day["litres"] if last_day else 0.0},
                {"key": "lastDayCost", "value": last_day["cost"] if last_day else 0.0},
                {"key": "lastDayComplete", "value": bool(last_day and last_day["hours"] >= 23)},
                {"key": "yesterdayLitres", "value": yesterday["litres"] if yesterday else 0.0},
                {"key": "yesterdayCost", "value": yesterday["cost"] if yesterday else 0.0},
                {"key": "last7DaysLitres", "value": round(sum(x["litres"] for x in week), 1)},
                {"key": "last7DaysCost", "value": round(sum(x["cost"] for x in week), 2)},
                {"key": "latestHourLitres", "value": latest["litres"] if latest else 0.0},
                {"key": "latestHourTime", "value": local_day_time(latest["start"]) if latest else ""},
                {"key": "estimatedHours", "value": sum(x["estimatedHours"] for x in daily_list)},
                {"key": "dailyUsageDays", "value": len(daily_list)},
                {"key": "dailyUsageJson", "value": json.dumps(daily_list)[:30000]},
                {"key": "hourlyUsageJson", "value": json.dumps(hourly_json)[:30000]},
                {"key": "usageAlert", "value": alert},
                {"key": "lastSmartCheck", "value": _now_str()},
                {"key": "lastUpdated", "value": _now_str()},
                {"key": "displayState", "value": display},
            ])

            if available and not dev_was:
                self.logger.info("Northumbrian Water smart meter data is now available")
                self._fire("smartDataAvailable", acct_dev_id)
            if alert != "none" and alert != prev_alert:
                self.logger.warning("Northumbrian Water %s alert on your smart meter"
                                    % ("leak" if alert == "leak" else "high usage"))
                self._fire("usageAlert", acct_dev_id)

        return {"alert": alert, "meter": meter}

    # ----------------------------------------------------------- area events
    def _area_events(self, client, detail):
        premise = fld(detail, "premise") or {}
        address = fld(premise, "propertyAddress", "") or ""
        postcode = address.split(",")[-1].strip() if address else ""
        if not postcode:
            return []
        try:
            return client.get_area_events(postcode, fld(premise, "gisX"), fld(premise, "gisY"))
        except Exception as exc:
            self.logger.debug("Area events check failed: %s" % exc)
            return []

    # ---------------------------------------------------------- notifications
    def _build_notifications(self, client, detail, alert, events):
        account = fld(detail, "account") or {}
        person = fld(detail, "person") or {}
        premise = fld(detail, "premise") or {}
        payment = fld(detail, "payment") or {}
        meters = fld(detail, "meters") or []
        meter = meters[0] if meters else {}
        smart_meter = bool(fld(account, "smartMeter", False))
        measured = bool(fld(premise, "measured", False))
        cmb = str(fld(account, "cmbStatusFlg", "") or "").upper()
        cap_guarantee = fld(account, "priceCapGuarantee", "") or ""
        cap_override = str(fld(account, "priceCapOverride", "") or "")
        found = []

        def add(nid, title, text):
            found.append({"id": nid, "title": title, "text": text})

        if not (fld(person, "mobileNumber") or fld(person, "homePhoneNumber") or fld(person, "workPhoneNumber")):
            add("phone", "Add a phone number", "NWL has no phone number for this account.")
        if not fld(account, "numberOfOccupiers"):
            add("occupiers", "Tell NWL how many people live here",
                "The number of occupiers isn't set on the account.")

        profile = client.user_profile or {}
        viewed = parse_date(profile.get("ProfilePageViewed") or "")
        if viewed is None or datetime.now() - viewed > timedelta(days=365):
            add("profile-review", "Check your profile details",
                "NWL asks you to review your contact details once a year.")

        if str(fld(person, "verifyPsr", "") or "").lower() == "true":
            add("psr-reverify", "Re-confirm Priority Services details",
                "NWL needs you to re-confirm your Priority Services Register details.")

        if fld(meter, "mustRead", False) is True:
            add("meter-read", "Meter reading requested", "NWL has asked for a meter reading.")

        if measured and smart_meter:
            if cmb == "ACTIVE" and cap_guarantee and cap_override == "":
                add("price-promise", "Price promise active",
                    "Your bills won't go above the unmetered price until %s." % _day(cap_guarantee))
            if cmb == "ACTIVE" and cap_override.upper() == "YES":
                add("price-promise-ended-leak", "Price promise ended",
                    "Your price promise has ended because of a leak.")
            if cmb == "COMPLETE" and cap_guarantee:
                add("price-promise-complete", "Price promise period ended",
                    "Your price promise period ended on %s." % _day(cap_guarantee))
        elif smart_meter and cmb == "PENDING" and str(fld(account, "cmbNotification", "")).lower() == "true":
            add("price-promise-start", "Switching to metered charges",
                "Your price promise starts on %s." % _day(fld(account, "cmbStartDate")))

        if fld(payment, "autopayNotAllowed", False) is True:
            add("dd-ineligible", "Direct Debit not available",
                "This account currently can't pay by Direct Debit.")

        if alert == "leak":
            add("smart-leak", "Possible leak detected",
                "Your smart meter suggests water is running continuously.")
        elif alert == "high":
            add("smart-high", "High water usage", "Your smart meter shows higher than usual usage.")

        now = datetime.now()
        for ev in events or []:
            started = parse_date(fld(ev, "dateStarted"))
            if fld(ev, "ID") and fld(ev, "name") and str(fld(ev, "closed", "")) == "0" \
                    and (started is None or started <= now):
                name = str(fld(ev, "name")).strip()
                add("event-%s" % fld(ev, "ID"), "Supply problem in your area",
                    name[:1].upper() + name[1:].lower())
        return found

    def _update_notifications(self, dev, client, detail, alert, events):
        found = self._build_notifications(client, detail, alert, events)
        state = self.notif_state.setdefault(str(dev.id), {})
        active, new_items = set(), []
        for item in found:
            nid = item["id"]
            active.add(nid)
            existing = state.get(nid)
            if existing is None:
                item.update({"firstSeen": _now_str(), "read": False})
                state[nid] = item
                new_items.append(item)
            else:
                existing["title"], existing["text"] = item["title"], item["text"]
        for nid in list(state):
            if nid not in active:
                self.logger.debug("%s: notification resolved: %s" % (dev.name, state[nid]["title"]))
                del state[nid]
        self._save_notif_state()
        self._update_notification_states(dev)
        for item in new_items:
            self.logger.info("%s: new notification: %s" % (dev.name, item["title"]))
        if new_items:
            self._fire("newNotification", dev.id)

    def _sorted_notifications(self, dev_id):
        items = self.notif_state.get(str(dev_id), {}).values()
        return sorted(items, key=lambda n: n.get("firstSeen", ""), reverse=True)

    def _update_notification_states(self, dev):
        items = self._sorted_notifications(dev.id)
        unread = [n for n in items if not n.get("read")]
        latest = unread[0] if unread else None
        dev.updateStatesOnServer([
            {"key": "unreadCount", "value": len(unread)},
            {"key": "totalCount", "value": len(items)},
            {"key": "hasUnread", "value": bool(unread)},
            {"key": "latestTitle", "value": latest["title"] if latest else ""},
            {"key": "latestText", "value": latest["text"] if latest else ""},
            {"key": "notificationsJson", "value": json.dumps(items)[:30000]},
        ])

    def _save_notif_state(self):
        self.pluginPrefs["notificationState"] = json.dumps(self.notif_state)

    def _set_read(self, dev_id, ids, read=True):
        state = self.notif_state.get(str(dev_id), {})
        changed = 0
        for nid in ids:
            item = state.get(nid)
            if item and item.get("read") != read:
                item["read"] = read
                changed += 1
        if changed:
            self._save_notif_state()
            dev = indigo.devices.get(dev_id)
            if dev:
                self._update_notification_states(dev)
        return changed

    # ---------------------------------------------------------------- actions
    def notificationMenu(self, filter="", valuesDict=None, typeId="", targetId=0):
        items = self._sorted_notifications(targetId)
        if not items:
            return [("none", "- no notifications -")]
        return [(n["id"], "%s%s" % (n["title"], "" if n.get("read") else " (unread)")) for n in items]

    def _start(self, dev_id, force_smart=False):
        threading.Thread(target=self.refresh_account, args=(dev_id,),
                         kwargs={"force_smart": force_smart}, daemon=True).start()

    def actionRefreshNow(self, action, dev=None):
        self._start(action.deviceId)

    def actionCheckSmartNow(self, action, dev=None):
        self._start(action.deviceId, force_smart=True)

    def actionMarkRead(self, action, dev=None):
        nid = action.props.get("notificationId", "")
        if nid and nid != "none" and self._set_read(action.deviceId, [nid]):
            self.logger.info("Marked NWL notification as read: %s"
                             % self.notif_state[str(action.deviceId)][nid]["title"])

    def actionMarkAllRead(self, action, dev=None):
        count = self._set_read(action.deviceId, list(self.notif_state.get(str(action.deviceId), {})), True)
        self.logger.info("Marked %d NWL notification(s) as read" % count)

    def actionMarkAllUnread(self, action, dev=None):
        count = self._set_read(action.deviceId, list(self.notif_state.get(str(action.deviceId), {})), False)
        self.logger.info("Marked %d NWL notification(s) as unread" % count)

    # ------------------------------------------------------------------ menus
    def menuRefreshNow(self):
        self.logger.info("Refreshing Northumbrian Water accounts...")
        for dev in self._devices("nwlAccount"):
            self._start(dev.id)

    def menuCheckSmartNow(self):
        self.logger.info("Checking Northumbrian Water smart meter data...")
        for dev in self._devices("nwlAccount"):
            self._start(dev.id, force_smart=True)

    def menuMarkAllRead(self):
        total = 0
        for dev in self._devices("nwlAccount"):
            total += self._set_read(dev.id, list(self.notif_state.get(str(dev.id), {})), True)
        self.logger.info("Marked %d NWL notification(s) as read" % total)

    def menuListNotifications(self):
        any_items = False
        for dev in self._devices("nwlAccount"):
            for n in self._sorted_notifications(dev.id):
                any_items = True
                self.logger.info("%s: %s %s - %s (since %s)" % (dev.name, "   " if n.get("read") else "[!]",
                                                             n["title"], n["text"], n.get("firstSeen", "")))
        if not any_items:
            self.logger.info("No active NWL notifications")
