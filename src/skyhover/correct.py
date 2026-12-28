"""Words said while a job runs: do they change that job, hold it, or ask for something new?

Nothing here changes the words. They go to the model as they were said; this only decides where they
go. When that is not clear, SkyHover asks.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable

from .job import is_answer

_LEAD = r"^\W*(?:(?:oh|oops|ooh|sorry|um+|uh+|euh|well|ok|okay|hey|please|skyhover|pardon|oups|ah|bon|ben)\W+)*"
_HOLD = re.compile(
    _LEAD + r"(?:no\W+|non\W+)?(?:wait|hold on|hang on|hold it|one (?:moment|second|sec)|just a (?:moment|second|sec|minute)|attends|attendez|"
    r"une (?:minute|seconde)|un (?:instant|moment))(?:\W+(?:wait|please|a (?:moment|second|sec|minute)|attends|s'il te pla[iî]t))*\W*$",
    re.I,
)
_CHANGE = re.compile(
    _LEAD + r"(?:"
    r"no(?!\W+(?:problem|worries|more\b|one\b|idea))\b|nope\b|wait\b|hold on\b|hang on\b|actually\b|scratch that\b|i (?:meant|mean|said)\b|"
    r"make (?:it|that|them|those|this)\b|not (?:that|this|the|those|these|there|in|on|to|a|an|my|like)\b|instead\b|"
    r"change (?:it|that|them) (?:to|into)\b|(?:forget|leave out|skip|drop|ignore) (?:the|that|this|it|about|those)\b|"
    r"(?:don'?t|do not)\b|(?:it|that) (?:should|has to|needs to) be\b|rather\b|"
    r"non(?!\W+(?:merci|plus)\W*$)\b|attends\b|en fait\b|plut[oô]t\b|je (?:voulais|veux) dire\b|j'ai dit\b|"
    r"pas (?:ça|ca|celui|celle|ceux|le|la|les|l'|un|une|dans|sur|à|en)\b|(?:oublie|laisse|enlève|saute|ignore) (?:ça|ca|le|la|les)\b|"
    r"(?:ne |n')\w+ pas\b|change (?:ça|ca|le|la) (?:en|pour)\b|mets (?:plut[oô]t|(?:ça|ca) (?:en|plut[oô]t))\b"
    r")|\b(?:instead|rather than \w.*|plut[oô]t|à la place)\W*$",
    re.I | re.S,
)
# A sentence that goes on with the one before it
_GOES_ON = re.compile(
    r"^\W*(?:and|but|or|with|without|for|from|to|into|in|on|at|by|using|called|named|so that|because|except|only|if|unless|before|after|which|"
    r"that|the one|the|as|like|under|over|between|until|about|of|et|mais|ou|avec|sans|pour|de|du|des|dans|sur|à|au|aux|chez|vers|qui|que|"
    r"parce que|sauf|seulement|si|avant|après|celui|celle|le|la|les|comme|sous|entre|jusqu'à?)\b",
    re.I,
)


def holds(text: str) -> bool:
    """Only "wait": they are about to say what is wrong, so the job should not run on."""
    return bool(_HOLD.match(text))


def changes(text: str) -> bool | None:
    """True: this changes the running job. False: it is something else. None: ask."""
    if _CHANGE.search(text):
        return True
    return None if is_answer(text) else False


def goes_on(text: str) -> bool:
    """Whether words right after a request belong to it: "...and answer Dana", "the one from Friday"."""
    return bool(_GOES_ON.match(text)) or is_answer(text)


# For the model --------------------------------------------------------------------------------

_TOLD = (
    "[THE USER SPOKE WHILE YOU WORKED] {how}: {words}\n"
    "This is about the job you are doing. Your last reply was dropped, and the steps in it that are not listed as done did not happen. "
    "Keep what still fits, put right what no longer does, and go on from the screen as it is now. Do not start over."
)


class More:
    """What was said about the running job and has not reached the model yet. Safe from any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open = False
        self._said: list[tuple[str, bool, bool]] = []  # words, whether they only finish the request, spoken

    @property
    def waiting(self) -> bool:
        return bool(self._said)

    def begin(self) -> None:
        with self._lock:
            self._open, self._said = True, []

    def add(self, text: str, *, goes_on: bool = False, spoken: bool = False) -> bool:
        with self._lock:
            if self._open and text.strip():
                self._said.append((text.strip(), goes_on, spoken))
                return True
            return False

    def close(self) -> bool:
        """The job is finished, unless something was said just now: then False."""
        with self._lock:
            if self._said:
                return False
            self._open = False
            return True

    def end(self) -> list[str]:
        """What came too late for this job, so that it is not lost."""
        with self._lock:
            late, self._open, self._said = [text for text, _g, _s in self._said], False, []
            return late

    def take(self, task: str, heard: Callable[[str], str]) -> tuple[str, str]:
        """(the request as it is now, what the model is told). `heard`: a note on spoken words."""
        with self._lock:
            said, self._said = self._said, []
        for text, goes_on, _spoken in said:
            task = f"{task} {text}" if goes_on else f'{task} (Said later, and it counts more: "{text}")'
        words = " / ".join(f'"{text}"' for text, _g, _s in said)
        how = "They had not finished, and went on" if all(g for _t, g, _s in said) else "They say"
        told = _TOLD.format(how=how, words=words)
        spoken = " ".join(text for text, _g, s in said if s)
        return task, told + (f"\n{heard(spoken)}" if spoken else "")
