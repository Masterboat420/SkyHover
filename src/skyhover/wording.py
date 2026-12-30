"""What SkyHover says out loud in its own words, and what it understands as an answer."""

from __future__ import annotations

import re

from freefall.commands import Command

from . import serious

_EN_FR: dict[str, tuple[str, str]] = {
    "done": ("Done.", "C'est fait."),
    "done_checked": ("Done, and I checked it.", "C'est fait, et j'ai vérifié."),
    "unchecked": ("I did the steps, but I can't tell from here whether it worked.", "J'ai fait les étapes, mais je ne peux pas voir d'ici si ça a marché."),
    "stopped": ("Stopped.", "Arrêté."),
    "yes_no": ("Say yes or no.", "Dis oui ou non."),
    "unclear": ("Sorry, was that a yes or a no?", "Pardon, c'est oui ou non ?"),
    "allowed": ("OK.", "D'accord."),
    "refused": ("OK, I won't.", "D'accord, je ne le fais pas."),
    "no_answer": ("I didn't hear an answer, so I stopped.", "Je n'ai pas entendu de réponse, alors j'ai arrêté."),
    "nothing_said": ("I haven't said anything yet.", "Je n'ai encore rien dit."),
    "step": ("Step {n} of {total}: {what}.", "Étape {n} sur {total} : {what}."),
    "still": ("Still working. {time}.", "Je travaille encore. {time}."),
    "quiet": ("I'm not getting a reply from {who} right now. You can wait, or press Escape twice to stop.",
              "Je n'ai pas de réponse de {who} en ce moment. Tu peux attendre, ou appuyer deux fois sur Échap pour arrêter."),
    "guide_on": ("Voice guidance is on. I'll read everything aloud and ask before risky steps. Press Control, Shift and Space to "
                 "talk to me, and Escape twice to stop. Say repeat to hear something again.",
                 "Le guidage vocal est activé. Je lis tout à voix haute et je demande avant les étapes risquées. Appuie sur "
                 "Contrôle, Majuscule et Espace pour me parler, et deux fois sur Échap pour arrêter. Dis répète pour réentendre."),
    "guide_off": ("Voice guidance is off.", "Le guidage vocal est désactivé."),
    "welcome": ("Welcome to SkyHover. To use it by voice, without seeing the screen, press F2.",
                "Bienvenue dans SkyHover. Pour l'utiliser par la voix, sans voir l'écran, appuie sur F2."),
    "watching": ("I'm watching. Do it the way you always do, and say done at the end.", "Je regarde. Fais-le comme d'habitude, et dis fini à la fin."),
    "which_one": ("Which one do you mean?", "Lequel veux-tu dire ?"),
    "say_number": ("Say a number, or none of these.", "Dis un numéro, ou aucun."),
    "own_words": ("Say one of them, or tell me what you meant.", "Dis lequel, ou dis-moi ce que tu voulais."),
    "say_it": ("Tell me what you meant.", "Dis-moi ce que tu voulais."),
    "need_mouse": ("The rest of this needs the mouse and keyboard. Is now a good time?", "Pour la suite, il me faut la souris et le clavier. C'est un bon moment ?"),
    "bring_over": ("{app} is on another monitor. Move it to mine?", "{app} est sur un autre écran. Je le déplace sur le mien ?"),
    "no_monitor": ("The monitor I may use is switched off or not connected. You can change it in Settings, Behaviour.",
                   "L'écran que je peux utiliser est éteint ou débranché. Tu peux le changer dans les réglages, Behaviour."),
    "use_tool": ("May I use {what}?", "Est-ce que je peux utiliser {what} ?"),
    "use_app": ("May I use {app} for this job?", "Est-ce que je peux utiliser {app} pour ça ?"),
    "you_have_it": ("You have control. Tell me to carry on when you're done.", "Tu as la main. Dis-moi de continuer quand tu as fini."),
    "carrying_on": ("Carrying on.", "Je continue."),
    "sample": ("Hello, I'm the voice of SkyHover. Which file should I open?", "Bonjour, je suis la voix de SkyHover. Quel fichier dois-je ouvrir ?"),
}  # fmt: skip


