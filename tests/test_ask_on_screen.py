"""Asking on the screen: marks, answers and what the model is told."""

from __future__ import annotations

import asyncio
import collections
import threading
from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover import marks
from skyhover.marks import Answer, Mark, Wanted
from test_job import _Model
from test_regressions import _Run

PONDS = 'mark 10 10 40 20 "Heron Pond"\nmark 100 10 40 20 "Mill Pond"\nask "Which pond?"\nclick 20 20\n'


@pytest.fixture
def ask(tmp_path, monkeypatch):
    def _nothing(**_kwargs):
        raise OSError("what is open on this PC must not matter here")

    monkeypatch.setattr(engine_mod, "extract_foreground_uia", _nothing)
    with _Run(tmp_path, safety_mode="yolo") as run:
        run.events, run.asked, run.rings, run.approved = [], [], [], []
        run.engine.cb.on_activity = lambda kind, data: run.events.append((kind, data))
        run.engine.cb.on_marks = lambda rings, hwnd: run.rings.append(rings)

        def _ask(task, *replies, answers=(), allow=True, alone=False, **settings):
            for name, value in settings.items():
                setattr(run.engine.settings, name, value)
            left = list(answers)

            async def _choice(question, labels):
                run.asked.append((question, labels, list(run.posted)))
                await asyncio.sleep(0)
                return left.pop(0) if left else None

            async def _approval(what, why):
                run.approved.append((what, why, run.rings[-1] if run.rings else None))
                return allow

            run.engine.cb.on_choice, run.engine.cb.on_approval = _choice, _approval
            run.finished.clear()
            model = _Model(*replies)
            with patch.object(engine_mod, "resolve_provider", return_value=model):
                run.engine.start()
                run.engine.submit_task(task, alone=alone)
                ok, commands = run.wait()
            return ok, commands, model, run.events[-1][1]

        _ask.run = run
        yield _ask


@pytest.mark.parametrize("line, wanted", [
    ('mark #12 "Mill Pond"', Wanted(id=12, label="Mill Pond")),
    ('mark 10 20 30.5 40 "He said \\"hi\\""', Wanted(box=(10, 20, 30.5, 40), label='He said "hi"')),
    ("mark #3", Wanted(id=3)),
    ("mark 1 2 3", None), ("click #3", None), ('mark "Mill Pond"', None),
])  # fmt: skip
def test_mark_lines(line, wanted):
    assert marks.parse_mark(line) == wanted


LABELS = ["Heron Pond", "Mill Pond", "Otter Pond", "Mill Street"]


@pytest.mark.parametrize("said, pick", [
    ("two", 1), ("Number two.", 1), ("the second one", 1), ("to", 1), ("one", 0), ("the first one", 0), ("the last one", 3),
    ("le deuxième", 1), ("numéro 3", 2), ("la dernière", 3), ("otter", 2), ("the mill pond please", 1), ("street", 3),
    ("none of these", -1), ("no", -1), ("not this one", -1), ("aucun", -1),
    ("mill", None), ("five", None), ("make it bigger", None), ("rename all of them", None), ("", None),
])  # fmt: skip
def test_spoken_choices(said, pick):
    assert marks.picked(said, LABELS) == pick


def test_a_choice_is_shown_asked_and_acted_on(ask):
    ok, commands, model, _end = ask("click the pond", PONDS, "click 110 20\ndone\n", answers=[Answer(pick=1)])
    question, labels, posted = ask.run.asked[0]
    assert (question, labels) == ("Which pond?", ["Heron Pond", "Mill Pond"]) and not posted, "nothing is done before the answer"
    assert len(ask.run.rings[0]) == 2 and ask.run.rings[-1] == [], "the rings are gone before it acts"
    assert ok and commands == ["click 110 20", "done"], "the step after ask was a guess"
    assert 'chose number 2: "Mill Pond"' in model.prompts[1]


def test_a_no_and_other_words_reach_the_model(ask):
    _ok, commands, model, end = ask("click the pond", PONDS, 'done "Which one, then?"\n', answers=[Answer()])
    assert "said no to all of them" in model.prompts[1] and not ask.run.posted and end["asks"]
    _ok, _commands, model, _end = ask("click the pond", PONDS, "done\n", answers=[Answer(words="the one near the road")])
    assert 'answered: "the one near the road"' in model.prompts[1]


