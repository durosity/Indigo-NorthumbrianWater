"""
nwl_client.py - client for the Northumbrian Water (nwl.co.uk) customer web API.

This is the JSON API behind the nwl.co.uk "My account" pages. It is unofficial
and undocumented, so it may change without warning.

Session and smart-meter handling follows the findings of Gary Woodhouse's
ha-northumbrian-water (https://github.com/Garywoo/ha-northumbrian-water, MIT),
which established against the live site that:

  * every /api call must carry X-Requested-With: XMLHttpRequest;
  * the cookie jar must be primed with a page load, then reused throughout;
  * the usage endpoints only work after the session has walked
    GetAccountSummary -> AddOrUpdateCustomerSession -> GetAccountDetails;
  * the smart Id_token really lasts ~10 minutes (its JWT exp), whatever
    Expires_in claims, and tokens rotate on every GetSmartAuthToken call;
  * the GetSmartAuthToken response must also be written to the
    smartUserTokenInfo cookie, or usage calls return a hard 401;
  * a stale token comes back as HTTP 200 with Status.Code "Unauthorized";
  * hourly rows are stamped with the interval END in UK local time.
"""

import base64
import json
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    SITE_TZ = ZoneInfo("Europe/London")
except Exception:  # pragma: no cover
    SITE_TZ = None

import requests

BASE_URL = "https://www.nwl.co.uk"
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
TIMEOUT = 60
TOKEN_MARGIN = timedelta(seconds=60)
READING_TYPE_ACTUAL = 1


class NWLError(Exception):
    pass


class NWLAuthError(NWLError):
    """The email/password were refused."""


class NWLSessionError(NWLError):
    """The portal session or token was rejected (recoverable by logging in again)."""


def fld(obj, name, default=None):
    """Read a field the API may return as 'nameField', 'name' or 'Name'."""
    if not isinstance(obj, dict):
        return default
    for key in (name + "Field", name, name[:1].upper() + name[1:]):
        if key in obj and obj[key] is not None:
            return obj[key]
    return default


def _loads(value):
    """Decode a body that may be JSON, or JSON wrapped inside a JSON string."""
    for _ in range(2):
        if isinstance(value, str):
            text = value.strip()
            if text[:1] in ("[", "{", '"'):
                try:
                    value = json.loads(text)
                    continue
                except ValueError:
                    return value
        break
    return value


def _is_unauthorized(payload):
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        status = payload[0].get("Status")
        return isinstance(status, dict) and str(status.get("Code", "")).lower() == "unauthorized"
    if isinstance(payload, dict):
        status = payload.get("Status")
        return isinstance(status, dict) and str(status.get("Code", "")).lower() == "unauthorized"
    return False


def _jwt_expiry(token):
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        exp = json.loads(base64.urlsafe_b64decode(part)).get("exp")
        return datetime.fromtimestamp(int(exp), tz=timezone.utc) if exp else None
    except Exception:
        return None


def parse_date(value):
    """'2026-11-09T00:00:00' -> naive datetime (or None)."""
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value[:19], fmt)
        except ValueError:
            continue
    return None


