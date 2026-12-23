"""The phone page: who gets in, what a phone may do, and what it is shown."""

from __future__ import annotations

import io
import json
import re
import struct
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import skyhover.phone as phone_mod
from skyhover.remote import server as server_mod
from skyhover.remote import tailscale, touch
from skyhover.remote.devices import CODE_LASTS_S, FORGET_AFTER_S, Devices, clean_name
from skyhover.remote.screen import HEAD, Monitor, Stream, changed_boxes
from skyhover.remote.server import COOKIE, PAGE, PhoneServer
from skyhover.remote.touch import Touch
from test_ui import _until, app, ui  # noqa: F401

HOST = "pc.tail1234.ts.net"
PAGE_HEADERS = {"host": HOST, "origin": f"https://{HOST}"}


class _NoStream:
    """Stands in for the thread that takes pictures."""

    monitor = Monitor(1, 0, 0, 1920, 1080, True)

    def __init__(self, *args, **kwargs):
        self.on, self.asked = False, []

    def start(self): ...
    def stop(self): ...
    def hurry(self): ...

    def show(self, **kwargs):
        self.on = kwargs["on"]
        self.asked.append(kwargs)

    def drawn(self, number): ...


@pytest.fixture
def sent(monkeypatch):
    """What would reach the mouse and keyboard."""
    events = []

    def _send(batch):
        events.extend((e.type, e.u.mouse.flags) if e.type == 0 else (e.type, e.u.key.vk, e.u.key.scan, e.u.key.flags) for e in batch)
        return True

    monkeypatch.setattr(Touch.__init__, "__defaults__", (_send,))
    monkeypatch.setattr(Touch, "position", staticmethod(lambda: (100, 100)))
    monkeypatch.setattr(Touch, "_desktop", staticmethod(lambda: (0, 0, 3840, 1080)))
    return events


@pytest.fixture
def remote(tmp_path, sent):
    commands, asked = [], []

    class _Server(PhoneServer):
        allow = True
        touch_on = True

    server = _Server(
        Devices(tmp_path / "phones.json"),
        on_command=lambda kind, data, who: commands.append((kind, data, who)),
        on_pair=lambda name, number, answer: (asked.append((name, number)), answer(server.allow)),
        hear=lambda sound: f"{len(sound)} bytes heard",
        may_touch=lambda: server.touch_on,
        stream=_NoStream,
        find_monitors=lambda: [_NoStream.monitor],
        blocked=lambda: "",
    )
    server.hosts.add(HOST)
    server.commands, server.asked = commands, asked
    server.client = TestClient(server.app, base_url=f"https://{HOST}")
    return server


def _pair(remote, **headers) -> str:
    """Pair a phone and return its key."""
    code = remote.devices.new_code()
    reply = remote.client.post("/pair", json={"code": code, "name": "Fold", "number": "1234"}, headers={**PAGE_HEADERS, **headers})
    assert reply.status_code == 200, reply.text
    remote.client.cookies.clear()
    return re.search(rf"{COOKIE}=([^;]+)", reply.headers["set-cookie"])[1]


def _live(remote, key, **headers):
    return remote.client.websocket_connect("/live", headers={**PAGE_HEADERS, "cookie": f"{COOKIE}={key}", **headers})


def _until_true(condition, timeout=3.0):
    until = time.monotonic() + timeout
    while not condition() and time.monotonic() < until:
        time.sleep(0.01)
    assert condition()


# Who gets in ------------------------------------------------------------------------------------


def test_a_phone_pairs_once_with_the_code_and_a_yes_at_the_pc(remote):
    code = remote.devices.new_code()
    body = {"code": code, "name": "My <b>Fold</b>\n", "number": "4821"}
    reply = remote.client.post("/pair", json=body, headers=PAGE_HEADERS)
    assert reply.json() == {"paired": True, "name": "My bFoldb"} and remote.asked == [("My bFoldb", "4821")]
    cookie = reply.headers["set-cookie"].lower()
    assert all(part in cookie for part in ("httponly", "secure", "samesite=strict", "path=/"))
    assert remote.client.post("/pair", json=body, headers=PAGE_HEADERS).status_code == 403, "the code works once"


