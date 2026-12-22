"""Which Fusion scripts may run. Used by SkyHover and, again, by the add-in inside Fusion.

Scripts are written by a model that has read whatever is on screen, so they may only use the
Fusion API and plain calculation: no files, programs, network or Python internals. This keeps
honest mistakes and simple tricks out; it is not a perfect sandbox.
"""

import ast

ALLOWED_MODULES = {"adsk", "math", "random", "itertools", "functools", "collections"}
FORBIDDEN_NAMES = {
    "open", "exec", "eval", "compile", "input", "globals", "locals", "vars", "getattr", "setattr", "delattr",
    "breakpoint", "help", "exit", "quit", "memoryview", "object", "type", "super", "classmethod", "staticmethod",
}  # fmt: skip
FORBIDDEN_ATTRIBUTES = {
    # ways from a harmless module to the rest of Python
    "os", "sys", "subprocess", "shutil", "builtins", "importlib", "ctypes", "socket", "modules", "io", "pathlib",
    # Fusion calls that run commands, wait for a click, or reach outside the design
    "executeTextCommand", "messageBox", "inputBox", "createFileDialog", "createFolderDialog", "createCloudFileDialog",
    "registerCustomEvent", "unregisterCustomEvent", "fireCustomEvent", "scripts", "createHttpRequest", "httpRequest",
    "launchBrowser", "openInBrowser", "createPalette", "palettes", "importManager",
}  # fmt: skip
# Allowed, but always confirmed by the user: they affect saved files.
RISKY_ATTRIBUTES = {
    "close", "save", "saveAs", "saveCopyAs", "execute", "uploadFile", "uploadFolder", "uploadAssembly", "deleteMe",
    "exportManager", "open",
}  # fmt: skip
CONFIRM_ALWAYS = RISKY_ATTRIBUTES - {"deleteMe"}  # removing parts of the open design can be undone
MAX_CHARS = 20000


def problem(code):
    """Why a script may not run, or "" if it may."""
    if not code.strip():
        return "the script is empty"
    if len(code) > MAX_CHARS:
        return "the script is too long, split it up"
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return "syntax error on line %s: %s" % (exc.lineno, exc.msg)
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for name in names:
                if name.split(".")[0] not in ALLOWED_MODULES or getattr(node, "level", 0):
                    return "line %s: importing %s is not allowed, only adsk and calculation modules" % (line, name)
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name.startswith("_") or alias.name in FORBIDDEN_ATTRIBUTES:
                        return "line %s: importing %s is not allowed" % (line, alias.name)
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES or node.id.startswith("__"):
                return "line %s: %s is not allowed" % (line, node.id)
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in FORBIDDEN_ATTRIBUTES:
                return "line %s: .%s is not allowed" % (line, node.attr)
        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.ClassDef)):
            return "line %s: classes and async code are not allowed" % line
    return ""


def risks(code):
    """Names of calls in a script that need the user's yes even when nothing else does."""
    names = [n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Attribute)]
    found = {n.attr for n in names} & CONFIRM_ALWAYS
    if any(n.attr == "designType" and isinstance(n.ctx, ast.Store) for n in names):
        found.add("designType")  # switching to direct modelling throws the timeline away
    return sorted(found)
