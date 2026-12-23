"""Jobs at a set time: understanding "every Friday at 4", and knowing what is due.

Times are the PC's own. Nothing here starts a job; see routine.py.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
EVERY = {"day": "Every day", "weekday": "Monday to Friday", "week": "Every week", "month": "Every month", "once": "Once"}


@dataclass
class Plan:
    id: int = 0
    text: str = ""
    every: str = "day"  # day | weekday | week | month | once
    at: str = "09:00"
    day: int = 0  # week: 0 is Monday. month: 1 to 31
    date: str = ""  # once: YYYY-MM-DD
    mouse: bool = True  # needs the mouse and screen, so not while the PC is in use
    on: bool = True
    last: str = ""  # the time it was last meant for, so that nothing runs twice

    def time(self) -> dt.time:
        hours, _, minutes = self.at.partition(":")
        return dt.time(int(hours), int(minutes or 0))

    def valid(self) -> bool:
        try:
            self.time()
            if self.every == "once":
                dt.date.fromisoformat(self.date)
        except ValueError:
            return False
        return bool(self.text.strip()) and self.every in EVERY and (0 <= self.day <= 6 if self.every == "week" else 1 <= self.day <= 31 if self.every == "month" else True)

    def _falls_on(self, day: dt.date) -> bool:
        if self.every == "once":
            return day.isoformat() == self.date
        if self.every == "weekday":
            return day.weekday() < 5
        if self.every == "week":
            return day.weekday() == self.day
        if self.every == "month":  # the 31st is the last day of shorter months
            last = (day.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
            return day.day == min(self.day, last.day)
        return True

    def next(self, now: dt.datetime) -> dt.datetime | None:
        """The first time after `now`."""
        for ahead in range(0, 370):
            day = now.date() + dt.timedelta(days=ahead)
            when = dt.datetime.combine(day, self.time())
            if self._falls_on(day) and when > now:
                return when
        return None

    def due(self, now: dt.datetime) -> dt.datetime | None:
        """The latest time that has come and was not dealt with yet, within the last month."""
        if not self.on or not self.last:
            return None
        since = dt.datetime.fromisoformat(self.last)
        for back in range(0, 32):
            day = now.date() - dt.timedelta(days=back)
            when = dt.datetime.combine(day, self.time())
            if self._falls_on(day) and when <= now:
                return when if when > since else None
        return None

    def words(self) -> str:
        """`every Friday at 4:00 PM`"""
        if self.every == "week":
            when = f"every {DAYS[self.day]}"
        elif self.every == "month":
            when = f"every month on the {self.day}{'th' if 10 < self.day < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(self.day % 10, 'th')}"
        elif self.every == "once":
            date = dt.date.fromisoformat(self.date)
            when = f"on {DAYS[date.weekday()]}, {date.strftime('%B')} {date.day}"
        else:
            when = {"day": "every day", "weekday": "Monday to Friday"}[self.every]
        return f"{when} at {clock(self.time())}"


def clock(t: dt.time) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


class Schedules:
    """Used from the app's own thread only."""

    def __init__(self, path: Path, now: Callable[[], dt.datetime] = dt.datetime.now) -> None:
        self.path, self.now = path, now
        self.plans: list[Plan] = []
        self.on_change: Callable[[], None] = lambda: None
        known = {f.name for f in fields(Plan)}
        with contextlib.suppress(OSError, ValueError, TypeError, AttributeError):
            for row in json.loads(path.read_text(encoding="utf-8")):
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    plan = Plan(**{k: v for k, v in row.items() if k in known})
                    if plan.valid():
                        self.plans.append(plan)

    def save(self) -> None:
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps([asdict(p) for p in self.plans], indent=1), encoding="utf-8")
            tmp.replace(self.path)
        self.on_change()

    def add(self, plan: Plan) -> Plan:
        plan.id = max((p.id for p in self.plans), default=0) + 1
        plan.last = self.now().isoformat(timespec="seconds")  # not for times before it was made
        self.plans.append(plan)
        self.save()
        return plan

    def remove(self, id: int) -> None:
        self.plans = [p for p in self.plans if p.id != id]
        self.save()

    def switch(self, id: int, on: bool) -> None:
        for plan in self.plans:
            if plan.id == id:
                plan.on = on
                plan.last = self.now().isoformat(timespec="seconds")  # what was missed while off stays missed
        self.save()

    def handled(self, plan: Plan, when: dt.datetime) -> None:
        plan.last = when.isoformat(timespec="seconds")
        if plan.every == "once":
            self.plans = [p for p in self.plans if p.id != plan.id]
        self.save()

    def due(self) -> list[tuple[Plan, dt.datetime]]:
        now = self.now()
        found = [(p, when) for p in self.plans if (when := p.due(now)) is not None]
        return sorted(found, key=lambda f: f[1])


