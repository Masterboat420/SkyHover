"""SkyHover's add-in for Autodesk Fusion: runs checked scripts for the SkyHover app on this PC.

Requests and answers are files in the user's own .skyhover/fusion folder. Nothing listens on
the network. Remove it with "Disconnect" in SkyHover's settings.
"""

import builtins
import collections
import functools
import itertools
import json
import math
import os
import random
import threading
import time
import traceback
from pathlib import Path

import adsk.core
import adsk.fusion

from . import checker

VERSION = "1"
EVENT = "SkyHoverRunScript"
FOLDER = Path.home() / ".skyhover" / "fusion"
MAX_AGE_S = 180
MAX_OUTPUT = 6000

_SAFE_BUILTINS = (
    "abs all any bool dict divmod enumerate filter float frozenset hasattr int isinstance iter len list map max min "
    "next pow range repr reversed round set slice sorted str sum tuple zip Exception ValueError TypeError KeyError "
    "IndexError RuntimeError ZeroDivisionError StopIteration AttributeError ArithmeticError"
).split()

_app = None
_event = None
_handlers = []
_stop = threading.Event()


def _import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in checker.ALLOWED_MODULES:
        raise ImportError("importing %s is not allowed" % name)
    return builtins.__import__(name, globals, locals, fromlist, level)


def _write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(str(tmp), str(path))


def _describe(design):
    """What the design holds now, so the model can check its work without looking."""
    root = design.rootComponent
    text = "Design: %d components, %d bodies in the root" % (design.allComponents.count, root.bRepBodies.count)
    box = root.boundingBox
    if box and box.minPoint.x <= box.maxPoint.x:
        lo, hi = box.minPoint, box.maxPoint
        text += ", overall %.2f x %.2f x %.2f mm, centre (%.2f, %.2f, %.2f) mm" % (
            10 * (hi.x - lo.x), 10 * (hi.y - lo.y), 10 * (hi.z - lo.z),
            5 * (hi.x + lo.x), 5 * (hi.y + lo.y), 5 * (hi.z + lo.z),
        )  # fmt: skip
    return text


def run_script(code):
    """Run one script on Fusion's main thread and report how it went."""
    refused = checker.problem(code)
    if refused:
        return {"ok": False, "output": "", "error": refused}
    design = adsk.fusion.Design.cast(_app.activeProduct)
    if design is None:
        return {"ok": False, "output": "", "error": "no design is open, or Fusion is not in the Design workspace"}
    lines = []
    space = {
        "__builtins__": dict({n: getattr(builtins, n) for n in _SAFE_BUILTINS}, __import__=_import),
        "__name__": "skyhover_script",
        "print": lambda *a, **k: lines.append(" ".join(str(x) for x in a)),
        "adsk": adsk,
        "math": math,
        # not promised, but models use them without the import, and a failed script costs the user time
        "random": random,
        "itertools": itertools,
        "functools": functools,
        "collections": collections,
        "app": _app,
        "ui": _app.userInterface,
        "design": design,
        "root": design.rootComponent,
        "mm": lambda v: v / 10.0,
        "inch": lambda v: v * 2.54,
        "point": adsk.core.Point3D.create,
    }
    started, error = time.time(), ""
    try:
        exec(compile(code, "script", "exec"), space)
    except BaseException as exc:  # a script must never take the add-in down
        where = [f for f in traceback.extract_tb(exc.__traceback__) if f.filename == "script"]
        error = "%s: %s" % (type(exc).__name__, exc)
        if where:
            source = code.splitlines()[where[-1].lineno - 1].strip()
            error += " (line %d: %s)" % (where[-1].lineno, source[:120])
    try:
        summary = _describe(design)
        _app.activeViewport.refresh()
    except Exception:
        summary = ""
    output = "\n".join(lines)
    if len(output) > MAX_OUTPUT:
        output = output[:MAX_OUTPUT] + "\n(cut off)"
    return {"ok": not error, "output": output, "error": error, "summary": summary, "seconds": round(time.time() - started, 2)}


class _OnRequest(adsk.core.CustomEventHandler):
    def notify(self, args):
        try:
            request = json.loads(args.additionalInfo)
            answer = run_script(str(request["code"]))
            _write(FOLDER / "out" / (request["id"] + ".json"), answer)
        except Exception:
            _app.log("SkyHover: " + traceback.format_exc())


def _watch():
    inbox, beat = FOLDER / "in", 0.0
    while not _stop.wait(0.08):
        try:
            if time.time() - beat > 1:
                beat = time.time()
                _write(FOLDER / "alive.json", {"version": VERSION, "at": beat})
            for path in sorted(inbox.glob("*.json")):
                request = json.loads(path.read_text(encoding="utf-8"))
                path.unlink()
                if time.time() - float(request["at"]) < MAX_AGE_S and str(request["id"]).isalnum():
                    _app.fireCustomEvent(EVENT, json.dumps(request))
        except Exception:
            time.sleep(0.5)


def run(context):
    global _app, _event
    _app = adsk.core.Application.get()
    for name in ("in", "out"):
        (FOLDER / name).mkdir(parents=True, exist_ok=True)
        for old in (FOLDER / name).glob("*"):
            old.unlink()
    _app.unregisterCustomEvent(EVENT)
    _event = _app.registerCustomEvent(EVENT)
    handler = _OnRequest()
    _event.add(handler)
    _handlers.append(handler)
    _stop.clear()
    threading.Thread(target=_watch, name="SkyHover", daemon=True).start()


def stop(context):
    _stop.set()
    try:
        _app.unregisterCustomEvent(EVENT)
        (FOLDER / "alive.json").unlink()
    except Exception:
        pass
    _handlers.clear()
