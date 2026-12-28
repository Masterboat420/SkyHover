"""Using controls by number and name, zooming in, and workflows that survive a moved window."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time
import types

import pytest
from PIL import Image

import skyhover.engine as engine_mod
from freefall.act.mapping import Mapping
from skyhover import controls
from skyhover.controls import Control, Controls, match, position
from skyhover.engine import _crop, _parse_control, _zoom_area
from skyhover.privacy import redact_command, redact_message
from skyhover.uia import UIAElement, UIASnapshot
from test_job import _Model
from test_regressions import _Run
from test_skyhover import _make_frame


@pytest.mark.parametrize(
    "line, args",
    [
        ("click #12", {"op": "click", "id": 12}),
        ("click #12 right", {"op": "right", "id": 12}),
        ("double #3", {"op": "double", "id": 3}),
        ("press #4", {"op": "click", "id": 4}),
        ('set #3 "a \\"b\\" c"', {"op": "set", "id": 3, "text": 'a "b" c'}),
        ('set #3 ""', {"op": "set", "id": 3, "text": ""}),
        ('type #3 "x\\n"', {"op": "type", "id": 3, "text": "x\n"}),
        ('click "Save as" [Button] 2', {"op": "click", "name": "Save as", "role": "Button", "nth": 2}),
        ('set "Email" [Edit] "a@b.c"', {"op": "set", "name": "Email", "role": "Edit", "nth": 1, "text": "a@b.c"}),
    ],
)
def test_control_lines(line, args):
    assert _parse_control(line).args == args


@pytest.mark.parametrize("line", ['type "hello"', "click 10 20", "press ctrl+s", 'press "x"', "set #3", 'open "x"', "click #", "double 1 2"])
def test_other_lines_are_left_alone(line):
    assert _parse_control(line) is None


def test_matching_by_name():
    box = (0, 0, 10, 10)
    some = [Control("Button", "OK", box), Control("Edit", "ok", box), Control("Button", "OK", (20, 0, 30, 10)), Control("Button", "Save file", box)]
    assert match(some, "ok", "Edit") is some[1] and match(some, "OK", "Button", 2) is some[2]
    assert match(some, "OK", "Button", 9) is some[2] and match(some, "save", "Button") is some[3]
    assert match(some, "k", "Button") is None and match(some, "", "Button") is None and match(some, "Nope") is None
    layers = [Control("Button", f"Layer {n} (2 mm)", box) for n in (1, 10, 11)]
    assert match(layers, "Layer 1") is layers[0] and match(layers, "layer") is None and match(layers, "2 mm") is None
    assert position(some, some[2]) == 2 and position(some, some[0]) == 1


def test_filled_text_is_redacted():
    assert redact_command('set "Email" [Edit] "secret"') == 'set "Email" [Edit] [text hidden]'
    assert redact_command('set #4 "secret"') == "set #4 [text hidden]"
    assert "secret" not in redact_message('ran set "A" [Edit] 2 "secret" and type #1 "secret"')
    assert redact_command('click "Export" [Button]') == 'click "Export" [Button]'


class _Program:
    """A stand-in for a program's controls. Records what is used directly."""

    def __init__(self, monkeypatch, *items: Control):
        self.items, self.direct, self.filled, self.hidden, self.fillable = list(items), [], [], set(), True
        monkeypatch.setattr(engine_mod, "extract_foreground_uia", self.read)
        monkeypatch.setattr(controls, "shared", self)

    def read(self, *, mapping=None, **_kw):
        rows = []
        for c in self.items:
            spot = mapping.to_shot(*c.centre) if mapping else c.centre
            if spot:
                rows.append(UIAElement(c.role, "[PASSWORD FIELD]" if c.password else c.name, *spot, c.password, c))
        return UIASnapshot(hwnd=1, process_name="shop.exe", window_title="Shop", elements=rows)

    def where(self, c):
        return None if c.name in self.hidden else c.centre

    def at(self, x, y):
        return None

    def focused(self):
        return None

    def activate(self, c):
        self.direct.append(c.name)
        return True

    def fill(self, c, text):
        if self.fillable:
            self.filled.append((c.name, text))
        return self.fillable


@pytest.fixture
def shop(tmp_path, monkeypatch):
    def button(name, x, **kw):
        return Control(kw.pop("role", "Button"), name, (x, 40, x + 40, 60), **kw)

    program = _Program(
        monkeypatch, button("Export", 10), button("Delete", 60), button("Email", 110, role="Edit", value="old@x.y"),
        button("Card code", 160, role="Edit", password=True), button("Next", 210, enabled=False), button("Export", 260),
    )  # fmt: skip
    with _Run(tmp_path, safety_mode="yolo") as run:

        def _ask(task, *replies, **settings):
            for name, value in settings.items():
                setattr(run.engine.settings, name, value)
            run.finished.clear()
            run.posted.clear()
            model = _Model(*replies)
            monkeypatch.setattr(engine_mod, "resolve_provider", lambda *a: model)
            run.submit(task)
            ok, commands = run.wait(8)
            return types.SimpleNamespace(ok=ok, commands=commands, model=model)

        yield types.SimpleNamespace(program=program, run=run, ask=_ask)