# From words ----------------------------------------------------------------------------------------

_DAY = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4, "samedi": 5, "dimanche": 6,
}  # fmt: skip
_DAYS_RE = "|".join(_DAY)
_TIME = (
    r"(?:(?:at|around|à|a|vers)\s+)(?:(?P<h>\d{1,2})(?:\s*[:h.]\s*(?P<m>\d{2}))?(?:\s*(?:h|heures?|o'?clock))?(?:\s*(?P<half>a\.?m\.?|p\.?m\.?))?"
    r"(?!\s*(?:%|percent|euros?|dollars?|\d))|(?P<word>noon|midnight|midi|minuit))"
)
_REPEAT = (
    rf"(?:(?:every|each|chaque)\s+(?P<unit>day|morning|evening|night|afternoon|weekday|workday|month|jour|matin|soir|mois|{_DAYS_RE})|"
    rf"tous les (?P<fr>jours|matins|soirs|mois|(?:{_DAYS_RE})s)|(?P<adv>daily|on weekdays|en semaine)|on (?P<plural>(?:{_DAYS_RE})s))"
    r"(?:\s+(?:on\s+)?(?:the\s+|le\s+)?(?P<nth>\d{1,2})(?:st|nd|rd|th|er)?(?!\s*[:h\d]))?"
)
_ONCE = rf"(?:(?P<rel>today|tonight|tomorrow|this (?:morning|afternoon|evening)|aujourd'hui|ce soir|demain)|(?:on |this |next |ce )?(?P<oday>{_DAYS_RE}))"
_IN_RE = re.compile(r"^\W*(?:in|dans)\s+(?P<n>\d{1,3}|a|an|une?|half an|une demi)\s*[- ]?(?P<u>minutes?|min|hours?|heures?|h)\b\W*(?P<text>.{3,})$", re.I | re.S)
_FRONT_RE = re.compile(rf"^\W*(?:{_REPEAT})(?:\W+{_TIME})?\b\W*(?P<text>.{{3,}})$", re.I | re.S)
_TIME_FRONT_RE = re.compile(rf"^\W*{_TIME}\W+(?:{_REPEAT})\b\W*(?P<text>.{{3,}})$", re.I | re.S)
_BACK_RE = re.compile(rf"^(?P<text>.{{3,}}?)\W+(?:{_REPEAT})(?:\W+{_TIME})?\W*$", re.I | re.S)
_BACK_TIME_RE = re.compile(rf"^(?P<text>.{{3,}}?)\W+{_TIME}\W+(?:{_REPEAT})\W*$", re.I | re.S)
_ONCE_RE = re.compile(rf"^\W*{_ONCE}\W+{_TIME}\b\W*(?P<text>.{{3,}})$", re.I | re.S)
_AT_RE = re.compile(rf"^\W*{_TIME}\W+(?:{_ONCE}\b\W*)?(?P<text>.{{3,}})$", re.I | re.S)
# Putting something in a calendar is itself a job, unless the sentence begins with the time
_CALENDAR_RE = re.compile(r"\b(meeting|event|appointment|alarm|reminder|calendar|invite|réunion|rendez-vous|rappel|calendrier|agenda|alarme)\b", re.I)
_LOOK_UP_RE = re.compile(
    r"^\W*(?:please )?(?:look up|search (?:for|the web)|find out|google|check (?:the |what the )?(?:weather|news|forecast|price|prices)|what|who|when|where|how (?:much|many)|"
    r"tell me|give me|summari[sz]e the (?:news|headlines|weather)|cherche|trouve|vérifie la météo|quel|quelle|dis-moi|donne-moi|résume les nouvelles)\b",
    re.I,
)
_ON_SCREEN_RE = re.compile(
    r"\b(open|click|type|save|file|folder|email|mail|inbox|window|screen|tab|app|excel|word|spreadsheet|document|photos?|desktop|download|my|this|"
    r"ouvre|clique|fichier|dossier|courriel|fenêtre|écran|mon|ma|mes|ce|cette)\b", re.I,
)  # fmt: skip


