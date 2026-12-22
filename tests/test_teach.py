"""Learning a task by watching, and doing it again when the screen has changed."""

from __future__ import annotations

from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover.engine import valid_step
from skyhover.teach import Lesson, Seen, Watcher, asked_to_watch, lesson_block, nearest, says_finished
from skyhover.workflows import WorkflowStore
from test_job import _Model
from test_regressions import _Run
from test_ui import _until, app, ui  # noqa: F401


def _typed(lesson, text, secret=False):
    for c in text:
        lesson.char(c, secret=secret)


def test_what_is_noted():
    lesson = Lesson("send the report")
    lesson.window("outlook.exe", "Outlook", was_open=True)
    lesson.click(Seen("Button", "New mail"), at=1.0)
    lesson.click(Seen("Edit", "To"), at=2.0)
    _typed(lesson, "danaa")
    lesson.key("backspace")
    _typed(lesson, '@x.org "hi"')
    lesson.key("enter")
    lesson.key("s", ["ctrl"])
    lesson.click(Seen("ListItem", "Report.xlsx"), at=5.0)
    lesson.click(Seen("ListItem", "Report.xlsx"), at=5.2)
    lesson.click(Seen("Button", "More"), right=True, at=8.0)
    lesson.click(Seen(), at=9.0, spot=(300, 200))
    lesson.scroll(10, 20, 120)
    lesson.scroll(11, 21, 240)
    lesson.scroll(11, 21, -120)
    steps = lesson.finish()
    assert steps == [
        'focus "Outlook"', 'click "New mail" [Button]', 'click "To" [Edit]', 'type "dana@x.org \\"hi\\""', "press enter", "press ctrl+s",
        'double "Report.xlsx" [ListItem]', 'right "More" [Button]', "click 300 200", "scroll 10 20 0 360", "scroll 11 21 0 -120",
    ]  # fmt: skip
    assert all(valid_step(s) for s in steps)


def test_opening_a_program_is_one_step_however_it_was_done():
    lesson = Lesson()
    lesson.window("files.exe", "Files", was_open=True)
    lesson.click(Seen("Button", "Start"), shell=True, at=1)
    _typed(lesson, "calc")
    lesson.key("enter")
    lesson.window("calc.exe", "Calculator", was_open=False)
    lesson.click(Seen("Button", "Seven"), at=2)
    lesson.key("tab", ["alt"])
    lesson.window("files.exe", "Files", was_open=True)
    lesson.click(Seen("Button", "Start"), shell=True, at=3)  # on the way to stop the lesson
    assert lesson.finish() == ['focus "Files"', 'open "Calculator"', 'click "Seven" [Button]', 'focus "Files"']


def test_passwords_are_never_kept():
    lesson = Lesson()
    lesson.click(Seen("Edit", "Password"))
    _typed(lesson, "hunter2", secret=True)
    assert "hunter2" not in lesson._text
    lesson.click(Seen("Button", "Sign in"))
    _typed(lesson, "half")
    lesson.private()
    assert lesson.finish() == ['click "Password" [Edit]', 'type "{{password}}"', 'click "Sign in" [Button]'] and lesson.skipped == 1


def test_words_for_teaching():
    for text, goal in (("Watch me send the report", "send the report"), ("watch how I tidy up", "tidy up"), ("let me show you how to file it", "file it"),
                       ("watch me", ""), ("regarde-moi", ""), ("je vais te montrer comment envoyer le rapport", "envoyer le rapport")):  # fmt: skip
        assert asked_to_watch(text) == goal, text
    for text in ("watch this video", "open the watch app", "what is the time", "show me how to do it"):
        assert asked_to_watch(text) is None, text
    assert says_finished("That's it!") and says_finished("j'ai fini") and not says_finished("I'm done with that report, close it")


def test_a_lesson_is_found_for_a_similar_request():
    lessons = [("send the monthly report", ["a"]), ("tidy my desktop", ["b"]), ("invoice", ["c"])]
    assert nearest("please send the monthly report for November to Dana", lessons)[1] == ["a"]
    assert nearest("send Dana a message", lessons) is None and nearest("pay the invoice", lessons) is None
    assert "Steps 1 to 2 are done" in lesson_block("x", ["a", "b", "c"], 2, "gone") and "adapt it" in lesson_block("x", ["a"])