def _clicked(run):
    moves = [e for e in run.posted if e.kind == "mouse_move"]
    return [(round(e.x), round(e.y)) for e in moves]


def test_a_numbered_control_is_clicked_and_saved_by_name(shop):
    r = shop.ask("please export it", "click #6\ndone\n")
    assert r.ok and _clicked(shop.run)[-1] == (280, 50)
    assert r.commands == ['click "Export" [Button] 2', "done"]
    listing = r.model.prompts[0]
    assert '#1 [Button] "Export"' in listing and '#3 [Edit] "Email" (130, 50) = "old@x.y"' in listing
    assert '#5 [Button] "Next" (230, 50) disabled' in listing and '#4 [Edit] "[PASSWORD FIELD]"' in listing


def test_a_pixel_click_on_a_named_control_is_saved_by_name_too(shop):
    assert shop.ask("please export it", "click 30 50\ndone\n").commands[0] == 'click "Export" [Button]'
    assert shop.ask("please use the corner", "click 390 190\ndone\n").commands[0] == "click 390 190"


def test_fields_are_filled_directly_or_by_typing(shop):
    r = shop.ask("please fill it in", 'set #3 "a@b.c"\ndone\n')
    assert shop.program.filled == [("Email", "a@b.c")] and shop.run.posted == []
    assert r.commands[0] == 'set "Email" [Edit] "a@b.c"'
    shop.program.fillable = False
    shop.ask("please fill it in", 'set #3 "xy"\ndone\n')
    kinds = [e.kind for e in shop.run.posted]
    assert "mouse_down" in kinds and "unicode" in kinds
    assert "a@b.c" not in shop.run.log_file.read_text(encoding="utf-8")


def test_a_password_is_never_saved(shop):
    async def _yes(what, why):
        return True

    shop.run.engine.cb.on_approval = _yes  # a password asks whatever the settings say
    r = shop.ask("please fill it in", 'set #4 "hunter2"\ndone\n')
    assert shop.program.filled == [("Card code", "hunter2")]
    assert r.commands[0] == 'set "Card code" [Edit] "{{password}}"'
    assert "hunter2" not in shop.run.log_file.read_text(encoding="utf-8")


def test_a_covered_control_is_pressed_without_the_mouse(shop):
    shop.program.hidden = {"Export"}
    assert shop.ask("please export it", "click #1\ndone\n").ok
    assert shop.program.direct == ["Export"] and shop.run.posted == []


def test_problems_go_back_to_the_model(shop):
    r = shop.ask("please go on", "click #5\n", "click #99\n", "done\n")
    assert r.ok and '"Next" is greyed out' in r.model.prompts[1] and "can't find control #99" in r.model.prompts[2]


@pytest.mark.parametrize("line", ["click #2", "click 80 50"])
@pytest.mark.parametrize("safety, pressed", [("safety", False), ("yolo", True)])
def test_risky_names_are_asked_about(shop, line, safety, pressed):
    asked = []

    async def _no(text, reason):
        asked.append(reason)
        return False

    shop.run.engine.cb.on_approval = _no
    r = shop.ask("please tidy up", f"{line}\ndone\n", safety_mode=safety)
    assert r.ok is pressed and bool(asked) is not pressed and bool(shop.run.posted) is pressed


def test_a_workflow_finds_a_button_that_moved_and_waits_for_one(shop, monkeypatch):
    shop.run.engine.workflows.save_workflow("send it", ['click "Export" [Button] 2', 'set "Email" [Edit] "{{to}}"'])
    for c in shop.program.items:
        c.rect = tuple(v + (60 if i % 2 else 0) for i, v in enumerate(c.rect))  # the window moved down
    late = shop.program.items.pop(2)
    real, reads = shop.program.read, []

    def _read(**kw):
        reads.append(1)
        if len(reads) == 4:
            shop.program.items.append(late)
        return real(**kw)

    monkeypatch.setattr(engine_mod, "extract_foreground_uia", _read)
    r = shop.ask("run workflow send it to=dana@x.y")
    assert r.ok and _clicked(shop.run)[-1] == (280, 110) and shop.program.filled == [("Email", "dana@x.y")]


def test_a_workflow_says_what_is_missing(shop, monkeypatch):
    monkeypatch.setattr(engine_mod, "CONTROL_WAIT_S", 0.3)
    shop.run.engine.workflows.save_workflow("x", ['click "Publish" [Button]'])
    ends = []
    shop.run.engine.cb.on_activity = lambda kind, data: ends.append(data["text"]) if kind == "end" else None
    assert not shop.ask("run workflow x").ok
    assert ends == ['I can\'t find "Publish" in this window.']


# Zoom


