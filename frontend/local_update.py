"""Opt-in Windows release discovery. The offline catalogue remains independent."""
import base64
from contextlib import closing
import csv
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
from http.client import HTTPException
import io
import json
from math import ceil
from pathlib import Path
import re
import sys
from threading import Lock
import time
from typing import NamedTuple

from sciauto import public_http
from workbench import release_catalog


VERSION = release_catalog.PRODUCT_VERSION
# Increment with the desktop build, independently of the last published catalogue.
BUILD_TAG = f"v{VERSION}-r19"
TAG = re.compile(rf"v{re.escape(VERSION)}-r([1-9][0-9]{{0,5}})")
ASSETS = tuple(name for name, _, _ in release_catalog._WINDOWS_ASSETS)
HOST = "api.github.com"
PATH = "/repos/Frrrrred/SCIAuto/releases"
API = f"https://{HOST}{PATH}"
PUBLIC = "https://github.com/Frrrrred/SCIAuto/releases"
LIMIT = 512 * 1024
TTL = 3600
DEFAULT_BACKOFF = 60
MAX_BACKOFF = 3600


def _hash(value, length):
    return isinstance(value, str) and len(value) == length and value != "0"*length and bool(re.fullmatch("[a-f0-9]+", value))


def _owned(profile):
    """Only the venv which actually loaded this version may advertise its build number."""
    site = Path(sys.prefix)/"Lib/site-packages"
    module = site/"frontend/local_update.py"
    if Path(__file__).resolve() != module.resolve() or Path(profile["venvPython"]) != Path(sys.executable):
        return False
    record = (site/f"sciauto-{VERSION}.dist-info/RECORD").read_bytes()
    if hashlib.sha256(record).hexdigest() != profile["installedRecordSHA256"]:
        return False
    data = module.read_bytes()
    encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode("ascii").rstrip("=")
    rows = csv.reader(io.StringIO(record.decode("utf-8")))
    return ["frontend/local_update.py", "sha256="+encoded, str(len(data))] in rows


def current_tag(profile):
    if sys.platform != "win32" or profile.get("mode") != "local-python" or profile.get("version") != VERSION:
        return ""
    if not _hash(profile.get("applicationCommit"), 40) or not _hash(profile.get("wheelSHA256"), 64):
        return ""
    try:
        return BUILD_TAG if _owned(profile) else ""
    except (KeyError, TypeError, ValueError, OSError, csv.Error):
        return ""


def _require(condition):
    if not condition:
        raise ValueError("Invalid desktop release")


def _asset(row, tag):
    name, asset_id = row["name"], row["id"]
    _require(type(asset_id) is int and asset_id > 0)
    _require(name in ASSETS and row["state"] == "uploaded")
    _require(type(row["size"]) is int and row["size"] > 0)
    _require(row["url"] == f"{API}/assets/{asset_id}")
    _require(row["browser_download_url"] == f"{PUBLIC}/download/{tag}/{name}")
    _require(isinstance(row["digest"], str) and row["digest"].startswith("sha256:"))
    _require(_hash(row["digest"][7:], 64))
    return asset_id