def test_a_no_at_the_pc_keeps_the_phone_out(remote):
    remote.allow = False
    reply = remote.client.post("/pair", json={"code": remote.devices.new_code(), "name": "x", "number": "1111"}, headers=PAGE_HEADERS)
    assert reply.status_code == 403 and "set-cookie" not in reply.headers and remote.devices.list() == []


def test_guessing_the_code_ends_it(remote, monkeypatch):
    async def _no_wait(_seconds):
        return None

    monkeypatch.setattr(server_mod.asyncio, "sleep", _no_wait)
    code = remote.devices.new_code()
    for _ in range(5):
        assert remote.client.post("/pair", json={"code": "wrong"}, headers=PAGE_HEADERS).status_code == 403
    assert remote.client.post("/pair", json={"code": code}, headers=PAGE_HEADERS).status_code == 403
    assert not remote.asked, "the PC is not bothered by guesses"


@pytest.mark.parametrize("body", ["", "[]", "null", '{"code": null}', '{"code": ""}', '{"code": 5}', "{" * 3000])
def test_nonsense_does_not_pair(remote, body):
    assert remote.client.post("/pair", content=body, headers=PAGE_HEADERS).status_code == 403


def test_codes_run_out_and_forgotten_phones_too(tmp_path):
    now = [1000.0]
    devices = Devices(tmp_path / "d.json", now=lambda: now[0])
    code = devices.new_code()
    now[0] += CODE_LASTS_S + 1
    assert not devices.use_code(code) and not devices.use_code("")
    device, key = devices.add("Fold", "me@example.com")
    assert key not in (tmp_path / "d.json").read_text("utf-8"), "only a hash is kept"
    assert Devices(tmp_path / "d.json", now=lambda: now[0]).check(key, "me@example.com").id == device.id
    assert devices.check(key, "someone@else.com") is None and devices.check(key) is None and devices.check("") is None
    now[0] += FORGET_AFTER_S + 1
    assert devices.check(key, "me@example.com") is None


def test_only_the_newest_phones_are_kept():
    now = [0.0]
    devices = Devices(None, now=lambda: now[0])
    for n in range(12):
        now[0] = n
        devices.add(f"Phone {n}")
    assert [d.name for d in devices.list()] == [f"Phone {n}" for n in range(11, 1, -1)]
    assert clean_name(None) == "Phone" and len(clean_name("x" * 99)) == 30


@pytest.mark.parametrize(
    "headers",
    [
        {"origin": "https://evil.example"},
        {"origin": ""},
        {"host": "evil.example", "origin": "https://evil.example"},
        {"tailscale-funnel-request": "?1"},
        {"cookie": f"{COOKIE}=guess"},
        {"cookie": ""},
        {"tailscale-user-login": "someone@else.com"},
    ],
)
def test_strangers_do_not_see_the_screen(remote, headers):
    key = _pair(remote)
    with pytest.raises(WebSocketDisconnect) as closed, _live(remote, key, **headers) as ws:
        ws.receive_json()
    assert closed.value.code in (4401, 1000)
    assert remote.watching == []


def test_other_names_and_funnel_get_nothing(remote):
    for headers in ({"host": "evil.example"}, {"host": HOST, "tailscale-funnel-request": "?1"}):
        assert remote.client.get("/", headers=headers).status_code == 421
        assert remote.client.get("/me", headers=headers).status_code == 421
    page = remote.client.get("/", headers={"host": HOST})
    assert page.status_code == 200 and "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert remote.client.get("/../server.py", headers={"host": HOST}).status_code == 404


def test_removing_a_phone_closes_its_page(remote):
    key = _pair(remote)
    with _live(remote, key) as ws:
        assert ws.receive_json()["me"] == "Fold"
        remote.remove(remote.devices.list()[0].id)
        with pytest.raises(WebSocketDisconnect):
            while True:
                ws.receive_json()
    with pytest.raises(WebSocketDisconnect), _live(remote, key) as ws:
        ws.receive_json()


def test_it_listens_on_this_pc_only(remote):
    port = remote.start()
    try:
        import socket

        assert {f"127.0.0.1:{port}", f"localhost:{port}"} <= remote.hosts
        with socket.create_connection(("127.0.0.1", port), 2):
            pass
        for address in {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}:
            with pytest.raises(OSError):
                socket.create_connection((address, port), 0.5)
    finally:
        remote.stop()
    assert not remote.running


