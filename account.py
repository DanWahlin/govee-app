"""Read light details from the user's Govee account, as Govee Home does.

The public API does not give the real segment count of a light that was cut or extended. The
account API does. It is not documented, so the app must work when it is not available.
"""
import http.client
import json
import os
import threading
import time
import uuid
from pathlib import Path

from config import save_config

HOST = "app2.govee.com"
LOGIN_PATH = "/account/rest/account/v2/login"
CODE_PATH = "/account/rest/account/v1/verification"
DEVICES_PATH = "/bff-app/v1/device/list"
# This file contains a password, so it must stay out of the project folder, which is a git repository.
LOGIN_FILE = Path(os.environ.get("STATE_DIRECTORY") or Path.home() / ".govee-app") / "govee-account.json"
CODE_NEEDED = 454
CODE_BY_EMAIL = 8
APP_HEADERS = {"appVersion": "7.4.10", "clientType": "1", "iotVersion": "0"}
USER_AGENT = "GoveeHome/7.4.10 (com.ihoment.GoVeeSensor; build:2; iOS 18.4.0) Alamofire/5.10.2"


class AccountError(RuntimeError):
    """The messages go to the log and the page, so they must not contain account data."""


class Rejected(AccountError):
    def __init__(self, status):
        self.status = status
        super().__init__(
            "Govee needs a new email code. Sign in again." if status == CODE_NEEDED
            else f"Govee did not accept the saved sign-in (code {status}). Sign in again.")


def request(path, headers, payload=None):
    conn = http.client.HTTPSConnection(HOST, timeout=15)
    try:
        conn.request("GET" if payload is None else "POST", path,
                     body=None if payload is None else json.dumps(payload),
                     headers={**APP_HEADERS, "Content-Type": "application/json", **headers})
        response = conn.getresponse()
        raw = response.read()
        if response.status in (401, 403):
            raise Rejected(response.status)
        if response.status != 200:
            raise AccountError(f"The Govee account service is not available (HTTP {response.status}).")
        answer = json.loads(raw)
    except (OSError, http.client.HTTPException, ValueError) as err:
        raise AccountError(f"No valid answer from the Govee account ({type(err).__name__}).") from None
    finally:
        conn.close()
    if not isinstance(answer, dict):
        raise AccountError("No valid answer from the Govee account.")
    if answer.get("status") != 200:
        raise Rejected(answer.get("status"))
    return answer


def _as_dict(value):
    """Govee sends some objects as JSON text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _login_request(path, email, payload):
    # Govee remembers this ID after an email code, so it must stay the same for the account.
    client = uuid.uuid5(uuid.NAMESPACE_DNS, f"govee-light-shows:{email.lower()}").hex
    return request(path, {"clientId": client, "timestamp": str(int(time.time() * 1000)), "User-Agent": USER_AGENT},
                   {**payload, "email": email, "client": client, "clientType": "1"})


def _get_token(email, password, code=None):
    answer = _login_request(LOGIN_PATH, email, {"password": password, **({"code": code} if code else {})})
    token = _as_dict(answer.get("client")).get("token")
    if not isinstance(token, str) or not token:
        raise AccountError("The Govee sign-in answer has no token.")
    return token


class Account:
    """The saved sign-in. The password is necessary because a token is valid for only some days."""

    def __init__(self, path=LOGIN_FILE):
        self.path = path
        self.lock = threading.Lock()

    @property
    def signed_in(self):
        return self.path.is_file()

    def _save(self, email, password, token):
        # Only this user can open the folder, and save_config writes a file that only this user can read.
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            save_config(self.path, {"email": email, "password": password, "token": token})
        except OSError as err:
            raise AccountError(f"The app can't save the sign-in in {self.path.parent}: {err.strerror}.") from None

    def sign_in(self, email, password, code=""):
        """Return False if Govee sent an email code that the user must enter."""
        if not all(isinstance(value, str) for value in (email, password, code)) or not email.strip() or not password:
            raise ValueError("Enter the email and password of your Govee Home app.")
        email, code = email.strip(), code.strip()
        with self.lock:
            try:
                token = _get_token(email, password, code)
            except Rejected as err:
                if err.status != CODE_NEEDED:
                    raise AccountError(f"Govee did not accept the sign-in (code {err.status}). "
                                       "Check the email, the password, and the code.") from None
                if code:
                    raise AccountError("Govee did not accept the code. Clear the code to get a new one.") from None
                try:
                    _login_request(CODE_PATH, email, {"type": CODE_BY_EMAIL})
                except Rejected as err:
                    raise AccountError(f"Govee did not send a code (code {err.status}). Try again later.") from None
                return False
            self._save(email, password, token)
        return True

    def sign_out(self):
        with self.lock:
            self.path.unlink(missing_ok=True)

    def segment_values(self):
        """Return the segment count that Govee has for each device ID. The caller checks the values."""
        with self.lock:
            try:
                login = json.loads(self.path.read_text(encoding="utf-8"))
                email, password, token = login["email"], login["password"], login["token"]
            except (OSError, ValueError, KeyError, TypeError):
                raise AccountError("The saved Govee sign-in can't be read. Sign in again.") from None
            try:
                return _read_segments(token)
            except Rejected:  # expired
                token = _get_token(email, password)
                self._save(email, password, token)
                return _read_segments(token)


def _read_segments(token):
    answer = request(DEVICES_PATH, {"Authorization": f"Bearer {token}"})
    devices = _as_dict(answer.get("data")).get("devices")
    if not isinstance(devices, list):
        raise AccountError("The Govee account answer has no device list.")
    values = {}
    for device in map(_as_dict, devices):
        settings = _as_dict(_as_dict(device.get("deviceExt")).get("deviceSettings"))
        if isinstance(device.get("device"), str) and "segmentCount" in settings:
            values[device["device"].upper()] = settings["segmentCount"]
    return values