def needs_mouse(text: str) -> bool:
    """Whether a job has to use the screen. Plain look-ups on the web do not."""
    return not (_LOOK_UP_RE.match(text) and not _ON_SCREEN_RE.search(text))


def _clock(m: re.Match, usual: str = "") -> str:
    """The time in a match. Without am or pm, 1 to 6 is the afternoon, as people mean it."""
    word = (m["word"] or "").lower()
    if word:
        return "12:00" if word in ("noon", "midi") else "00:00"
    if m["h"] is None:
        return usual
    hours, minutes, half = int(m["h"]), int(m["m"] or 0), (m["half"] or "").lower().replace(".", "")
    if half and 1 <= hours <= 12:
        hours = hours % 12 + (12 if half == "pm" else 0)
    elif not half and 1 <= hours <= 6 and "h" not in m[0].lower().split(m["h"], 1)[1][:3]:
        hours += 12
    return f"{hours:02d}:{minutes:02d}" if hours < 24 and minutes < 60 else ""


def _repeat(m: re.Match) -> tuple[str, int, str]:
    """(every, day, usual time)"""
    unit = (m["unit"] or m["fr"] or m["adv"] or m["plural"] or "").lower()
    single = unit.rstrip("s") if unit not in ("mois", "on weekdays") else unit
    if single in _DAY:
        return "week", _DAY[single], "09:00"
    if single in ("weekday", "workday", "on weekdays", "en semaine"):
        return "weekday", 0, "09:00"
    if single in ("month", "mois"):
        return "month", max(1, min(31, int(m["nth"] or 1))), "09:00"
    return "day", 0, {"morning": "08:00", "matin": "08:00", "evening": "18:00", "soir": "18:00", "night": "21:00", "afternoon": "14:00"}.get(single, "09:00")


def parse(text: str, now: dt.datetime) -> Plan | None:
    """A job for later, or None if the sentence is an ordinary request."""
    if m := _IN_RE.match(text):
        amount = {"a": 1, "an": 1, "un": 1, "une": 1, "half an": 0.5, "une demi": 0.5}.get(m["n"].lower(), None)
        amount = float(m["n"]) if amount is None else amount
        when = now + dt.timedelta(minutes=amount * (60 if m["u"].lower().startswith("h") else 1))
        when = (when + dt.timedelta(seconds=59)).replace(second=0, microsecond=0)
        return _plan(m["text"], "once", when.strftime("%H:%M"), date=when.date().isoformat())
    for pattern, front in ((_FRONT_RE, True), (_TIME_FRONT_RE, True), (_BACK_TIME_RE, False), (_BACK_RE, False)):
        if (m := pattern.match(text)) and (front or not _CALENDAR_RE.search(text)):
            every, day, usual = _repeat(m)
            return _plan(m["text"], every, _clock(m, usual), day=day)
    if m := _ONCE_RE.match(text) or _AT_RE.match(text):
        at = _clock(m)
        if not at:
            return None
        rel, named = (m["rel"] or "").lower(), (m["oday"] or "").lower()
        if rel in ("tonight", "ce soir", "this evening") and int(at[:2]) < 12 and not m["half"]:
            at = f"{int(at[:2]) + 12:02d}{at[2:]}"
        day = now.date()
        if rel in ("tomorrow", "demain"):
            day += dt.timedelta(days=1)
        elif named:
            day += dt.timedelta(days=(_DAY[named] - day.weekday()) % 7)
        when = dt.datetime.combine(day, dt.time.fromisoformat(at))
        if when <= now:
            if rel in ("today", "tonight", "ce soir", "aujourd'hui") or rel.startswith("this"):
                return None
            when += dt.timedelta(days=7 if named else 1)
        return _plan(m["text"], "once", at, date=when.date().isoformat())
    return None


def _plan(text: str, every: str, at: str, *, day: int = 0, date: str = "") -> Plan | None:
    task = re.sub(r"^\W*(?:please|then|and|puis|et)\s+", "", text.strip(" ,.;:\n"), flags=re.I)
    plan = Plan(text=task[:1].upper() + task[1:], every=every, at=at, day=day, date=date, mouse=needs_mouse(task))
    return plan if at and len(task.split()) >= 2 and plan.valid() else None
