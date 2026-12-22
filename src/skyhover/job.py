"""The job in hand: what was asked, what was said since, and the plan with its open steps.

The model's own conversation is restarted from time to time, so this is what lets it carry
on. It is saved to disk only while the user has memory turned on.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

MAX_EXCHANGES = 8
MAX_STEPS = 40
FORGET_AFTER_S = 45 * 60  # without persistent memory

_FOLLOW_UP_RE = re.compile(
    r"^\W*(?:yes|yep|yeah|yup|sure|ok|okay|alright|right|exactly|perfect|excellent|great|good|nice|cool|no|nope|not|"
    r"go|gotta|keep|continue|carry|resume|finish|do it|do that|try|again|instead|now|then|and|also|next|but|so|"
    r"it|that|this|they|those|these|the same|more|undo|wait|well|you|"
    r"oui|ouais|non|d'accord|parfait|super|bien|vas-y|continue[rz]?|encore|maintenant|ensuite|puis|et|aussi|refais|"
    r"recommence|fais-le|fais ça|ça|c'est|celui-là|la même chose|plus|attends)\b",
    re.I,
)
_ASKS_LEAVE_RE = re.compile(
    r"\b(?:do you want me to|would you like me to|want me to|shall i|should i|may i|can i (?:go ahead|continue|proceed)|"
    r"tell me if you want|let me know if you(?:'d| would)? (?:want|like)|if you want,? i can|say the word|"
    r"(?:veux|voulez|voudrais|voudriez)[- ](?:tu|vous) que je|dois-je|est-ce que je (?:peux|dois)|si (?:tu|vous) (?:veux|voulez))\b",
    re.I,
)


_COMMAND_RE = re.compile(
    r"^\W*(?:please\s+)?(?:open|close|stop|start|find|search|make|build|create|write|type|click|press|send|delete|move|show|play|"
    r"pause|scroll|zoom|go|run|launch|switch|put|turn|add|remove|save|copy|paste|read|tell|what|who|where|when|why|how|"
    r"ouvre|ferme|arrête|lance|cherche|trouve|fais|crée|écris|clique|envoie|supprime|montre|joue|mets|ajoute|enregistre|lis|dis|"
    r"quel|quelle|qui|où|quand|pourquoi|comment)\b",
    re.I,
)


def is_answer(text: str) -> bool:
    """Whether words said after a question are likely the answer: short, and not a request of their own."""
    return len(text.split()) <= 8 and not _COMMAND_RE.match(text)


def is_follow_up(text: str) -> bool:
    """Whether a request leans on what came before: "yep, do it", "now make it bigger"."""
    return bool(_FOLLOW_UP_RE.match(text))


_UNSURE_RE = re.compile(
    r"\b(?:did you mean|do you mean|you mean|did you say|not sure|unsure|unclear|don't understand|do not understand|"
    r"didn't catch|did not catch|which|what do you|could you (?:say|repeat|clarify)|misheard|i heard|(?:don't|do not|can't) (?:know|tell) what (?:that|it|this|you|['\u2018\u201c\"])|"
    r"j'ai entendu|(?:ne )?sais pas ce que|"
    r"veux-tu dire|voulez-vous dire|tu veux dire|vous voulez dire|pas sûre?|pas compris|comprends pas|lequel|laquelle|lesquels|quel(?:le)?s?|"
    r"peux-tu (?:répéter|préciser))\b",
    re.I,
)


def is_unsure(text: str) -> bool:
    """Whether a reply asks what the user meant. Only they can answer that."""
    return bool(_UNSURE_RE.search(text))


def asks_leave(text: str) -> bool:
    """Whether a reply only asks permission to go on with what was already requested."""
    return bool(_ASKS_LEAVE_RE.search(text))


@dataclass
class Step:
    id: int
    text: str
    state: str = "open"  # open | active | done | dropped


@dataclass
class Exchange:
    asked: str
    outcome: str
    at: float


@dataclass
class Job:
    steps: list[Step] = field(default_factory=list)
    talk: list[Exchange] = field(default_factory=list)
    shelved: list[Step] = field(default_factory=list)  # the plan of the job before this one
    model: str = ""  # the model that has been doing it
    path: Path | None = None  # where to keep it, or None for memory only

    # Plan ------------------------------------------------------------------------------

    def add(self, text: str) -> Step:
        if self.steps and not self.open_steps():
            self.steps = []  # the last plan is finished, this is a new one
        for step in self.steps:
            if step.text.lower() == text.lower() and step.state in ("open", "active"):
                return step
        step = Step(max((s.id for s in self.steps), default=0) + 1, text[:160])
        self.steps = [*self.steps, step][-MAX_STEPS:]
        self.save()
        return step

    def set_aside(self) -> None:
        """A different job starts. Keep the unfinished plan, so it can be taken up again."""
        if self.open_steps():
            self.shelved = [Step(s.id, s.text, "open" if s.state == "active" else s.state) for s in self.steps]
        self.steps = []
        self.save()

    def resume(self) -> bool:
        """Go back to the plan that was set aside."""
        if not self.shelved:
            return False
        waiting = self.steps if self.open_steps() else []
        self.steps, self.shelved = self.shelved, waiting
        self.save()
        return True

    def shelved_block(self) -> str:
        left = [s.text for s in self.shelved if s.state in ("open", "active")]
        if not left:
            return ""
        return "[SET ASIDE EARLIER] An unfinished plan: " + "; ".join(left) + ".\nIf the user wants to go on with that, write: task resume"

    def mark(self, id: int, state: str) -> bool:
        step = next((s for s in self.steps if s.id == id), None)
        if step is None:
            return False
        if state == "active":
            for other in self.steps:
                if other.state == "active":
                    other.state = "open"
        step.state = state
        self.save()
        return True

    def open_steps(self) -> list[Step]:
        return [s for s in self.steps if s.state in ("open", "active")]

    def current(self) -> Step | None:
        waiting = self.open_steps()
        return next((s for s in waiting if s.state == "active"), waiting[0] if waiting else None)

    def progress(self) -> tuple[int, int, str] | None:
        """(position, steps in the plan, text) of the current step."""
        step = self.current()
        kept = [s for s in self.steps if s.state != "dropped"]
        return (kept.index(step) + 1, len(kept), step.text) if step else None

    def plan_block(self) -> str:
        if not self.steps:
            return ""
        marks = {"open": "to do", "active": "doing", "done": "done", "dropped": "cancelled"}
        return "[PLAN]\n" + "\n".join(f"{s.id}. {s.text} ({marks[s.state]})" for s in self.steps)

    # Conversation ------------------------------------------------------------------------

    def remember(self, asked: str, outcome: str) -> None:
        self.talk = [*self.talk, Exchange(asked[:400], outcome[:400], time.time())][-MAX_EXCHANGES:]
        self.save()

    def asked(self) -> str:
        """The question the last reply ended with, if the user may be answering it now."""
        if not self.talk or time.time() - self.talk[-1].at > 300:
            return ""
        text = self.talk[-1].outcome.strip()
        return text if text.endswith("?") or is_unsure(text) or asks_leave(text) else ""

    def talk_block(self) -> str:
        if not self.talk:
            return ""
        rows = "\n".join(f"User: {e.asked}\nYou: {e.outcome}" for e in self.talk)
        return f"[EARLIER IN THIS CONVERSATION]\n{rows}"

    def expire(self) -> None:
        """Drop an old job, unless the user asked for things to be remembered."""
        if self.path is None and self.talk and time.time() - self.talk[-1].at > FORGET_AFTER_S:
            self.clear()

    def clear(self) -> None:
        self.steps, self.shelved, self.talk, self.model = [], [], [], ""
        self.save()

    # Disk --------------------------------------------------------------------------------

    def keep_at(self, path: Path | None) -> None:
        """Start (or stop) saving. Stopping also deletes the file."""
        old, self.path = self.path, path
        if path is None:
            if old is not None:
                old.unlink(missing_ok=True)
        elif not self.talk and not self.steps:
            self.load()
        else:
            self.save()

    def load(self) -> None:
        if self.path is None or not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.steps = [Step(int(s["id"]), str(s["text"]), str(s["state"])) for s in raw.get("steps", [])]
            self.shelved = [Step(int(s["id"]), str(s["text"]), str(s["state"])) for s in raw.get("shelved", [])]
            self.talk = [Exchange(str(e["asked"]), str(e["outcome"]), float(e["at"])) for e in raw.get("talk", [])]
            self.model = str(raw.get("model", ""))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.steps, self.talk, self.model = [], [], ""

    def save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            data = {"steps": [asdict(s) for s in self.steps], "shelved": [asdict(s) for s in self.shelved], "talk": [asdict(e) for e in self.talk], "model": self.model}
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass
