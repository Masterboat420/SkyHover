"""Paying, signing in and signing: these ask every time, also when asking before risky steps is off.

Freefall's safety check knows the words, in many languages. This says what they mean for people, keeps
one form from turning into five questions, and leaves out what only looks alike.
"""

from __future__ import annotations

import re

# Pretends that the user asked for each of these. The safety check then asks instead of refusing, and SkyHover asks the user
EVERY_REQUEST = "lock my screen, put the computer to sleep, log out, restart the computer, shut down the computer, force quit the app"

# Picking one of these chooses something; it does not carry it out
_CHOICES = frozenset("listitem treeitem row tab header checkbox radiobutton".split())
_ALSO_PAYS = re.compile(r"^\W*(?:r[ée]server(?: maintenant| et payer)?|(?:faire|effectuer|valider|confirmer)? ?(?:le |un |mon )?virement|envoyer de l['’]argent)\W*$", re.I)
_KINDS = (("sign_in", "credentials"), ("pay", "payment"), ("sign", "signature"))
_PLAIN = {
    "sign_in": ("This signs in somewhere.", "Ça connecte à un compte."),
    "pay": ("This may cost money.", "Ça peut coûter de l'argent."),
    "sign": ("This signs something.", "Ça signe quelque chose."),
    "lock": ("This locks the PC.", "Ça verrouille le PC."),
    "quit": ("This closes a program without saving.", "Ça ferme un programme sans enregistrer."),
    "fields": ("This fills in several fields at once.", "Ça remplit plusieurs champs à la fois."),
}


def kind_of(reason: str) -> str:
    """"sign_in", "pay", "sign", "lock", "quit" or "fields" for a reason that always asks, else ""."""
    if not reason.startswith("always asks:"):
        return ""
    about = reason.split(":", 1)[1].strip()
    for kind, word in _KINDS:
        if about.startswith(word):
            return kind
    if "goes on typing into a field" in about:
        return "fields"
    return "lock" if "locks the screen" in about else "quit" if "force quits" in about else ""


def plain(reason: str, lang: str = "en") -> str:
    """The same for people, or ""."""
    words = _PLAIN.get(kind_of(reason))
    return words[lang == "fr"] if words else ""


def only_a_choice(role: str) -> bool:
    return role.replace(" ", "").lower() in _CHOICES


def why(gate: object, step: object, name: str) -> str:
    """Why a step on a named control always asks, or "". `step` is that control as the safety check knows it."""
    look = getattr(gate, "always_ask", None)
    if look is not None and (found := look(step)):
        return f"always asks: {found}"
    return "always asks: payment: " + name if _ALSO_PAYS.match(name) else ""