def _teach(run, steps, taught=True):
    run.engine.workflows.save_workflow("send the monthly report", steps, description="send the monthly report", taught=taught)


def test_replayed_without_a_model_and_finished_by_one_if_needed(tmp_path):
    with _Run(tmp_path, safety_mode="yolo") as run:
        _teach(run, ["move 1 1", "move 2 2"])
        model = _Model('move 9 9\ndone\n')
        with patch.object(engine_mod, "resolve_provider", return_value=model):
            run.submit("send the monthly report")
            assert run.wait() == (True, ["move 1 1", "move 2 2"]) and model.prompts == [], "no model as long as it fits"
            run.finished.clear()
            _teach(run, ["move 1 1", 'open "gone"', "move 2 2"])
            with patch.object(engine_mod, "_safe_open_windows", side_effect=OSError("It isn't there.")):
                run.submit("send the monthly report")
                ok, commands = run.wait()
        assert ok and commands == ["move 1 1", "move 9 9", "done"]
        assert "Steps 1 to 1 are done. Then: It isn't there." in model.prompts[0] and '2. open "gone"' in model.prompts[0]


def test_an_ordinary_workflow_still_stops_when_it_fails(tmp_path):
    with _Run(tmp_path, safety_mode="yolo") as run:
        _teach(run, ['open "gone"'], taught=False)
        with patch.object(engine_mod, "_safe_open_windows", side_effect=OSError("no")), patch.object(
            engine_mod, "resolve_provider", side_effect=lambda *a: pytest.fail("no model")
        ):
            run.submit("send the monthly report")
            assert run.wait()[0] is False


def test_a_similar_request_gets_the_lesson(tmp_path):
    with _Run(tmp_path, safety_mode="yolo") as run:
        _teach(run, ['click "New mail" [Button]'])
        model = _Model("move 1 1\ndone\n")
        with patch.object(engine_mod, "resolve_provider", return_value=model):
            run.submit("please send the monthly report for November")
            run.wait()
        assert "[SHOWN BY THE USER]" in model.prompts[0] and 'click "New mail" [Button]' in model.prompts[0]


class _FakeWatcher(Watcher):
    def start(self): ...

    def stop(self):
        return self.lesson.finish()


def test_teaching_from_start_to_end(app, ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr("skyhover.teach.Watcher", _FakeWatcher)
    ui.submit("watch me send the report", by_voice=True)
    assert ui.island.state == "teach" and "send the report" in ui.island.teach_label.full_text()
    ui.submit("open something", by_voice=True)
    assert ui.island.state == "teach", "nothing else happens meanwhile"
    ui._watcher.lesson.click(Seen("Button", "Send"))
    ui.submit("that's it", by_voice=True)
    wf = ui.workflows.get_workflow("send the report")
    assert wf.taught and wf.commands == ['click "Send" [Button]'] and "Learned “send the report” in 1 step." in ui.island.result[1]
    ui.submit("watch me")
    ui.island.lesson_over.emit(False)
    assert len(ui.workflows.list_workflows()) == 1 and ui.island.state != "teach"


def test_steps_can_be_edited(app, ui):  # noqa: F811
    ui.workflows.save_workflow("demo", ["move 1 1"], taught=True)
    ui.refresh_workflows()
    w = ui.window
    assert w.wf_steps.toPlainText() == "move 1 1" and not w.save_steps_btn.isEnabled()
    w.wf_steps.setPlainText("move 1 1\ndance")
    w.save_steps_btn.click()
    assert "dance" in w.wf_note.text() and ui.workflows.get_workflow("demo").commands == ["move 1 1"]
    w.wf_steps.setPlainText('move 1 1\n\ntype "{{who}}"\n')
    w.save_steps_btn.click()
    wf = ui.workflows.get_workflow("demo")
    assert wf.commands == ["move 1 1", 'type "{{who}}"'] and wf.taught


def test_the_mark_survives_on_disk(tmp_path):
    store = WorkflowStore(tmp_path / "w.json")
    store.save_workflow("a", ["move 1 1"], taught=True)
    store.save_workflow("b", ["move 1 1"])
    assert [w.taught for w in WorkflowStore(tmp_path / "w.json").list_workflows()] == [True, False]
