"""A natural voice that runs on this PC, in English and French.

Runs Supertone's Supertonic 3 model with the ONNX runtime that speech recognition already
uses. Model: BigScience Open RAIL-M licence, kept next to the files. The text preparation
follows Supertone's MIT-licensed Python package (Copyright (c) 2025 Supertone Inc.).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import unicodedata
import urllib.request
from pathlib import Path
from typing import Callable

import numpy as np

FOLDER = Path.home() / ".skyhover" / "voices" / "supertonic-3"
SOURCE = "https://huggingface.co/Supertone/supertonic-3/resolve/3cadd1ee6394adea1bd021217a0e650ede09a323/"
SIZE_MB = 402
# name: (bytes, SHA-256)
FILES: dict[str, tuple[int, str]] = {
    "LICENSE": (15007, "0d944a9110fed9a9602d60e0423a272903e7bd21ab060490774efc77c2275e9f"),
    "onnx/duration_predictor.onnx": (3700147, "c3eb91414d5ff8a7a239b7fe9e34e7e2bf8a8140d8375ffb14718b1c639325db"),
    "onnx/text_encoder.onnx": (36416150, "c7befd5ea8c3119769e8a6c1486c4edc6a3bc8365c67621c881bbb774b9902ff"),
    "onnx/tts.json": (8253, "42078d3aef1cd43ab43021f3c54f47d2d75ceb4e75f627f118890128b06a0d09"),
    "onnx/unicode_indexer.json": (277676, "9bf7346e43883a81f8645c81224f786d43c5b57f3641f6e7671a7d6c493cb24f"),
    "onnx/vector_estimator.onnx": (256534781, "883ac868ea0275ef0e991524dc64f16b3c0376efd7c320af6b53f5b780d7c61c"),
    "onnx/vocoder.onnx": (101424195, "085de76dd8e8d5836d6ca66826601f615939218f90e519f70ee8a36ed2a4c4ba"),
    "voice_styles/F1.json": (292046, "bbdec6ee00231c2c742ad05483df5334cab3b52fda3ba38e6a07059c4563dbc2"),
    "voice_styles/F2.json": (292423, "7c722c6a72707b1a77f035d67f0d1351ba187738e06f7683e8c72b1df3477fc6"),
    "voice_styles/F3.json": (290794, "12f6ef2573baa2defa1128069cb59f203e3ab67c92af77b42df8a0e3a2f7c6ab"),
    "voice_styles/F4.json": (291808, "c2fa764c1225a76dfc3e2c73e8aa4f70d9ee48793860eb34c295fff01c2e032b"),
    "voice_styles/F5.json": (291479, "45966e73316415626cf41a7d1c6f3b4c70dbc1ba2bee5c1978ef0ce33244fc8d"),
    "voice_styles/M1.json": (291748, "e35604687f5d23694b8e91593a93eec0e4eca6c0b02bb8ed69139ab2ea6b0a5b"),
    "voice_styles/M2.json": (292055, "b76cbf62bac707c710cf0ae5aba5e31eea1a6339a9734bfae33ab98499534a50"),
    "voice_styles/M3.json": (290198, "ea1ac35ccb91b0d7ecad533a2fbd0eec10c91513d8951e3b25fbba99954e159b"),
    "voice_styles/M4.json": (291522, "ca8eefad4fcd989c9379032ff3e50738adc547eeb5e221b82593a6d7b3bac303"),
    "voice_styles/M5.json": (291469, "dd22b92740314321f8ae11c5e87f8dd60d060f15dd3a632b5adf77f471f77af2"),
}
VOICES = ("F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5")
STEPS = 6

_FRENCH = frozenset(
    "le la les un une des du de et est sont pas je tu il elle nous vous ils que qui quoi dans sur avec pour mais ou où ce "
    "cette ces mon ma mes ton ta tes votre vos veux voulez peux oui non fait c'est j'ai n'est d'un qu'il quel quelle ouvre "
    "ferme fenêtre fichier écran voici aucun aucune déjà terminé".split()
)
_ENGLISH = frozenset(
    "the a an and is are not i you he she we they that who what in on with for but or this these my your do does did can "
    "could want yes no it's i'm don't which open close window file screen here done have has was were to of".split()
)


def language(text: str, default: str = "en") -> str:
    """French or English, from everyday words."""
    words = re.findall(r"[a-zà-ÿ]+(?:['’][a-zà-ÿ]+)?", text.lower().replace("’", "'"))
    french = sum(w in _FRENCH for w in words) + 0.5 * len(re.findall(r"[àâçéèêëîïôùûœ]", text.lower()))
    english = sum(w in _ENGLISH for w in words)
    return default if french == english else "fr" if french > english else "en"


def sentences(text: str, longest: int = 220) -> list[str]:
    """Pieces to speak one after the other, so that the first is heard soon."""
    out: list[str] = []
    for part in re.split(r"(?<=[.!?…])\s+(?=\S)|\n+", text.strip()):
        part = part.strip()
        while len(part) > longest:
            cut = max(part.rfind(", ", 40, longest), part.rfind("; ", 40, longest), part.rfind(": ", 40, longest))
            cut = cut + 1 if cut > 0 else part.rfind(" ", 40, longest)
            if cut <= 0:
                cut = longest
            out.append(part[:cut].strip())
            part = part[cut:].strip()
        if part:
            if out and len(out[-1]) < 12 and len(out) > 1:
                out[-1] += " " + part
            else:
                out.append(part)
    return out


def installed(folder: Path = FOLDER) -> bool:
    """Sizes only: the contents were checked when they were written."""
    try:
        return all((folder / name).stat().st_size == size for name, (size, _sha) in FILES.items())
    except OSError:
        return False


def install(progress: Callable[[float], None] = lambda share: None, folder: Path = FOLDER) -> None:
    """Download what is missing from Supertone's page and check every file."""
    total = sum(size for size, _sha in FILES.values())
    done = 0
    for name, (size, sha) in FILES.items():
        path = folder / name
        if path.is_file() and path.stat().st_size == size:
            done += size
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        digest = hashlib.sha256()
        try:
            with urllib.request.urlopen(SOURCE + name, timeout=60) as reply, part.open("wb") as out:
                while block := reply.read(1 << 20):
                    out.write(block)
                    digest.update(block)
                    done += len(block)
                    progress(min(1.0, done / total))
            if digest.hexdigest() != sha:
                raise OSError(f"{name} arrived damaged, try again")
            part.replace(path)
        finally:
            part.unlink(missing_ok=True)
    progress(1.0)