def test_zoom_shows_a_part_and_clicks_land_right(shop):
    r = shop.ask("please read the small print", "inspect 100 50 200 100\n", "click 300 150\ndone\n")
    assert r.ok and "[ZOOM]" in r.model.prompts[1] and "[ZOOM]" not in r.model.prompts[0]
    x, y = _clicked(shop.run)[-1]
    assert abs(x - 200) <= 2 and abs(y - 106) <= 8, "the middle of the picture is the middle of the part"


def test_zoom_area_and_crop():
    frame = _make_frame()  # 400x200
    mapping = Mapping.for_frame(frame)
    left, top, w, h = _zoom_area({"x": 390, "y": 190, "w": 5, "h": 5}, mapping, frame.display)
    assert (w, h) == (160, 90) and left + w == 400 and top + h == 200
    part = _crop(frame, (140, 75, 120, 50))
    assert part.width == 360 and part.height == 150 and part.display.x == 140
    colour = Image.open(io.BytesIO(part.jpeg)).getpixel((180, 75))
    assert abs(colour[0] - 60) < 12 and abs(colour[2] - 240) < 12


# A real window of another program

WINDOW = """
import sys
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import *
app = QApplication([])
w = QWidget(None, Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
w.setWindowTitle("SkyHover control test")
w.setWindowOpacity(0.02)
col = QVBoxLayout(w)
name, code = QLineEdit("before"), QLineEdit("hunter2")
name.setAccessibleName("Name"); code.setAccessibleName("Code"); code.setEchoMode(QLineEdit.EchoMode.Password)
save, off, tick = QPushButton("Save it"), QPushButton("Not now"), QCheckBox("Remember")
off.setEnabled(False)
for x in (name, code, save, off, tick): col.addWidget(x)
save.clicked.connect(lambda: print("saved", name.text(), code.text(), tick.isChecked(), flush=True))
w.setGeometry(4, 40, 220, 200); w.show()
print(int(w.winId()), flush=True)
QTimer.singleShot(20000, app.quit)
app.exec()
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows UI Automation")
def test_real_controls_are_read_filled_and_pressed():
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    process = subprocess.Popen([sys.executable, "-c", WINDOW], stdout=subprocess.PIPE, text=True, env=env)
    try:
        hwnd = int(process.stdout.readline())
        use = Controls()
        deadline = time.monotonic() + 8
        while len(found := {c.name: c for c in use.read([hwnd])}) < 5 and time.monotonic() < deadline:
            time.sleep(0.1)
        assert {"Name", "Code", "Save it", "Not now", "Remember"} <= set(found)
        assert found["Name"].value == "before" and found["Code"].password and found["Code"].value == ""
        assert not found["Not now"].enabled and found["Save it"].enabled and found["Remember"].state == "off"
        assert use.fill(found["Name"], "after") and use.fill(found["Code"], "new")
        assert use.activate(found["Remember"]) and use.activate(found["Save it"])
        assert process.stdout.readline().strip() == "saved after new True"
        assert {c.name: c.state for c in use.read([hwnd])}["Remember"] == "on"
        process.kill()
        process.wait(5)
        assert use.where(found["Save it"]) is None and use.fill(found["Name"], "x") is False
        assert use.activate(found["Save it"]) is False
    finally:
        process.kill()


def test_a_program_that_hangs_does_not_hang_skyhover():
    use = Controls()
    use._start = lambda: None
    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        use._run(time.sleep, 3, timeout=0.2)
    assert use._run(lambda: "next", timeout=1) == "next" and time.monotonic() - t0 < 1.5


def test_skyhover_is_blanked_out_of_the_models_picture(tmp_path, monkeypatch):
    from freefall.types import DisplayGeometry

    display = DisplayGeometry(1, 100.0, 0.0, 400.0, 200.0, 1.0, True)
    monkeypatch.setattr(engine_mod, "list_displays", lambda: [display])
    monkeypatch.setattr(engine_mod, "_grab_display_image", lambda d: Image.new("RGB", (int(d.width_pt), int(d.height_pt)), "red"))
    with _Run(tmp_path) as run:
        engine = run.engine
        engine._frame_provider = None
        engine.own_area = (200, -10, 300, 50)

        def pixel(frame, x, y):
            return Image.open(io.BytesIO(frame.jpeg)).convert("RGB").getpixel((x, y))

        whole = engine._safe_capture(1)
        assert abs(pixel(whole, 150, 20)[0] - 128) < 12 and pixel(whole, 50, 20)[0] > 240 and pixel(whole, 150, 80)[0] > 240
        part = engine._safe_capture(1, (200.0, 0.0, 160.0, 90.0))
        assert abs(pixel(part, 30, 30)[0] - 128) < 12 and pixel(part, part.width - 30, part.height - 30)[0] > 240
        engine.settings.hide_from_recordings = True
        assert pixel(engine._safe_capture(1), 150, 20)[0] > 240, "Windows leaves it out already"