class NWLClient:
    def __init__(self, email, password, logger=None):
        self.email = email
        self.password = password
        self.logger = logger
        self.bound = None          # (account_id, premise_id) the session is prepared for
        self._new_session()

    # ------------------------------------------------------------------ basics
    def _debug(self, msg):
        if self.logger:
            self.logger.debug(msg)

    def _new_session(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": BASE_URL,
            "Referer": BASE_URL + "/account/",
        })
        self.access_token = None
        self.refresh_token = None
        self.user_profile = None
        self.person_id = None
        self.verification_token = None
        self.id_token = None
        self.id_token_expires = None
        self.logged_in = False

    def _set_site_cookie(self, name, value):
        # The site writes these with jquery.cookie, which percent-encodes the value.
        self.session.cookies.set(name, urllib.parse.quote(value, safe="!'()*-._~"),
                                 domain="www.nwl.co.uk", path="/")

    def _prime(self):
        """Load the account page so the site issues session/affinity cookies."""
        try:
            resp = self.session.get(BASE_URL + "/account/", timeout=TIMEOUT,
                                    headers={"Accept": "text/html"})
            match = re.search(r'<input[^>]*id="VerificationToken"[^>]*>', resp.text)
            if match:
                val = re.search(r'value="([^"]+)"', match.group(0))
                self.verification_token = val.group(1) if val else None
        except requests.RequestException as exc:
            self._debug("Could not prime NWL session: %s" % exc)

    def _request(self, method, path, body=None, headers=None, params=None):
        """One HTTP call. Returns (decoded_body, raw_text). Hard 401 -> NWLSessionError."""
        url = BASE_URL + path
        if method == "GET":
            resp = self.session.get(url, params=params, headers=headers, timeout=TIMEOUT)
        else:
            resp = self.session.post(url, json=body, params=params, headers=headers, timeout=TIMEOUT)
        if resp.status_code == 401:
            raise NWLSessionError("%s: HTTP 401" % path)
        if resp.status_code >= 400:
            raise NWLError("%s: HTTP %s" % (path, resp.status_code))
        text = resp.text
        return _loads(text), text

    # ------------------------------------------------------------------- login
    def login(self):
        self._new_session()
        self._prime()

        data, _ = self._request("POST", "/api/Auth/Login",
                                {"email": self.email, "password": self.password})
        if not isinstance(data, dict):
            raise NWLError("login returned an unexpected response")
        response = data.get("Response")
        if not isinstance(response, dict):
            err = data.get("RestException") or {}
            msg = err.get("Description") or err.get("Message") or "login refused"
            raise NWLAuthError(msg)

        profile = response.get("Profile") or {}
        if profile.get("EmailVerified") is False and "notValidated" in (profile.get("Roles") or []):
            raise NWLAuthError("the account's email address hasn't been verified yet")

        saved, saved_text = self._request("POST", "/api/Auth/SaveUserProfile", {
            "access_token": response.get("access_token"),
            "expires_in": response.get("expires_in"),
            "refresh_token": response.get("refresh_token"),
        })
        if not isinstance(saved, dict):
            raise NWLError("could not load the user profile after login")
        if not isinstance(saved_text, str) or saved_text.strip()[:1] != "{":
            saved_text = json.dumps(saved)

        self.user_profile = saved
        self.access_token = (saved.get("access_token") or response.get("access_token") or "").strip() or None
        self.refresh_token = (saved.get("refresh_token") or response.get("refresh_token") or "").strip() or None
        self.person_id = str(saved.get("PersonId") or profile.get("Uid") or "").strip() or None
        if not self.access_token or not self.person_id:
            raise NWLError("login succeeded but the portal returned no token/PersonId")

        login_info = dict(response)
        login_info["Profile"] = None
        self._set_site_cookie("loginInfoSuccess", json.dumps(login_info))
        self._set_site_cookie("userProfile", saved_text)
        self._set_site_cookie("smartTokenInfo", saved_text)
        self.logged_in = True
        self._debug("NWL login OK")

        if self.bound:
            self._walk_account(*self.bound)

    def _ensure_login(self):
        if not self.logged_in:
            self.login()

    def _call(self, method, path, body=None, headers=None, params=None):
        """Authenticated call; a hard 401 triggers one full re-login (and account walk)."""
        self._ensure_login()
        try:
            return self._request(method, path, body, headers, params)[0]
        except NWLSessionError:
            self._debug("%s: session rejected, logging in again" % path)
            self.login()
            return self._request(method, path, body, headers, params)[0]

    # --------------------------------------------------------- account walk
    def _walk_account(self, account_id, premise_id):
        """Replays what the account page does on load; usage endpoints rely on it."""
        self._request("GET", "/api/Customer/GetAccountSummary", params={"personId": self.person_id})
        self._request("POST", "/api/Customer/AddOrUpdateCustomerSession",
                      ["PersonId:%s" % self.person_id, "AccountId:%s" % account_id])
        data, _ = self._request("POST", "/api/Customer/GetAccountDetails",
                                {"AccountId": account_id, "PremiseId": premise_id,
                                 "PersonId": self.person_id})
        return data

    def get_accounts(self):
        self._ensure_login()
        data = self._call("GET", "/api/Customer/GetAccountSummary", params={"personId": self.person_id})
        accounts = fld(data, "Accounts") or []
        return [{
            "accountId": str(fld(a, "accountID", "") or fld(a, "AccountID", "") or "").strip(),
            "premiseId": str(fld(a, "premiseID", "") or fld(a, "PremiseID", "") or "").strip(),
            "address": fld(a, "propertyAddress", ""),
        } for a in accounts]

    def bind_account(self, account_id, premise_id):
        """Prepare the session for this account and return its details."""
        self.bound = (account_id, premise_id)
        self._ensure_login()
        try:
            data = self._walk_account(account_id, premise_id)
        except NWLSessionError:
            self.login()   # login() replays the walk because self.bound is set
            data, _ = self._request("POST", "/api/Customer/GetAccountDetails",
                                    {"AccountId": account_id, "PremiseId": premise_id,
                                     "PersonId": self.person_id})
        status = fld(data, "status")
        if status is not None and str(fld(status, "code", "0")) != "0":
            raise NWLError("account details: %s" % fld(status, "message", "error"))
        return fld(data, "accountDetail") or {}

    # --------------------------------------------------------------- billing
    def get_bills_payments(self, account_id, years=3):
        today = date.today()
        try:
            start = today.replace(year=today.year - years)
        except ValueError:
            start = today.replace(year=today.year - years, day=28)
        data = self._call("POST", "/api/BillsPayments/GetBillsPayments",
                          {"AccountID": account_id, "DateFrom": start.isoformat(),
                           "DateTo": today.isoformat(), "TransactionGroup": 0})
        return fld(data, "billsAndPayments") or []

    def get_meter_read_history(self, account_id, premise_id, serial):
        data = self._call("POST", "/api/Customer/GetMeterReadHistory",
                          {"accountIdField": account_id, "premiseIdField": premise_id,
                           "badgeNumberField": serial})
        return fld(data, "meterReads") or []

    def get_area_events(self, postcode, easting, northing, limit="5"):
        if not self.verification_token:
            self._prime()
        data = self._call("POST", "/api/ActivityManagement/GetEvents",
                          {"area": "N", "postcode": postcode, "lat": 0, "lng": 0,
                           "easting": easting, "northing": northing, "recLimit": limit},
                          headers={"RequestVerificationToken": self.verification_token or ""})
        return fld(data, "Event") or []

    # ----------------------------------------------------------- smart meter
    def _rotate_token(self):
        payload, raw = self._request("POST", "/api/Customer/GetSmartAuthToken",
                                     {"access_token": self.access_token})
        if not isinstance(payload, dict) or not payload.get("Id_token"):
            shape = ", ".join(sorted(payload)) if isinstance(payload, dict) else type(payload).__name__
            raise NWLSessionError("GetSmartAuthToken returned no Id_token (%s)" % shape)
        # The server reads this cookie back; without it usage calls 401.
        raw_json = raw.strip()
        if raw_json[:1] == '"':
            raw_json = json.loads(raw_json)
        self._set_site_cookie("smartUserTokenInfo", raw_json if isinstance(raw_json, str) else json.dumps(payload))
        if payload.get("Access_token"):
            self.access_token = str(payload["Access_token"]).strip()
        if payload.get("Refresh_token"):
            self.refresh_token = str(payload["Refresh_token"]).strip()
        self.id_token = str(payload["Id_token"])
        self.id_token_expires = _jwt_expiry(self.id_token) or (
            datetime.now(timezone.utc) + timedelta(seconds=min(int(payload.get("Expires_in") or 600), 600)))
        return self.id_token

    def _id_token_value(self, force=False):
        if (not force and self.id_token and self.id_token_expires
                and datetime.now(timezone.utc) + TOKEN_MARGIN < self.id_token_expires):
            return self.id_token
        self._ensure_login()
        try:
            return self._rotate_token()
        except NWLError:
            self._debug("Smart token rotation failed, logging in again")
            self.login()
            return self._rotate_token()

    def _usage_call(self, path, account_id, serial, start_date):
        for attempt in range(2):
            token = self._id_token_value(force=attempt > 0)
            try:
                payload, _ = self._request("POST", path, {
                    "AccountId": account_id, "Authorization": token,
                    "MeterSerial": serial, "StartDate": start_date})
            except NWLSessionError:
                if attempt:
                    raise
                self._debug("%s: session rejected, rebuilding" % path)
                self.login()
                continue
            if not _is_unauthorized(payload):
                return payload
            self._debug("%s: token reported Unauthorized, rotating" % path)
        raise NWLSessionError("the portal kept rejecting the smart meter token")

    def get_daily_usage(self, account_id, serial):
        """Portal's own daily totals (recent window; UTC days). [{Date, LitreValue, MonetaryValue, ...}]"""
        payload = self._usage_call("/api/Customer/GetDailyWaterUsage", account_id, serial,
                                   (date.today() - timedelta(days=30)).isoformat() + "T00:00:00")
        return payload if isinstance(payload, list) else []

    def get_smart_alert_status(self, account_id, serial, start_date):
        """Leak / high-usage flags: {"usageAlertState": [0 = leak, 1 = high usage]}."""
        payload = self._usage_call("/api/Customer/GetSmartMeterAlertStatus", account_id, serial,
                                   start_date or "")
        return payload if isinstance(payload, dict) else {}

    def get_hourly_usage(self, account_id, serial, day):
        """Hourly readings for one UK local day: list of dicts
        {start (aware UTC datetime), litres, cost, estimated}."""
        payload = self._usage_call("/api/Customer/GetHourlyWaterUsage", account_id, serial,
                                   day.isoformat() + "T00:00:00")
        return parse_hourly(payload)

    def logout(self):
        try:
            if self.logged_in:
                self.session.post(BASE_URL + "/api/Auth/Logout", json={}, timeout=TIMEOUT)
        except Exception:
            pass
        self.logged_in = False


