"""Sticking with a job: the plan, the conversation, and not stopping early."""

from __future__ import annotations

import json
import time
from unittest.mock import patch

import pytest

import skyhover.engine as engine_mod
from skyhover.config import SkyHoverSettings
from skyhover.job import FORGET_AFTER_S, Job, asks_leave, is_follow_up
from test_regressions import _Run


class _Model:
    name, vendor, coordinate_space, keep_warm = "mock:m", "mock", "pixels", False

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    async def stream(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        yield self.replies.pop(0) if self.replies else "done\n"


@pytest.fixture
def ask(tmp_path):
    with _Run(tmp_path, safety_mode="yolo") as run:
        run.events = []
        run.engine.cb.on_activity = lambda kind, data: run.events.append((kind, data))

        def _ask(task, *replies, **settings):
            for name, value in settings.items():
                setattr(run.engine.settings, name, value)
            run.finished.clear()
            model = _Model(*replies)
            with patch.object(engine_mod, "resolve_provider", return_value=model) as resolve:
                run.submit(task)
                ok, commands = run.wait()
            model.used = resolve.call_args.args[0]
            return ok, commands, model, run.events[-1][1]["text"]

        _ask.run = run
        yield _ask


def test_it_goes_on_while_the_plan_has_open_steps(ask):
    ok, commands, model, end = ask(
        "build the whole thing please",
        'task add "Base"\ntask add "Lid"\ntask activate 1\nmove 1 1\n',
        'task done 1\ndone "The base is ready, the lid is next."\n',
        "task activate 2\nmove 2 2\ntask done 2\ndone\n",
    )
    assert ok and end == "" and commands == ["move 1 1", "move 2 2", "done"]  # the plan is not part of a workflow
    assert "Not finished: these steps are still open: 2. Lid" in model.prompts[2]
    assert "1. Base (doing)" in model.prompts[1] and "1. Base (done)" in model.prompts[2]
    assert [d["progress"] for k, d in ask.run.events if k == "plan"][-2:] == [(2, 2, "Lid"), None]


def test_the_plan_reports_what_is_done(ask):
    ask("build it please", 'task add "A"\ntask add "B"\ntask add "C"\ntask cancel 3\ntask done 1\nmove 1 1\n', "task done 2\ndone\n")
    seen = [(d["done"], d["total"]) for k, d in ask.run.events if k == "plan"]
    assert seen == [(0, 1), (0, 2), (0, 3), (0, 2), (1, 2), (2, 2)]


def test_it_does_not_ask_leave_for_what_was_asked(ask):
    ok, commands, model, end = ask(
        "please add a core to the cube",
        'done "I can add a core box. Do you want me to continue?"\n',
        "move 1 1\ndone\n",
    )
    assert ok and end == "" and commands[0] == "move 1 1"
    assert "do not ask again" in model.prompts[1]


def test_a_model_that_is_truly_stuck_may_stop(ask):
    ok, _commands, model, end = ask(
        "build the whole thing please", 'task add "Base"\ndone "Blocked."\n', 'done "The file is locked by another person."\n'
    )
    assert ok and end == "The file is locked by another person." and len(model.prompts) == 2


def test_what_only_the_user_knows_may_be_asked(ask):
    ok, _commands, model, end = ask("please email the invoice", 'done "Which Dana should it go to?"\n')
    assert ok and end == "Which Dana should it go to?" and len(model.prompts) == 1


def test_a_simple_request_stays_quick(ask):
    ok, _commands, model, _end = ask("please click export", "move 1 1\ndone\n")
    assert ok and len(model.prompts) == 1


def test_repeating_without_effect_is_noticed_then_stopped(ask):
    ok, _commands, model, end = ask("please press the button", *["move 1 1\n"] * 12, hard_model="")
    assert not ok and "kept trying the same step" in end and len(model.prompts) == 6
    assert "exactly the same thing" in model.prompts[3] and "exactly the same thing" not in model.prompts[2]


def test_a_follow_up_has_the_story_and_the_same_model(ask):
    ask("design a gear mechanism please", 'task add "Core"\nmove 1 1\ndone "Which size?"\n', 'done "Which size?"\n',
        subagents_enabled=True, provider="claude-code:opus", subagent_provider="claude-code:sonnet", hard_model="")  # fmt: skip
    _ok, _commands, model, _end = ask("yep, do it", "task done 1\ndone\n")
    assert model.used == "claude-code:opus", "a short follow-up must not go to the helper model"
    prompt = model.prompts[0]
    assert "User: design a gear mechanism please\nYou: Which size?" in prompt and "1. Core (to do)" in prompt
    _ok, _commands, model, _end = ask("close that", "move 1 1\ndone\n")
    assert model.used == "claude-code:sonnet"


def test_an_old_plan_does_not_hold_up_something_else(ask):
    ask("build it please", 'task add "Base"\ndone "x"\n', 'done "x"\n')
    ok, _commands, model, _end = ask("open the calendar page", "move 1 1\ndone\n")
    assert ok and len(model.prompts) == 1 and "from an earlier request" in model.prompts[0]


def test_steps_can_be_cancelled_and_plans_renewed():
    job = Job()
    for name in ("a", "b", "a"):
        job.add(name)
    assert [s.text for s in job.steps] == ["a", "b"]
    assert job.mark(1, "dropped") and job.progress() == (1, 1, "b") and not job.mark(9, "done")
    job.mark(2, "done")
    assert job.progress() is None
    assert job.add("c").id == 1 and [s.text for s in job.steps] == ["c"]


def test_memory_on_keeps_the_job_after_closing(tmp_path):
    path = tmp_path / "job.json"
    job = Job()
    job.keep_at(path)
    job.add("Core")
    job.remember("build it", "started")
    job.talk[0].at -= FORGET_AFTER_S * 10
    job.save()
    again = Job()
    again.keep_at(path)
    again.expire()
    assert again.steps == job.steps and again.talk[0].asked == "build it"
    again.keep_at(None)
    assert not path.exists() and again.steps, "turning it off deletes the file, not the job in hand"
    again.expire()
    assert not again.steps and not again.talk
    path.write_text("{broken", encoding="utf-8")
    broken = Job()
    broken.keep_at(path)
    assert broken.steps == []


def test_memory_off_writes_nothing(ask, tmp_path):
    ask("build it please", 'task add "Secret"\ntask done 1\ndone\n')
    assert not (tmp_path / "job.json").exists()
    assert "Secret" not in ask.run.log_file.read_text(encoding="utf-8")
    ask.run.engine.keep_job(True)
    assert "Secret" in json.loads((tmp_path / "job.json").read_text())["steps"][0]["text"]


def test_words():
    for text in ("Yep, do it.", "Gotta keep going.", "Okay, now we need a mechanism", "yeah I want that approach", "again"):
        assert is_follow_up(text), text
    for text in ("open chrome", "What is the total", "build a cube", "Export this invoice"):
        assert not is_follow_up(text), text
    assert asks_leave("Do you want me to set that up?") and asks_leave("Tell me if you want me to try that.")
    assert not asks_leave("Which size do you want?") and not asks_leave("The core is in place.")


def test_the_old_limit_is_raised(tmp_path):
    path = tmp_path / "settings.json"
    for saved, expected in ((8, 40), (12, 12)):
        path.write_text(json.dumps({"max_turns": saved}), encoding="utf-8")
        assert SkyHoverSettings.load(path).max_turns == expected
    assert time.time() > 0


def test_a_new_job_gets_its_own_plan_and_the_old_one_can_be_resumed(ask):
    ask("build the cube please", 'task add "Core"\ntask add "Edges"\ntask done 1\nmove 1 1\ndone "Which size?"\n', 'done "Which size?"\n')
    _ok, _c, model, _e = ask("find out what stops the recording", 'task add "Look"\nmove 1 1\n', "task done 1\ndone\n")
    plans = [(d["done"], d["total"]) for k, d in ask.run.events if k == "plan"]
    assert plans[-2:] == [(0, 1), (1, 1)], "not mixed with the two steps of the cube"
    assert "from an earlier request" in model.prompts[0]
    job = ask.run.engine.job
    assert [s.text for s in job.shelved] == ["Core", "Edges"] and job.steps[0].text == "Look"
    ok, commands, model, _e = ask("go on with the cube", "task resume\n", "task done 2\nmove 2 2\ndone\n")
    assert ok and "An unfinished plan: Edges." in model.prompts[0] and "2. Edges" in model.prompts[1]
    assert not job.open_steps() and commands[0] == "move 2 2"


def test_working_on_a_later_step_counts_the_ones_before_it(ask):
    ask("build it please", 'task add "A"\ntask add "B"\ntask add "C"\ntask activate 3\nmove 1 1\ntask done 1\ntask done 2\ntask done 3\ndone\n')
    seen = [(d["done"], d["total"]) for k, d in ask.run.events if k == "plan"]
    assert seen[3] == (2, 3) and seen[-1] == (3, 3)


def test_the_model_is_reminded_to_keep_the_plan(ask):
    moves = [f"move {n} {n}\n" for n in range(1, 6)]
    _ok, _c, model, _e = ask("build it please", 'task add "A"\nmove 9 9\n', *moves, "task done 1\ndone\n")
    reminded = ["Is the plan up to date?" in p for p in model.prompts]
    assert reminded == [False, False, False, False, True, False, False]


def test_the_shelf_is_saved_with_memory_on(tmp_path):
    job = Job()
    job.keep_at(tmp_path / "job.json")
    job.add("Core")
    job.set_aside()
    again = Job()
    again.keep_at(tmp_path / "job.json")
    assert [s.text for s in again.shelved] == ["Core"] and again.resume() and again.steps[0].text == "Core" and not again.resume()


@pytest.mark.parametrize(
    "task, reply",
    [
        ("Fellow browser.", 'done "Do you want me to close the browser?"\n'),  # really happened: it was then closed
        ("please deal with the thing over there", 'done "Did you mean the calendar? Should I open it?"\n'),
        ("ferme le truc de tantôt s'il te plaît", 'done "Je ne suis pas sûr. Veux-tu que je ferme Chrome?"\n'),
    ],
)
def test_an_unclear_request_is_never_guessed(ask, task, reply):
    ok, commands, model, end = ask(task, reply, "press alt+f4\ndone\n")
    assert ok and len(model.prompts) == 1 and "?" in end and ask.run.posted == []


def test_after_a_push_risky_steps_are_confirmed_even_in_yolo(ask):
    asked = []

    async def _no(text, reason):
        asked.append(text)
        return False

    ask.run.engine.cb.on_approval = _no
    ok, _c, _m, end = ask("please tidy up these old windows", 'done "Should I close them?"\n', "press alt+f4\ndone\n")
    assert not ok and asked == ["press alt+f4"] and ask.run.posted == [] and "wasn't allowed" in end
    assert ask("please close this window for me", "press alt+f4\ndone\n")[0] and len(asked) == 1, "asked for plainly, YOLO acts"


def test_french_words():
    from skyhover.engine import _early_step, _is_question
    from skyhover.ui import _VOICE_STOP_PHRASES
    from skyhover.voice import sounds_finished

    for text in ("oui, vas-y", "continue", "maintenant ajoute les axes", "c'est bon"):
        assert is_follow_up(text), text
    for text in ("ferme cette page", "ouvre le navigateur", "construis un cube"):
        assert not is_follow_up(text), text
    assert _is_question("qu'est-ce qu'il y a à l'écran") and _is_question("combien ça coûte") and not _is_question("ferme cette page")
    assert asks_leave("Veux-tu que je continue ?") and not asks_leave("C'est terminé.")
    assert "arrête" in _VOICE_STOP_PHRASES and "annule" in _VOICE_STOP_PHRASES
    assert _early_step("ouvre chrome et trouve") == ("open", "chrome")
    assert not sounds_finished("ouvre chrome et") and sounds_finished("ferme cette page.")