def test_nobody_answers(ask):
    ok, commands, model, end = ask("click the pond", PONDS)
    assert ok and commands == [] and len(model.prompts) == 1 and not ask.run.posted
    assert end["asks"] and end["text"] == "Which pond?", "a later answer goes on from here"


def test_a_yes_to_one_thing(ask):
    _ok, commands, model, _end = ask("rename the pond", 'mark 100 10 40 20 "Mill Pond becomes Miller Pond"\nask "Rename it?"\n', "click 110 20\ndone\n", answers=[Answer(pick=0)])
    assert "The user said yes" in model.prompts[1] and commands == ["click 110 20", "done"]


def test_it_cannot_ask_for_ever(ask):
    ok, _commands, model, end = ask("click the pond", *[PONDS] * 20, answers=[Answer()] * 20)
    assert ok and len(ask.run.asked) == engine_mod.MAX_QUESTIONS + 1 == len(model.prompts) and end["asks"]


def test_marks_without_a_question_still_ask(ask):
    ask("click the pond", 'mark 10 10 40 20 "A"\nmark 100 10 40 20 "B"\nclick 20 20\n', "done\n", answers=[Answer(pick=0)])
    assert ask.run.asked[0][0] == "Which one do you mean?" and not ask.run.posted


def test_it_can_be_switched_off(ask):
    _ok, _commands, model, _end = ask("click the pond", PONDS, "done\n", ask_on_screen="never")
    assert "[ASK ON SCREEN]" not in model.prompts[0] and not ask.run.asked


def test_every_change_first(ask):
    ok, _commands, _model, _end = ask("click export please", "scroll 5 5 0 100\nclick 20 20\ndone\n", ask_on_screen="always")
    assert ok and len(ask.run.approved) == 1 and ask.run.approved[0][2], "scrolling changes nothing; the click is ringed"
    ask.run.posted.clear()
    ok, _commands, _model, end = ask("click export please", "click 20 20\ndone\n", ask_on_screen="always", allow=False)
    assert not ok and not ask.run.posted and "didn't want" in end["text"]


def test_a_risky_step_is_ringed_and_a_job_nobody_started_always_asks(ask):
    ok, *_ = ask("close it", "press ctrl+w\ndone\n", allow=False)
    assert ok and not ask.run.approved, "the user switched the questions off"
    ok, *_ = ask("close it", "press ctrl+w\ndone\n", allow=False, alone=True)
    assert not ok and len(ask.run.approved) == 1


def test_places_beside_the_screen_are_not_marked(ask):
    from freefall.act.mapping import Mapping
    from test_skyhover import _make_frame

    frame, engine = _make_frame(), ask.run.engine
    mapping = Mapping.for_frame(frame)
    assert engine._placed(Wanted(box=(-900, -900, 20, 20)), mapping, frame.display) is None
    assert engine._placed(Wanted(id=7), mapping, frame.display) is None
    assert isinstance(engine._placed(Wanted(box=(5, 5, 20, 20), label="x"), mapping, frame.display), Mark)


def test_the_next_request_can_be_typed_without_mixing_the_keys(ask):
    engine = ask.run.engine
    engine.user_typing = True
    threading.Timer(0.4, lambda: setattr(engine, "user_typing", False)).start()
    ok, _commands, model, _end = ask("click export please", "click 20 20\ndone\n", "click 20 20\ndone\n")
    assert ok and len(model.prompts) == 2, "it waited, and then looked again"


def test_programs_that_need_a_picture_get_one_at_once(ask):
    engine = ask.run.engine
    engine._looks["qgis.exe"] = collections.deque([True, True], maxlen=6)
    assert not engine._sees_better("qgis.exe"), "twice may be chance"
    engine._looks["qgis.exe"].append(True)
    assert engine._sees_better("qgis.exe") and not engine._sees_better("notepad.exe")
    assert not engine._sees_better("qgis.exe"), "now and then it finds out again"


# On the island, by voice and on the phone -----------------------------------------------------------

from skyhover.island import NOBODY  # noqa: E402
from skyhover.rings import clear_spot, to_qt  # noqa: E402
from test_ui import _until, app, ui  # noqa: E402, F401

RINGS = [Mark(100, 100, 80, 40, "Heron Pond"), Mark(300, 100, 80, 40, "Mill Pond")]