def parse_hourly(payload):
    """Hourly rows carry the interval END as UK wall-clock time; convert to UTC start."""
    if not isinstance(payload, list):
        return []
    rows, used, seen = [], set(), set()
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        raw, litres = entry.get("Date"), entry.get("LitreValue")
        if not raw or litres is None:
            continue
        try:
            naive_end = datetime.fromisoformat(str(raw))
        except ValueError:
            continue
        fold = 1 if naive_end in seen else 0
        seen.add(naive_end)
        if SITE_TZ is not None:
            end = naive_end.replace(tzinfo=SITE_TZ, fold=fold).astimezone(timezone.utc)
        else:
            end = naive_end.replace(tzinfo=timezone.utc)
        start = end - timedelta(hours=1)
        if start in used:
            start += timedelta(hours=1)
            if start in used:
                continue
        used.add(start)
        rtype = entry.get("ReadingType")
        try:
            estimated = rtype is not None and int(rtype) != READING_TYPE_ACTUAL
        except (TypeError, ValueError):
            estimated = False
        rows.append({"start": start, "litres": float(litres),
                     "cost": float(entry.get("MonetaryValue") or 0.0), "estimated": estimated})
    rows.sort(key=lambda r: r["start"])
    return rows


def local_day(dt_utc):
    """UK local date for an aware UTC datetime."""
    return dt_utc.astimezone(SITE_TZ).date() if SITE_TZ is not None else dt_utc.date()
