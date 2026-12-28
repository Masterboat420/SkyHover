"""Steps that switch Windows off, restart it or sign out: they always need a yes.

Whatever the settings say, because unsaved work is lost and, away from home, so is the PC. Typed
commands such as `shutdown` are refused altogether by the safety check.
"""

from __future__ import annotations

import re

# Windows' own menus and dialogs, where these words can only mean the PC
_WINDOWS = frozenset(
    "startmenuexperiencehost shellexperiencehost explorer systemsettings logonui shellhost searchhost lockapp winlogon "
    "musnotification musnotificationux musnotifyicon".split()
)
_NOW = r"(?:\s+(?:now|anyway|(?:the |your |this |my )?(?:pc|computer|device|system|windows)|maintenant|quand même|(?:le |l'|ton |votre )?(?:pc|ordinateur)|jetzt|trotzdem|ahora))*"
# Plain anywhere. A program can mean only itself, but nobody can tell from outside
_ANYWHERE = {
    "restart": r"(?:update and |install and )?(?:restart|reboot)|(?:mettre à jour et )?red[ée]marrer|(?:aktualisieren und )?neu starten|reiniciar|riavvia",
    "off": r"(?:update and |install and )?(?:shut ?down|power off)|(?:aktualisieren und )?herunterfahren|"
    r"(?:turn|switch) off (?:the |your |this |my )?(?:pc|computer)|(?:éteindre|arrêter) (?:le |l'|ton |votre )?(?:pc|ordinateur)",
}
# These have other meanings elsewhere: signing out of a website, stopping a video
_IN_WINDOWS = {
    "off": r"turn off|(?:mettre à jour et )?arrêter|éteindre|apagar|arresta|desligar",
    "out": r"(?:sign|log) ?(?:out|off)|(?:se )?d[ée]connecter|déconnexion|abmelden|cerrar sesión|disconnetti|sair",
    "sleep": r"sleep|hibernate|(?:mettre en )?veille(?: prolongée)?|energie sparen|ruhezustand|suspender|hibernar|sospendi",
}
_DIALOG = re.compile(r"^(?:shut down windows|arrêt de windows|arrêter windows|windows herunterfahren|cerrar windows|apagar windows|chiudi sessione|desligar o windows)$", re.I)
_BACKS_OUT = re.compile(r"^(?:cancel|close|help|annuler|fermer|aide|abbrechen|cancelar|annulla)$", re.I)


def _is(pattern: str, name: str) -> bool:
    return bool(re.match(rf"^(?:{pattern}){_NOW}\W*$", name, re.I))


def switches_off(name: str, app: str = "", title: str = "") -> str:
    """What pressing the control `name` does to the PC: "restart", "off", "out" or "sleep". "" if nothing."""
    name = " ".join(name.split())
    if not name:
        return ""
    if _DIALOG.match(title.strip()):  # its OK button does what the list above it says
        return "" if _BACKS_OUT.match(name) else "off"
    own = re.sub(r"\.exe$", "", app.strip().lower()) in _WINDOWS
    for kinds in (_ANYWHERE, *((_IN_WINDOWS,) if own else ())):
        for kind, pattern in kinds.items():
            if _is(pattern, name):
                return kind
    return ""


def is_the_dialog(title: str) -> bool:
    return bool(_DIALOG.match(title.strip()))


_COMMAND = re.compile(r"(?:^|[\n&|;]|\bcmd\S*\s+/[ck]\s+|\bstart\s+)\s*\"?(?:[a-z]:\\\S*\\)?(?P<what>shutdown|logoff)(?:\.exe)?\"?(?P<how>[^\n&|;]*)", re.I)


def command_off(text: str) -> str:
    """The same for a command that is opened or typed: `logoff`, `shutdown /r`."""
    m = _COMMAND.search(text)
    if m is None:
        return ""
    if m["what"].lower() == "logoff":
        return "" if re.search(r"\w{3,}", m["how"]) else "out"  # not a sentence that starts with the word
    how = m["how"].lower()
    if re.search(r"[/-](?:a|\?)\b", how):
        return ""  # calls a shutdown off, or shows help
    return "restart" if re.search(r"[/-][rg]\b", how) else "out" if re.search(r"[/-]l\b", how) else "sleep" if re.search(r"[/-]h\b", how) else "off"


class Menu:
    """Follows the keys of the menu behind Win + X, where a letter restarts the PC: Win+X, U, R."""

    def __init__(self) -> None:
        self._depth = 0

    def risky(self, key: str) -> bool:
        """To be told every key that is about to be pressed."""
        key = key.strip().lower()
        if re.fullmatch(r"(?:win|cmd|super|meta|windows)\+x", key):
            self._depth = 1
            return False
        if self._depth and re.fullmatch(r"[a-z]", key):
            self._depth += 1
            return self._depth > 2  # the first letter only opens the part with these choices
        if not re.fullmatch(r"up|down|left|right|arrow\w+", key):
            self._depth = 0
        return False


_ASK = {
    "restart": ("restart the PC", "redémarrer le PC"),
    "off": ("shut down the PC", "éteindre le PC"),
    "out": ("sign out of Windows", "fermer la session Windows"),
    "sleep": ("put the PC to sleep", "mettre le PC en veille"),
}


def question(kind: str, lang: str = "en", *, remote: bool = False) -> tuple[str, str, str]:
    """(what it does, why it is asked, the whole question out loud)"""
    en, fr = _ASK[kind]
    if lang == "fr":
        why = "Un PC en veille ne répond plus au téléphone." if kind == "sleep" else "Ce qui n'est pas enregistré sera perdu." + (" Le téléphone perd la connexion." if remote else "")
        return fr[:1].upper() + fr[1:], why, f"Es-tu sûr de vouloir {fr} ? {why}"
    why = "Your phone can't reach a PC that is asleep." if kind == "sleep" else "Anything you haven't saved is lost." + (" Your phone loses the connection." if remote else "")
    return en[:1].upper() + en[1:], why, f"Are you sure you want to {en}? {why}"
