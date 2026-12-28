"""Talking to Autodesk Fusion: installing the add-in and running scripts through it."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .checker import problem, risks

FOLDER = Path.home() / ".skyhover" / "fusion"
HERE = Path(__file__).resolve().parent
NAME = "SkyHover"
TIMEOUT_S = 150.0

_MANIFEST = {
    "autodeskProduct": "Fusion",
    "type": "addin",
    "author": "SkyHover",
    "description": {"": "Lets the SkyHover app on this PC build in Fusion with checked scripts."},
    "version": "1",
    "runOnStartup": True,
    "supportedOS": "windows",
    "editEnabled": True,
}

NOT_CONNECTED = """[FUSION]
Scripts are not connected, so work with Fusion's own tools and typed dimensions. Never paste or type code into Fusion's text \
command window, and never turn off the design history. If the job needs exact or repeated parts that clicking cannot do well, \
stop and say that Fusion must first be connected in SkyHover's settings, under Models."""

INSTRUCTIONS = """[FUSION SCRIPTS]
Fusion is connected, so you can build with Python instead of clicking. Prefer a script for anything precise, repeated or \
assembled; click only for what the API cannot do. Write it exactly like this, with nothing after it:
script fusion
<python lines>
end script
You get back what it printed, any error, and the size of the design. Ready to use: adsk, app, ui, design, root (the root \
component), math, print, mm(v) and inch(v) to convert to the API's centimetres, point(x, y, z). Rules:
- The API's length unit is always centimetres and angles are radians. Always use mm() or inch().
- First look: print the components, bodies, bounding boxes and joints that matter before changing a design you did not make.
- Build in small steps, one script per plan step, and print counts and positions that prove the step worked.
- Work out positions with math. Name every component and body. Put moving parts in their own components \
(root.occurrences.addNewComponent) and join them with asBuiltJoints or joints. A Part Design document holds one \
component only: use separate named bodies there, or ask before opening an assembly.
- Solids are quick with adsk.fusion.TemporaryBRepManager.get() (createBox, createCylinderOrCone, createSphere, \
booleanOperation); in a parametric design add them inside a base feature: bf = comp.features.baseFeatures.add(); \
bf.startEdit(); comp.bRepBodies.add(body, bf); bf.finishEdit().
- For hundreds of parts, make one and copy it (occurrences.addExistingComponent with a Matrix3D).
- Allowed imports: adsk, math, random, itertools, functools, collections. No files, no dialogs, no classes.
- Keep the design history: never change designType unless the user asks for it.
- Do not plan everything at once. Send the first small script quickly, then go on from its result.
- If a script fails, some of it may have run already: check before running it again."""


@dataclass
class Result:
    ok: bool
    output: str = ""
    error: str = ""
    summary: str = ""
    seconds: float = 0.0

    def for_model(self) -> str:
        rows = [f"[SCRIPT RESULT] {'It ran.' if self.ok else 'It failed: ' + self.error}"]
        if self.output:
            rows.append(f"Printed:\n{self.output}")
        if self.summary:
            rows.append(self.summary)
        return "\n".join(rows)


def _addins() -> Path | None:
    """Fusion's folder for the user's add-ins, if Fusion has ever been started here."""
    roaming = os.environ.get("APPDATA")
    api = Path(roaming) / "Autodesk" / "Autodesk Fusion 360" / "API" if roaming else None
    return api / "AddIns" if api is not None and api.is_dir() else None


def available() -> bool:
    return _addins() is not None


def _source_files() -> dict[str, str]:
    # Fusion loads an add-in as a single file next to its manifest, so the checker comes along.
    main = (HERE / "addin.py").read_text(encoding="utf-8")
    return {
        f"{NAME}.py": main,
        "checker.py": (HERE / "checker.py").read_text(encoding="utf-8"),
        f"{NAME}.manifest": json.dumps(_MANIFEST, indent=2),
    }


def installed() -> bool:
    folder = _addins()
    return folder is not None and (folder / NAME / f"{NAME}.manifest").is_file()


def install() -> None:
    folder = _addins()
    if folder is None:
        raise FileNotFoundError("Fusion isn't installed, or hasn't been opened yet.")
    target = folder / NAME
    target.mkdir(parents=True, exist_ok=True)
    for name, text in _source_files().items():
        (target / name).write_text(text, encoding="utf-8")


def update() -> None:
    """Bring an installed add-in up to date. It takes effect when Fusion next starts."""
    folder = _addins()
    if folder is None or not installed():
        return
    for name, text in _source_files().items():
        path = folder / NAME / name
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")


def uninstall() -> None:
    """Remove only the files SkyHover put there."""
    folder = _addins()
    if folder is None:
        return
    target = folder / NAME
    for name in _source_files():
        (target / name).unlink(missing_ok=True)
    cache = target / "__pycache__"
    if cache.is_dir():
        for file in cache.glob("*.pyc"):
            file.unlink(missing_ok=True)
        cache.rmdir()
    if target.is_dir() and not any(target.iterdir()):
        target.rmdir()


def connected() -> bool:
    """Whether the add-in is running inside an open Fusion."""
    try:
        return time.time() - (FOLDER / "alive.json").stat().st_mtime < 8
    except OSError:
        return False


def mentioned(text: str) -> bool:
    return bool(re.search(r"\bfusion\b", text, re.I))


async def run(code: str, timeout: float = TIMEOUT_S) -> Result:
    if refused := problem(code):
        return Result(False, error=refused)
    if not connected():
        return Result(False, error="Fusion is not connected")
    name = uuid.uuid4().hex
    request, answer = FOLDER / "in" / f"{name}.json", FOLDER / "out" / f"{name}.json"
    tmp = request.with_suffix(".tmp")
    tmp.write_text(json.dumps({"id": name, "at": time.time(), "code": code}), encoding="utf-8")
    tmp.replace(request)
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if answer.is_file():
                raw = json.loads(answer.read_text(encoding="utf-8"))
                answer.unlink(missing_ok=True)
                known = {k: raw[k] for k in ("ok", "output", "error", "summary", "seconds") if k in raw}
                return Result(**known)
            await asyncio.sleep(0.05)
        return Result(False, error="Fusion did not answer in time. It may still be working on it; check before running it again")
    finally:
        request.unlink(missing_ok=True)  # not picked up yet: a stopped task must not run later


__all__ = ["INSTRUCTIONS", "Result", "available", "connected", "install", "installed", "mentioned", "problem", "risks", "run"]