def say(key: str, lang: str, **values: object) -> str:
    return _EN_FR[key][lang == "fr"].format(**values)


def end_message(text: str) -> str:
    """The engine's stop reasons in everyday words; anything else unchanged."""
    if text.startswith("User took over input"):
        return "I stopped because you used the mouse or keyboard."
    if re.search(r"failed to authenticate|not (?:signed|logged) in|login (?:has )?expired|please (?:run )?/?login|unauthenticated", text, re.I):
        who = "Claude Code" if "claude" in text.lower() else "Google" if "antigravity" in text.lower() else "your model"
        return f"The sign-in for {who} has run out. Sign in again: Settings > Models > Accounts."
    if "CLI" in text and "not found" in text:
        return "The app for this model isn't on this PC. Choose an account in Settings > Models > Accounts."
    return {"Esc pressed twice": "Stopped.", "Stopped": "Stopped."}.get(text, text)


def shorten(text: str, limit: int = 1500) -> str:
    """Cut at the end of a sentence, never in the middle of one if it can be helped."""
    if len(text) <= limit:
        return text
    cut = max(text.rfind(mark, limit // 2, limit) for mark in (". ", "! ", "? ", "\n"))
    return text[: cut + 1].strip() if cut > 0 else text[:limit].rsplit(" ", 1)[0] + "…"


def spoken_time(seconds: float) -> str:
    whole = int(seconds)
    if whole < 60:
        return f"{whole} seconds"
    minutes = whole // 60
    return "1 minute" if minutes == 1 else f"{minutes} minutes"


# Answers ------------------------------------------------------------------------------------

_YES = frozenset("yes yep yeah yup sure ok okay allow absolutely oui ouais ouaip autorise accord correct".split())
_NO = frozenset("no nope don't dont not never stop cancel deny refuse wait non pas arrête arrete annule attends jamais".split())
_FILLER = frozenset(
    "please thanks thank you go ahead do it that this once now um uh well the i merci s'il te plaît plait vas-y vas y d'accord d "
    "fais-le fais le ça ca c'est cest bon bien sûr sur alors euh la le moi for me yes, just allow".split()
)
_YES_PHRASES = re.compile(r"^(?:go ahead|do it|go for it|please do|vas[- ]y|fais[- ]le|c'est bon|bien s[uû]r|d'accord)$")


# A single short word is sometimes transcribed in the wrong language
_MISHEARD_OUI = frozenset("oi ui we wee oy uï".split())
_MISHEARD_NON = frozenset("não nao nom nein".split())


def yes_or_no(text: str, lang: str = "en") -> bool | None:
    """True or False only for a plain answer. Anything more than that is not one."""
    clean = re.sub(r"[.,!?;:…]+", " ", text.lower().replace("’", "'")).strip()
    words = clean.split()
    if len(words) == 1:
        if words[0] in _MISHEARD_NON:
            return False
        if lang == "fr" and words[0] in _MISHEARD_OUI:
            return True
    if not words or len(words) > 7:
        return None
    if any(w in _NO for w in words):
        return False if all(w in _NO or w in _YES or w in _FILLER for w in words) else None
    if _YES_PHRASES.match(" ".join(words)):
        return True
    return True if any(w in _YES for w in words) and all(w in _YES or w in _FILLER for w in words) else None


_REPEAT = re.compile(
    r"^\W*(?:sorry|pardon|excuse me)?\W*(?:repeat(?: (?:that|it))?(?: please)?|say (?:that|it) again(?: please)?|what did you say|"
    r"(?:can|could) you (?:repeat|say) (?:that|it)(?: again)?|r[ée]p[èe]te(?: (?:ça|ca|s'il te pla[iî]t))?|(?:peux-tu|tu peux) r[ée]p[ée]ter|"
    r"redis(?:-le| ça)?|qu'est-ce que tu as dit|pardon|sorry)\W*$",
    re.I,
)
_GUIDE = re.compile(
    r"^\W*(?:please |can you )?(?:(?P<on>(?:turn|switch) on|start|enable|active|allume|mets)|(?P<off>(?:turn|switch) off|stop|disable|désactive|arrête|éteins))"
    r"\s+(?:the |le |la )?(?:voice guidance|voice mode|guidage vocal|mode vocal)\W*$",
    re.I,
)


_MIC_OFF = re.compile(
    r"^\W*(?:ok |okay |thanks |thank you |merci )*\W*(?:(?:you can |please )?stop listening|that(?:'s| is|s) all(?: for now| thanks| thank you)?|"
    r"(?:turn |switch )?(?:the )?mic(?:rophone)? off|(?:turn|switch) off (?:the |your )?mic(?:rophone)?|goodbye|"
    r"(?:arr[êe]te|tu peux arr[êe]ter) d'[ée]couter|c'est tout(?: pour (?:l'instant|le moment))?|(?:ferme|coupe|[ée]teins) (?:le |ton )?micro|au revoir)"
    r"(?: please| thanks| thank you| merci)?\W*$",
    re.I,
)


def closes_mic(text: str) -> bool:
    """Whether these words only mean: stop listening to me."""
    return bool(_MIC_OFF.match(" ".join(re.sub(r"[.,!?;:…]+", " ", text.replace("’", "'")).split())))


def wants_repeat(text: str) -> bool:
    return bool(_REPEAT.match(text))


def guidance_switch(text: str) -> bool | None:
    """Whether a request turns voice guidance on or off, or None for anything else."""
    m = _GUIDE.match(text)
    return None if m is None else m["on"] is not None


# Permission ---------------------------------------------------------------------------------


def plain_reason(reason: str, lang: str = "en") -> str:
    """The safety check's reason for people."""
    if words := serious.plain(reason, lang):
        return words
    low = reason.lower()
    if "quit" in low or "close" in low:
        return "This closes something."
    if low.startswith("risk") or "sensitive" in low:
        return "This may delete, send or change something."
    return reason


def permission(cmd: Command, reason: str, lang: str) -> str:
    """The question to ask out loud before a risky step."""
    a = cmd.args
    name = str((a.get("element") or {}).get("title") or a.get("shown") or a.get("name") or "").strip()
    fr = lang == "fr"
    key = cmd.raw.split(None, 1)[-1].lower().replace("ctrl", "Ctrl").replace("+", " ")
    key = re.sub(r"\b[a-z]$", lambda m: "double vé" if fr and m[0] == "w" else m[0].upper(), key)
    key = key.replace("Ctrl", "Contrôle" if fr else "Control").replace("return", "Entrée" if fr else "Enter")
    if cmd.verb in ("el_press", "click", "double", "control") and "text" not in a:
        what = (f"cliquer sur « {name} »" if fr else f'click "{name}"') if name else ("cliquer à cet endroit" if fr else "click here")
    elif cmd.verb == "press":
        what = f"appuyer sur {key}" if fr else f"press {key}"
    elif cmd.verb in ("el_type", "type", "control"):
        what = (f"remplir « {name} »" if fr else f'fill in "{name}"') if name else ("écrire ce texte" if fr else "type this text")
    elif cmd.verb == "open":
        what = f"ouvrir {a.get('text', '')}" if fr else f"open {a.get('text', '')}"
    else:
        what = f"faire ceci : {cmd.raw}" if fr else f"do this: {cmd.raw}"
    why = plain_reason(reason)
    if fr:
        why = {"This closes something.": "Ça ferme quelque chose.",
               "This may delete, send or change something.": "Ça peut supprimer, envoyer ou changer quelque chose."}.get(why, serious.plain(reason, lang))  # fmt: skip
    return " ".join(filter(None, (f"Est-ce que je peux {what} ?" if fr else f"May I {what}?", why, say("yes_no", lang))))