def _validate(release):
    tag, release_id = release["tag_name"], release["id"]
    _require(TAG.fullmatch(tag) and type(release_id) is int and release_id > 0)
    _require(release["draft"] is False and release["prerelease"] is False)
    _require(release["url"] == f"{API}/{release_id}" and release["html_url"] == f"{PUBLIC}/tag/{tag}")
    published = datetime.strptime(release["published_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    _require(published.timestamp() <= time.time() + 300)
    assets = release["assets"]
    _require(sorted(row["name"] for row in assets) == sorted(ASSETS))
    _require(len({_asset(row, tag) for row in assets}) == len(ASSETS))
    return tag


def _unique(pairs):
    _require(len(dict(pairs)) == len(pairs))
    return dict(pairs)


class _Limited(Exception):
    """Carry only a bounded retry deadline, never a response or raw headers."""


def _retry_after(value, now):
    if not value or len(value) > 64:
        return None
    if re.fullmatch("[0-9]+", value):
        return now + int(value)
    try:
        date = parsedate_to_datetime(value)
        return date.timestamp() if date.tzinfo is not None else None
    except (OSError, ValueError, TypeError, OverflowError):
        return None


def _reject_or_backoff(reply):
    now = time.time()
    fields = {"retry-after", "x-ratelimit-remaining", "x-ratelimit-reset"}
    headers = {key.lower(): str(value).strip() for key, value in reply.headers.items() if key.lower() in fields}
    until = _retry_after(headers.get("retry-after"), now)
    if reply.status == 403 and headers.get("x-ratelimit-remaining") != "0" and until is None:
        raise OSError("GitHub unavailable")
    if until is None or until <= now:
        reset = headers.get("x-ratelimit-reset", "")
        until = int(reset) if re.fullmatch("[0-9]{1,12}", reset) else 0
    deadline = until if until > now else now + DEFAULT_BACKOFF
    raise _Limited(min(deadline, now + MAX_BACKOFF))


def _latest():
    # One fixed request. No redirects, cookie jar, local identifiers or installed version.
    addresses = public_http.public_addresses(HOST, 443)
    with public_http.connection(HOST, addresses, 443, public_http.configured_proxy(HOST)) as conn:
        conn.request("GET", PATH+"/latest", headers={
            "Accept": "application/vnd.github+json", "User-Agent": "SCIAuto-Desktop",
            "Accept-Encoding": "identity", "Cache-Control": "no-cache",
        })
        with closing(conn.getresponse()) as reply:
            if reply.status in (403, 429):
                _reject_or_backoff(reply)
            if reply.status >= 500:
                raise OSError("GitHub unavailable")
            _require(reply.status == 200 and reply.headers.get("Content-Type", "").split(";")[0] == "application/json")
            data = reply.read(LIMIT+1)
    _require(len(data) <= LIMIT)
    return _validate(json.loads(data, object_pairs_hook=_unique))


class Result(NamedTuple):
    status: str = "unchecked"
    tag: str = ""
    checked: int = 0
    success: int = 0
    retry_at: float = 0

    def remaining(self, now):
        return ceil(self.retry_at - now) if self.checked <= now < self.retry_at else 0


def _refresh(previous):
    try:
        tag = _latest()
    except _Limited as exc:
        return Result("limited", "", int(time.time()), previous.success, exc.args[0])
    except (OSError, HTTPException, public_http.DestinationError):
        status = "offline"
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        status = "invalid"
    else:
        now = int(time.time())
        return Result("verified", tag, now, now)
    return Result(status, "", int(time.time()), previous.success)


def _compare(current, latest):
    installed = TAG.fullmatch(current)
    if not installed:
        return "unknown"
    return "available" if int(TAG.fullmatch(latest)[1]) > int(installed[1]) else "current"


def _summary(record, current, cached):
    now = time.time()
    wait = record.remaining(now)
    if not wait and (record.status == "limited" or not 0 <= now-record.checked < TTL):
        record = Result(success=record.success)
    status = _compare(current, record.tag) if record.tag else record.status
    available = status == "available"
    result = dict(status=status, currentTag=current, latestTag=record.tag, checkedAt=record.checked,
                  lastSuccessAt=record.success, cached=cached and bool(record.checked),
                  assets=list(ASSETS) if available else [],
                  releaseUrl=f"{PUBLIC}/tag/{record.tag}" if available else "")
    if wait:
        result.update(retryAt=ceil(record.retry_at), retryAfterSeconds=wait)
    return result


class UpdateCheck:
    """Share overlapping clicks, never make an offline snapshot wait for network I/O."""
    def __init__(self):
        self.lock = Lock()
        self.record = Result()

    def read(self, profile, *, refresh=False):
        observed = self.record
        cached = not refresh
        if refresh:
            with self.lock:
                if self.record.remaining(time.time()):
                    cached = True
                elif self.record is observed:
                    self.record = _refresh(observed)
        return _summary(self.record, current_tag(profile), cached)