# What a phone may do --------------------------------------------------------------------------------


def test_requests_answers_and_stop_are_passed_on(remote):
    remote.publish(running=True, title="Tidy up")
    with _live(remote, _pair(remote)) as ws:
        first = ws.receive_json()
        assert first["title"] == "Tidy up" and first["monitors"] == [{"id": 1, "w": 1920, "h": 1080, "main": True}]
        for message in (
            {"t": "ask", "text": "  open mail  "}, {"t": "ask", "text": "  "}, {"t": "answer", "id": 3, "yes": True}, {"t": "answer", "id": 4, "yes": "yes"},
            {"t": "stop"}, {"t": "resume", "text": "go on"}, {"t": "nonsense"}, {"t": "answer"},
        ):  # fmt: skip
            ws.send_json(message)
        ws.send_text("not json")
        ws.send_text("[1, 2]")
        ws.send_json({"t": "ask", "text": "still here"})
        _until_true(lambda: len(remote.commands) == 6)
    assert remote.commands == [
        ("ask", {"text": "open mail", "monitor": 1}, "Fold"), ("answer", {"id": 3, "yes": True, "pick": -1}, "Fold"), ("answer", {"id": 4, "yes": False, "pick": -1}, "Fold"),
        ("stop", {}, "Fold"), ("resume", {"text": "go on"}, "Fold"), ("ask", {"text": "still here", "monitor": 1}, "Fold"),
    ]  # fmt: skip


def test_touch_needs_control_and_pauses_the_job_first(remote, sent):
    with _live(remote, _pair(remote)) as ws:
        ws.send_json({"t": "click"})
        ws.send_json({"t": "control", "on": True})
        while ws.receive_json().get("touching") is not True:
            pass
        assert not sent and remote.in_control == "Fold"
        ws.send_json({"t": "click", "b": "right"})
        _until_true(lambda: sent)
        assert remote.commands == [("touched", {}, "Fold")] and sent == [(0, 0x0008), (0, 0x0010)]
        remote.touch_on = False  # switched off at the PC
        ws.send_json({"t": "click"})
        while ws.receive_json().get("touching") is not False:
            pass
        assert len(sent) == 2 and remote.in_control == ""


def test_nothing_stays_pressed_when_the_phone_goes(remote, sent):
    with _live(remote, _pair(remote)) as ws:
        ws.send_json({"t": "control", "on": True})
        ws.send_json({"t": "button", "b": "left", "down": True})
        _until_true(lambda: sent == [(0, 0x0002)])
    _until_true(lambda: sent == [(0, 0x0002), (0, 0x0004)])


def test_odd_numbers_and_keys_do_no_harm(remote, sent):
    with _live(remote, _pair(remote)) as ws:
        ws.send_json({"t": "control", "on": True})
        for message in ({"t": "move", "dx": 1e99, "dy": 0}, {"t": "move", "dx": "x", "dy": 0}, {"t": "to", "x": None, "y": 0}, {"t": "key", "k": "launch"}, {"t": "click", "b": "nose"}):
            ws.send_json(message)
        ws.send_text('{"t": "move", "dx": NaN, "dy": 0}')
        ws.send_json({"t": "key", "k": "c", "mods": ["ctrl", "nose"]})
        _until_true(lambda: sent)
    assert sent == [(1, 0x11, 0, 0), (1, 0x43, 0, 0), (1, 0x43, 0, 2), (1, 0x11, 0, 2)]


def test_a_spoken_request(remote):
    with _live(remote, _pair(remote)) as ws:
        ws.receive_json()
        ws.send_bytes(b"ignored")
        ws.send_json({"t": "sound", "do": "start"})
        ws.send_bytes(b"\0" * 3200)
        ws.send_json({"t": "sound", "do": "end"})
        assert ws.receive_json() == {"t": "heard", "text": "3200 bytes heard"}
        ws.send_json({"t": "sound", "do": "start"})
        ws.send_bytes(b"\0" * 3200)
        ws.send_json({"t": "sound", "do": "cancel"})
        ws.send_json({"t": "stop"})
        _until_true(lambda: ("stop", {}, "Fold") in remote.commands)
    assert [c[0] for c in remote.commands] == ["ask", "stop"]


