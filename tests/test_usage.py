"""Counting what is asked of the models."""

from __future__ import annotations

import asyncio
import datetime

from skyhover import usage
from skyhover.providers import claude_code
from skyhover.usage import UsageLog

DAY = datetime.date(2026, 12, 23)


def test_it_counts_by_day_and_survives_a_restart(tmp_path):
    now = [DAY]
    log = UsageLog(tmp_path / "usage.json", lambda: now[0])
    log.add("jobs", "claude-code:sonnet", sent=1000, written=50, price=0.01)
    log.add("jobs", "claude-code:sonnet", sent=500, written=50, price=0.01)
    log.add("watch", "claude-code:haiku", sent=3000, written=200)
    now[0] += datetime.timedelta(days=1)
    log = UsageLog(tmp_path / "usage.json", lambda: now[0])
    log.add("scheduled", "antigravity:gemini", sent=10)
    assert [r[0] for r in log.rows(1)] == ["scheduled"] and log.total(7).requests == 4
    assert log.total(7, ("jobs",)) == usage.Count(2, 1500, 100, 0.02)
    now[0] += datetime.timedelta(days=200)
    log.add("jobs", "x")
    assert log.total(400).requests == 1, "old days are dropped"


def test_the_limit_is_only_for_what_happens_by_itself(tmp_path):
    log = UsageLog(tmp_path / "u.json", lambda: DAY)
    for kind in ("jobs", "jobs", "helpers", "watch", "scheduled"):
        log.add(kind, "m")
    assert log.left_today(3) == 1 and log.left_today(2) == 0 and log.left_today(0) > 1000


def test_a_damaged_file_does_no_harm(tmp_path):
    for text in ("{", "[]", '{"2026-12-23": {"jobs|m": ["x"]}}', '{"2026-12-23": 5}'):
        (tmp_path / "u.json").write_text(text, encoding="utf-8")
        log = UsageLog(tmp_path / "u.json", lambda: DAY)
        log.add("jobs", "m")
        assert log.total().requests == 1


def test_requests_count_for_the_job_that_made_them(tmp_path):
    log = UsageLog(tmp_path / "u.json", lambda: DAY)

    async def _go():
        usage.record("m")  # outside any job: not counted
        usage.begin(log, "jobs")
        usage.record("m", sent=None, written=None, price=None)
        with usage.counted_as(log, "helpers"):
            await asyncio.create_task(asyncio.sleep(0, usage.record("m", sent=5)))
        usage.record("m")

    asyncio.run(_go())
    assert {r[0]: r[2].requests for r in log.rows()} == {"jobs": 2, "helpers": 1}


def test_claudes_running_total_is_split_by_reply(tmp_path):
    log = UsageLog(tmp_path / "u.json", lambda: DAY)
    session = claude_code._WarmClaudeSession("claude", "sonnet")
    used = {"input_tokens": 2, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 900, "output_tokens": 7}
    with usage.counted_as(log, "jobs"):
        assert session.count({"type": "result", "usage": used, "total_cost_usd": 0.01})
        session.count({"type": "result", "usage": used, "total_cost_usd": 0.025})
    total = log.total()
    assert (total.requests, total.sent, total.written) == (2, 2004, 14) and abs(total.price - 0.025) < 1e-9
    session.cleanup_sync()


def test_claude_does_not_carry_the_users_connectors():
    import inspect

    assert "--strict-mcp-config" in claude_code.LEAN and "*LEAN" in inspect.getsource(claude_code._WarmClaudeSession.ensure_started)


def test_in_words():
    assert usage.describe(usage.Count()) == "Nothing yet"
    assert usage.describe(usage.Count(1, 900, 50, 0)) == "1 request, 950 tokens"
    assert usage.describe(usage.Count(12, 47_000, 1000, 0.052)) == "12 requests, 48 thousand tokens, about $0.05 at list price"