@pytest.fixture
def open_choice(app, ui):  # noqa: F811
    """Ask the way the engine does, from another thread."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    def _open(rings=RINGS):
        ui.engine.cb.on_marks(rings, 0)
        answer = asyncio.run_coroutine_threadsafe(ui.engine.cb.on_choice("Which pond?", [m.label for m in rings]), loop)
        _until(app, lambda: ui.island.confirming)
        return answer

    yield _open
    loop.call_soon_threadsafe(loop.stop)
    thread.join(2)
    ui.rings.clear()


def test_the_choices_are_on_the_island_and_on_the_screen(app, ui, open_choice):  # noqa: F811
    answer = open_choice()
    assert ui.island.state == "choose" and [b.text() for b in ui.island.choices if not b.isHidden()] == ["1    Heron Pond", "2    Mill Pond"]
    assert len(ui.rings.badges) == 2 and all(h in ui.engine.exclude_hwnds for h in ui.rings.hwnds())
    ui.rings.badges[1].click()
    assert answer.result(2) == Answer(pick=1) and not ui.island.confirming
    ui.engine.cb.on_marks([], 0)
    app.processEvents()
    assert not ui.rings.isVisible() and not ui.rings.badges and len(ui.engine.exclude_hwnds) == 4  # island, marks, settings and pointer


@pytest.mark.parametrize("said, wants", [
    ("the second one", Answer(pick=1)), ("heron", Answer(pick=0)), ("none of these", Answer()), ("the one by the road", Answer(words="the one by the road")),
])  # fmt: skip
def test_the_choice_can_be_spoken(app, ui, open_choice, said, wants):  # noqa: F811
    answer = open_choice()
    assert ui._take_answer("hmm") and ui.island.confirming, "one unclear word is not an answer"
    assert ui._take_answer(said) and answer.result(2) == wants


def test_a_yes_for_one_thing_and_time_running_out(app, ui, open_choice):  # noqa: F811
    answer = open_choice(RINGS[:1])
    assert ui.island.state == "confirm" and not ui.rings.badges and ui.island.confirm_text.text() == "Heron Pond"
    assert ui._take_answer("yes") and answer.result(2) == Answer(pick=0)
    answer = open_choice(RINGS[:1])
    ui.island.decide(False)
    assert answer.result(2) == Answer()
    for rings in (RINGS, RINGS[:1]):
        answer = open_choice(rings)
        ui.island._confirm_left = 1
        ui.island._confirm_tick()
        assert answer.result(2) is None, "nobody there is not a no"
    assert NOBODY < -1


def test_the_phone_gets_the_choices(app, ui, open_choice):  # noqa: F811
    answer = open_choice()
    question = ui.phone._question
    assert question["options"] == ["Heron Pond", "Mill Pond"]
    ui.phone._on_command("answer", {"id": question["id"], "yes": True, "pick": 1}, "Fold")
    assert answer.result(2) == Answer(pick=1)
    answer = open_choice()
    ui.phone._on_command("answer", {"id": ui.phone._question["id"], "yes": False, "pick": -1}, "Fold")
    assert answer.result(2) == Answer()


def test_the_island_makes_room_and_goes_home():
    from PySide6.QtCore import QPointF, QRect, QRectF

    area, size = QRect(0, 0, 1920, 1040), QRectF(0, 0, 420, 250)
    home = QPointF(750, 20)
    assert clear_spot(size, home, area, [QRectF(100, 700, 80, 40)]) == home
    spot = clear_spot(size, home, area, [QRectF(800, 50, 80, 40)])
    assert spot.y() > 700, "at the bottom, away from it"
    assert clear_spot(size, home, area, [QRectF(0, 0, 1920, 1040)]) == home, "nowhere is better"


def test_scaled_screens():
    from PySide6.QtCore import QPointF, QRect

    class _Screen:
        def __init__(self, area, ratio):
            self.geometry, self.devicePixelRatio = (lambda: area), (lambda: ratio)

    screens = [_Screen(QRect(0, 0, 1280, 720), 1.5), _Screen(QRect(1920, 0, 1920, 1080), 1.0)]
    assert to_qt(960, 540, screens) == QPointF(640, 360) and to_qt(2000, 50, screens) == QPointF(2000, 50)