def test_a_put_down_phone_loses_control(remote, monkeypatch):
    monkeypatch.setattr(server_mod, "TOUCH_IDLE_S", 0.05)
    key = _pair(remote)
    remote.start()
    try:
        from websockets.sync.client import connect

        base = f"localhost:{remote.port}"
        with connect(f"ws://{base}/live", origin=f"http://{base}", additional_headers={"Cookie": f"{COOKIE}={key}"}) as ws:
            ws.send(json.dumps({"t": "control", "on": True}))
            _until_true(lambda: remote.in_control == "Fold")
            _until_true(lambda: remote.in_control == "")
    finally:
        remote.stop()


# Mouse and keyboard ----------------------------------------------------------------------------------


def test_typing_keys_and_wheel(sent):
    hand = Touch()
    hand.text("a€\n\x07😀")
    assert [e[2] or e[1] for e in sent if not e[3] & 2] == [ord("a"), 0x20AC, 0x0D, 0xD83D, 0xDE00]
    sent.clear()
    hand.wheel(0, 0)
    hand.wheel(0, 99999)
    assert len(sent) == 1
    sent.clear()
    hand.button("left", False)
    assert not sent, "it was not held"


def test_the_pointer_stays_on_the_chosen_screen(monkeypatch):
    seen = []
    monkeypatch.setattr(Touch, "_desktop", staticmethod(lambda: (0, 0, 3840, 1080)))
    hand = Touch(send=lambda batch: seen.extend((e.u.mouse.dx, e.u.mouse.dy, e.u.mouse.extra) for e in batch) or True)
    hand.move_to(99999, -5, (1920, 0, 1920, 1080))
    x, y, tag = seen[0]
    assert (x * 3840 // 65536, y * 1080 // 65536, tag) == (3839, 0, touch.PHONE_TAG)


def test_slow_movement_adds_up_and_does_not_drift(monkeypatch):
    """Windows rounds down, so a careless conversion loses every small step to the right."""
    at = [1000, 500]

    def _windows(batch):
        at[:] = [batch[0].u.mouse.dx * 3840 // 65536, batch[0].u.mouse.dy * 1080 // 65536]
        return True

    monkeypatch.setattr(Touch, "_desktop", staticmethod(lambda: (0, 0, 3840, 1080)))
    monkeypatch.setattr(Touch, "position", staticmethod(lambda: tuple(at)))
    hand = Touch(send=_windows)
    for _ in range(50):
        hand.move_by(0.3, 0.3, (0, 0, 3840, 1080))
    assert at == [1015, 515]
    for _ in range(50):
        hand.move_by(-0.3, -0.3, (0, 0, 3840, 1080))
    assert at == [1000, 500]
    for x in range(0, 3840, 7):
        hand.move_to(x, 3, (0, 0, 3840, 1080))
        assert at == [x, 3]
    at[:] = [200, 200]  # someone moved the real mouse
    hand.move_by(1, 1, (0, 0, 3840, 1080))
    assert at == [201, 201]


def test_phone_input_counts_as_a_person():
    from freefall._win32 import OUR_TAG

    assert touch.PHONE_TAG != OUR_TAG


# The picture --------------------------------------------------------------------------------------------


def test_only_what_changed_is_sent():
    before = np.zeros((1080, 1920, 3), np.uint8)
    assert changed_boxes(None, before) == [(0, 0, 1920, 1080)] and changed_boxes(before, before.copy()) == []
    now = before.copy()
    now[100:110, 200:210] = 9
    now[1079, 1919] = 9
    boxes = changed_boxes(before, now)
    assert boxes == [(192, 96, 224, 128), (1888, 1056, 1920, 1080)]
    now[:] = 9
    assert changed_boxes(before, now) == [(0, 0, 1920, 1080)]
    rng = np.random.default_rng(1)
    for _ in range(20):  # nothing that changed is ever left out
        now = before.copy()
        for x, y in zip(rng.integers(0, 1920, 9), rng.integers(0, 1080, 9)):
            now[y, x] = 5
        left = np.any(now != before, axis=2)
        for a, b, c, d in changed_boxes(before, now):
            left[b:d, a:c] = False
        assert not left.any()


def test_the_stream_waits_for_the_phone_and_covers_passwords():
    pictures, told, tick = [], [], [0]
    screen = Monitor(1, 1920, 0, 640, 360, True)

    def _grab(_monitor):
        tick[0] += 1
        return Image.new("RGB", (640, 360), (0, (tick[0] * 40) % 250, 0))

    stream = Stream(pictures.append, told.append, find=lambda: [screen], grab=_grab, cover=lambda: [(1920, 0, 2240, 360)], pointer=lambda: (2240, 180))
    stream.start()
    try:
        time.sleep(0.1)
        assert not pictures, "nothing is taken until a phone looks"
        stream.show(on=True)
        _until_true(lambda: pictures)
        time.sleep(0.4)
        kind, number, x, y, w, h, last = HEAD.unpack(pictures[0][: HEAD.size])
        assert len(pictures) == 1 and (kind, x, y, w, h, last) == (1, 0, 0, 640, 360, 1)
        picture = Image.open(io.BytesIO(pictures[0][HEAD.size :]))
        assert abs(picture.getpixel((100, 100))[2] - 76) < 12, "the password window is covered"
        assert picture.getpixel((500, 100))[2] < 20
        stream.drawn(number)
        _until_true(lambda: len(pictures) == 2)
        assert told[0] == {"t": "screen", "w": 640, "h": 360, "monitor": 1} and told[1] == {"t": "pointer", "x": 0.5, "y": 0.5}
    finally:
        stream.stop()
    stream.join(3)
    assert not stream.is_alive()


def test_the_page_and_the_picture_header_agree():
    script = (PAGE / "app.js").read_text("utf-8")
    assert HEAD.size == 14 and "new Uint8Array(buffer, 14)" in script and "getUint8(13)" in script and struct.calcsize(">BI") == 5
    page = (PAGE / "index.html").read_text("utf-8")
    ids = set(re.findall(r'id="([\w-]+)"', page))
    assert set(re.findall(r'\$\("([\w-]+)"\)', script)) <= ids
    assert "http" not in re.sub(r"https?:\"|location\.\w+|http-equiv", "", script), "nothing is loaded from elsewhere"
    assert not re.search(r"innerHTML|insertAdjacentHTML|eval\(", script)


# Tailscale ------------------------------------------------------------------------------------------------


class _Cli:
    """A pretend `tailscale` program."""

    def __init__(self, monkeypatch, state="Running", domains=("pc.tail1.ts.net",), web=None, says="", code=0):
        self.calls, self.state, self.domains, self.web, self.says, self.code = [], state, domains, web or {}, says, code
        monkeypatch.setattr(tailscale, "find", lambda: "tailscale")
        monkeypatch.setattr(tailscale, "_run", self._run)

    def _run(self, *args, timeout=0):
        self.calls.append(args)

        class _Done:
            returncode, stdout, stderr = 0, "", ""

        if args[0] == "status":
            _Done.stdout = json.dumps({"BackendState": self.state, "CertDomains": list(self.domains), "Self": {"DNSName": "pc.tail1.ts.net."}})
        elif args[:2] == ("serve", "status"):
            _Done.stdout = json.dumps({"Web": {f"pc.tail1.ts.net:{p}": {"Handlers": {"/": {"Proxy": to}}} for p, to in self.web.items()}})
        else:
            _Done.returncode, _Done.stderr = self.code, self.says
        return _Done


def test_tailscale_shares_on_a_free_port_and_never_openly(monkeypatch):
    cli = _Cli(monkeypatch, web={443: "http://127.0.0.1:3000"})
    assert tailscale.serve(47821) == ("https://pc.tail1.ts.net:8443", 8443)
    assert ("serve", "--bg", "--https=8443", "http://127.0.0.1:47821") in cli.calls
    assert not any("funnel" in str(c) for c in cli.calls)
    source = Path(tailscale.__file__).read_text("utf-8")
    assert '"funnel"' not in source


def test_tailscale_reuses_and_removes_only_our_page(monkeypatch):
    cli = _Cli(monkeypatch, web={443: "http://127.0.0.1:3000", 8443: "http://127.0.0.1:47821"})
    assert tailscale.serve(47821)[1] == 8443 and not any("--bg" in c for c in cli.calls)
    tailscale.stop(47821)
    assert [c for c in cli.calls if c[-1] == "off"] == [("serve", "--https=8443", "off")]


@pytest.mark.parametrize(
    "setup, words, link",
    [
        ({"state": "NeedsLogin"}, "isn't connected", ""),
        ({"state": "Stopped"}, "isn't connected", ""),
        ({"says": "Serve is not enabled.\nTo enable, visit:\n  https://login.tailscale.com/f/serve?node=abc\n", "code": 1}, "needs your OK", "https://login.tailscale.com/f/serve?node=abc"),
        ({"says": "boom: no luck", "code": 1}, "boom: no luck", ""),
    ],
)  # fmt: skip
def test_tailscale_problems_say_what_to_do(monkeypatch, setup, words, link):
    _Cli(monkeypatch, **setup)
    with pytest.raises(tailscale.TailscaleError) as problem:
        tailscale.serve(1)
    assert words in str(problem.value) and problem.value.link == link


# In the app --------------------------------------------------------------------------------------------------


class _Net:
    problem = None

    @classmethod
    def serve(cls, port):
        if cls.problem:
            raise cls.problem
        return f"https://{HOST}", 443

    @staticmethod
    def stop(port): ...


@pytest.fixture
def phone(app, ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(_Net, "problem", None)
    ui.phone._network = _Net
    yield ui.phone
    ui.phone.close()


def test_it_is_off_until_switched_on(app, ui, phone):  # noqa: F811
    assert not phone.server.running and not ui.window.add_phone_btn.isEnabled() and not ui.settings.phone_touch
    ui.window.phone_switch.setChecked(True)
    _until(app, lambda: phone.address)
    assert phone.server.running and HOST in phone.server.hosts and ui.window.add_phone_btn.isEnabled()
    ui.window.add_phone_btn.click()
    assert not ui.window.phone_code_box.isHidden() and not ui.window.phone_code.pixmap().isNull()
    ui.window.phone_switch.setChecked(False)
    assert not phone.server.running and not phone.address and ui.window.phone_code_box.isHidden()
    assert ui.settings.phone_control is False


def test_a_tailscale_problem_is_shown_with_its_fix(app, ui, phone, monkeypatch):  # noqa: F811
    monkeypatch.setattr(_Net, "problem", tailscale.TailscaleError("Tailscale isn't on this PC yet.", tailscale.DOWNLOAD_PAGE))
    opened = []
    monkeypatch.setattr(phone_mod.webbrowser, "open", opened.append)
    ui.window.phone_switch.setChecked(True)
    _until(app, lambda: not ui.window.phone_link_btn.isHidden())
    assert ui.window.phone_link_btn.text() == "Get Tailscale" and not ui.window.add_phone_btn.isEnabled()
    ui.window.phone_link_btn.click()
    assert opened == [tailscale.DOWNLOAD_PAGE] and ui.window.phone_link_btn.text() == "Try again"
    monkeypatch.setattr(_Net, "problem", None)
    ui.window.phone_link_btn.click()
    _until(app, lambda: phone.address)
    assert ui.window.phone_link_btn.isHidden()


def test_pairing_is_asked_at_the_pc_and_not_on_phones(app, ui, phone):  # noqa: F811
    said = []
    phone._sig_pair.emit("Fold", "4821", said.append)
    _until(app, lambda: ui.island.confirming)
    assert "4821" in ui.island.confirm_text.text() and phone.server._facts["question"] is None
    phone._on_command("answer", {"id": 1, "yes": True}, "Other phone")
    assert ui.island.confirming, "another phone cannot let it in"
    ui.island.decide(True)
    assert said == [True]


def test_a_request_from_the_phone_runs_quietly(app, ui, phone, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(ui.engine, "submit_task", lambda text, remote=False, display=0, **more: asked.append((text, remote, display)))
    phone._on_command("ask", {"text": "tidy the desktop", "monitor": 2}, "Fold")
    phone._on_command("ask", {"text": "/clear-memory"}, "Fold")
    assert asked == [("tidy the desktop", True, 2)]
    assert "only work at the PC" in phone._chat[-1]["text"]


def test_a_permission_question_can_be_answered_on_the_phone(app, ui, phone):  # noqa: F811
    import asyncio

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        ui._remote = True
        ui.engine.spoken_request = "May I?"
        answer = asyncio.run_coroutine_threadsafe(ui.engine.cb.on_approval("press ctrl+w", "closes a tab"), loop)
        _until(app, lambda: phone.server._facts["question"])
        question = phone.server._facts["question"]
        assert question["text"] == "press ctrl+w" and question["reason"] == "Closes a tab"
        assert not ui.speaker.heard, "nobody is at the PC to hear it"
        phone._on_command("answer", {"id": question["id"] - 1, "yes": True}, "Fold")
        assert ui.island.confirming, "an answer to an older question does not count"
        phone._on_command("answer", {"id": question["id"], "yes": True}, "Fold")
        _until(app, answer.done)
        assert answer.result() is True and phone.server._facts["question"] is None
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(2)
        loop.close()


def test_the_phone_is_told_what_the_island_shows(app, ui, phone):  # noqa: F811
    act = ui._on_activity
    act("task", {"title": "Export the invoice"})
    act("plan", {"progress": (1, 2, "Export it"), "done": 0, "total": 2})
    act("step", {"text": "Clicking Export"})
    facts = phone.server._facts
    assert facts["running"] and facts["title"] == "Export the invoice" and facts["step"] == "1 of 2: Export it · Clicking Export"
    act("paused", {"who": "Fold"})
    assert facts["paused"] and "Fold has control" in facts["step"]
    act("resumed", {})
    act("end", {"ok": True, "text": "It is in your Documents.", "asks": False})
    assert not facts["running"] and [c["text"] for c in facts["chat"]] == ["Export the invoice", "It is in your Documents."]


def test_the_pc_shows_that_a_phone_is_there(app, ui, phone, monkeypatch):  # noqa: F811
    monkeypatch.setattr(type(phone.server), "watching", property(lambda self: ["Fold"]))
    phone.refresh()
    assert ui.island.rest_note.text() == "Phone watching" and not ui.island.rest_note.isHidden()
    monkeypatch.setattr(type(phone.server), "in_control", property(lambda self: "Fold"))
    phone.refresh()
    assert ui.island.rest_note.text() == "Phone in control" and ui.island.phone_tag.text() == "Phone in control"
    monkeypatch.undo()


def test_a_request_is_about_the_screen_on_the_phone(tmp_path, monkeypatch):
    """The PC may have something else in front on another monitor."""
    import skyhover.engine as engine_mod
    from test_job import _Model
    from test_regressions import _Run

    screens = [engine_mod.DisplayGeometry(n, 1920.0 * (n - 1), 0.0, 1920.0, 1080.0, 1.0, n == 1) for n in (1, 2)]
    monkeypatch.setattr(engine_mod, "list_displays", lambda: screens)
    monkeypatch.setattr(engine_mod, "top_window_on", lambda area, exclude: 4242 if area == (1920, 0, 1920, 1080) else 0)
    focused = []
    monkeypatch.setattr(engine_mod, "_focus_hwnd_windows", lambda hwnd: focused.append(hwnd) or True)
    monkeypatch.setattr(engine_mod, "resolve_provider", lambda *a, **k: _Model("move 1 1\ndone\n"))
    with _Run(tmp_path, ask_new_app="never") as run:
        run.engine.start()
        run.engine.submit_task("tidy this window up please", remote=True, display=2)
        run.wait()
        assert focused == [4242] and run.engine._display == 2
        run.finished.clear()
        run.submit("tidy this window up please")
        run.wait()
        assert focused == [4242] and run.engine._display == 0, "at the PC, the front window is the right one"


def test_the_phones_own_speech_service(app, ui, phone, monkeypatch, remote):  # noqa: F811
    with _live(remote, _pair(remote)) as ws:
        ws.send_json({"t": "ask", "text": "open clawed code", "spoken": True, "also": ["open cloud", 5, "a", "b", "c", "d"]})
        ws.send_json({"t": "ask", "text": "typed", "also": ["x"]})
        _until_true(lambda: len(remote.commands) == 2)
    assert remote.commands[0][1] == {"text": "open clawed code", "monitor": 1, "spoken": True, "also": ["open cloud", "5", "a", "b"]}
    assert remote.commands[1][1] == {"text": "typed", "monitor": 1}
    asked = []
    monkeypatch.setattr(ui.engine, "submit_task", lambda text, **how: asked.append((text, how["spoken"], list(how["also"]))))
    phone._on_command("ask", remote.commands[0][1], "Fold")
    assert asked == [("open clawed code", True, ["open cloud", "5", "a", "b"])]