_SYMBOLS = str.maketrans(
    {"–": "-", "‑": "-", "—": "-", "“": '"', "”": '"', "‘": "'", "’": "'", "`": "'", "_": " ", "[": " ", "]": " ", "|": " ",
     "/": " ", "\\": " ", "#": " ", "→": " ", "←": " ", "·": ",", "×": " x ", "•": " ", "*": " ", "«": '"', "»": '"'}
)  # fmt: skip


class NaturalVoice:
    """The loaded model. `speak` returns samples; playing them is up to the caller."""

    def __init__(self, folder: Path = FOLDER, threads: int = 4) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1

        def _load(name: str):
            return ort.InferenceSession(str(folder / "onnx" / f"{name}.onnx"), options, providers=["CPUExecutionProvider"])

        self._folder = folder
        self._duration, self._encoder = _load("duration_predictor"), _load("text_encoder")
        self._estimator, self._vocoder = _load("vector_estimator"), _load("vocoder")
        config = json.loads((folder / "onnx" / "tts.json").read_text(encoding="utf-8"))
        self.rate = int(config["ae"]["sample_rate"])
        self._chunk = int(config["ae"]["base_chunk_size"]) * int(config["ttl"]["chunk_compress_factor"])
        self._width = int(config["ttl"]["latent_dim"]) * int(config["ttl"]["chunk_compress_factor"])
        self._index = json.loads((folder / "onnx" / "unicode_indexer.json").read_text(encoding="utf-8"))
        self._styles: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self._lock = threading.Lock()

    def _style(self, voice: str) -> tuple[np.ndarray, np.ndarray]:
        if voice not in self._styles:
            raw = json.loads((self._folder / "voice_styles" / f"{voice}.json").read_text(encoding="utf-8"))
            self._styles[voice] = tuple(  # type: ignore[assignment]
                np.array(raw[key]["data"], dtype=np.float32).reshape(raw[key]["dims"]) for key in ("style_ttl", "style_dp")
            )
        return self._styles[voice]

    def _ids(self, text: str, lang: str) -> np.ndarray:
        text = unicodedata.normalize("NFKD", text.translate(_SYMBOLS))
        text = text.replace("@", " arobase " if lang == "fr" else " at ")
        text = "".join(c for c in text if ord(c) < len(self._index) and self._index[ord(c)] != -1)
        text = re.sub(r"\s+([,.!?;:'])", r"\1", re.sub(r"\s+", " ", text)).strip()
        if not re.search(r"[.!?;:,'\")]$", text):
            text += "."
        return np.array([[self._index[ord(c)] for c in f"<{lang}>{text}</{lang}>"]], dtype=np.int64)

    def speak(self, text: str, voice: str = "F1", *, speed: float = 1.05, lang: str = "") -> np.ndarray:
        """16-bit mono samples at `self.rate`."""
        if not re.search(r"\w", text):
            return np.zeros(0, dtype=np.int16)
        lang = lang or language(text)
        style, pace = self._style(voice)
        ids = self._ids(text, lang)
        mask = np.ones((1, 1, ids.shape[1]), dtype=np.float32)
        with self._lock:
            seconds = self._duration.run(None, {"text_ids": ids, "style_dp": pace, "text_mask": mask})[0] / speed
            encoded = self._encoder.run(None, {"text_ids": ids, "style_ttl": style, "text_mask": mask})[0]
            samples = int(float(seconds.reshape(-1)[0]) * self.rate)
            length = max(1, -(-samples // self._chunk))
            latent = np.random.default_rng().standard_normal((1, self._width, length)).astype(np.float32)
            latent_mask = np.ones((1, 1, length), dtype=np.float32)
            for step in range(STEPS):
                latent = self._estimator.run(
                    None,
                    {
                        "noisy_latent": latent, "text_emb": encoded, "style_ttl": style, "text_mask": mask,
                        "latent_mask": latent_mask, "current_step": np.array([step], np.float32), "total_step": np.array([STEPS], np.float32),
                    },
                )[0]  # fmt: skip
            wave = self._vocoder.run(None, {"latent": latent})[0].reshape(-1)[:samples]
        return (np.clip(wave, -1.0, 1.0) * 32767).astype(np.int16)
