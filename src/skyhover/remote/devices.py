"""Which phones may connect. Only a hash of each phone's key is kept on the PC."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

CODE_LASTS_S = 180.0
MAX_WRONG = 5
MAX_DEVICES = 10
FORGET_AFTER_S = 60 * 24 * 3600.0  # a phone not seen for this long has to be paired again


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def clean_name(name: object) -> str:
    """A phone's name for itself: short, plain, one line."""
    return re.sub(r"[^\w .,'()-]", "", str(name or ""))[:30].strip() or "Phone"


@dataclass
class Device:
    id: str
    name: str
    key_hash: str
    account: str  # the Tailscale sign-in it was paired with, or ""
    added: float
    seen: float


class Devices:
    """Safe to use from any thread."""

    def __init__(self, path: Path | None, now: Callable[[], float] = time.time) -> None:
        self._path, self._now = path, now
        self._lock = threading.Lock()
        self._devices: dict[str, Device] = {}
        self._code = ""
        self._code_until = 0.0
        self._wrong = 0
        self._load()

    def _load(self) -> None:
        if self._path is None or not self._path.is_file():
            return
        try:
            rows = json.loads(self._path.read_text(encoding="utf-8"))
            self._devices = {r["id"]: Device(**r) for r in rows}
        except (OSError, ValueError, TypeError, KeyError):
            self._devices = {}

    def _save(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(d) for d in self._devices.values()], indent=2), encoding="utf-8")
        tmp.replace(self._path)

    # Pairing: a code shown on the PC, good once and for a short time --------------------------

    def new_code(self) -> str:
        with self._lock:
            self._code, self._code_until, self._wrong = secrets.token_urlsafe(18), self._now() + CODE_LASTS_S, 0
            return self._code

    def cancel_code(self) -> None:
        with self._lock:
            self._code = ""

    def use_code(self, code: object) -> bool:
        """Whether this is the code on the PC's screen. It then stops working."""
        with self._lock:
            if not self._code or self._now() > self._code_until:
                self._code = ""
                return False
            if hmac.compare_digest(str(code or "").encode(), self._code.encode()):
                self._code = ""
                return True
            self._wrong += 1
            if self._wrong >= MAX_WRONG:
                self._code = ""
            return False

    def add(self, name: object, account: str = "") -> tuple[Device, str]:
        """(the phone, its key). The key is given to the phone and not kept here."""
        key = secrets.token_urlsafe(32)
        with self._lock:
            device = Device(secrets.token_hex(6), clean_name(name), _hash(key), account, self._now(), self._now())
            self._devices[device.id] = device
            while len(self._devices) > MAX_DEVICES:
                del self._devices[min(self._devices.values(), key=lambda d: d.seen).id]
            self._save()
        return device, key

    def check(self, key: str, account: str = "") -> Device | None:
        """The phone this key belongs to, if it comes from the account it was paired with."""
        if not key:
            return None
        wanted = _hash(key)
        with self._lock:
            for device in self._devices.values():
                if hmac.compare_digest(device.key_hash, wanted):
                    if device.account != account or self._now() - device.seen > FORGET_AFTER_S:
                        return None
                    if self._now() - device.seen > 60:
                        device.seen = self._now()
                        self._save()
                    return device
        return None

    def remove(self, id: str) -> bool:
        with self._lock:
            found = self._devices.pop(id, None) is not None
            if found:
                self._save()
            return found

    def list(self) -> list[Device]:
        with self._lock:
            return sorted(self._devices.values(), key=lambda d: -d.seen)
