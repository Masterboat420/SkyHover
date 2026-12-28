"""The phone page's server. Listens on this PC only; see tailscale.py for how a phone reaches it."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from starlette.applications import Starlette
from starlette.requests import HTTPConnection, Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from ..wording import closes_mic
from . import touch as touching
from .devices import Device, Devices, clean_name
from .screen import Monitor, Stream, monitors
from .sound import VOICE, SoundStream, package

LOCAL = "127.0.0.1"
PORT = 47821
COOKIE = "__Host-skyhover"
PAGE = Path(__file__).resolve().parent / "page"
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/player.js": ("player.js", "text/javascript; charset=utf-8"),
    "/recorder.js": ("recorder.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/icon.png": ("icon.png", "image/png"),
}
SAFE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; "
        "manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
MAX_PHONES = 3
MAX_WORDS = 4000
MAX_SOUND = 16000 * 2 * 60  # one minute
QUIET_S = 60.0  # an open microphone closes after this long without a word
ECHO_S = 0.4  # SkyHover's own voice can still be heard in the room for a moment
TOUCH_IDLE_S = 300.0  # control ends when the phone is put down
CONFIRM_WAIT_S = 60.0


class _Phone:
    """One open page."""

    def __init__(self, device: Device, loop: asyncio.AbstractEventLoop) -> None:
        self.device, self.loop = device, loop
        self.out: asyncio.Queue[bytes | dict | None] = asyncio.Queue(maxsize=400)
        self.stream: Stream | None = None
        self.playing: SoundStream | None = None  # the PC's sound, on this phone
        self.touch = touching.Touch()
        self.touching = False
        self.touched_at = 0.0
        self.sound: bytearray | None = None  # one request, sent as a whole
        self.ears: Any = None  # or an open microphone: requests end by themselves
        self.heard_at = 0.0  # when somebody last spoke into it
        self.speaks_until = 0.0  # SkyHover's voice plays on this phone
        self.saying = ""  # its words, if people may cut in

    def send(self, what: bytes | dict | None) -> None:
        """From any thread. A phone that cannot keep up is let go."""

        def _put() -> None:
            try:
                self.out.put_nowait(what)
            except asyncio.QueueFull:
                while not self.out.empty():
                    self.out.get_nowait()
                self.out.put_nowait(None)

        with contextlib.suppress(RuntimeError):  # the server is closing
            self.loop.call_soon_threadsafe(_put)


class PhoneServer:
    """`on_command(kind, data, phone name)` and `on_pair(name, number, answer)` are called on the
    server's thread; the app hands them to its own."""

    def __init__(
        self,
        devices: Devices,
        on_command: Callable[[str, dict, str], None],
        on_pair: Callable[[str, str, Callable[[bool], None]], None],
        on_change: Callable[[], None] = lambda: None,
        *,
        hear: Callable[[bytes], str] | None = None,
        ears: Callable[..., Any] | None = None,  # makes a listener with `feed`, `stop` and `muted`, see voice.Ears
        hidden_windows: Callable[[], list[tuple[int, int, int, int]]] = lambda: [],
        may_touch: Callable[[], bool] = lambda: False,
        stream: Callable[..., Stream] = Stream,
        sound: Callable[..., SoundStream] = SoundStream,
        find_monitors: Callable[[], list[Monitor]] = monitors,
        blocked: Callable[[], str] = touching.blocked_by_windows,
    ) -> None:
        self.devices = devices
        self._on_command, self._on_pair, self._on_change = on_command, on_pair, on_change
        self._hear, self._hidden, self._may_touch = hear, hidden_windows, may_touch
        self._make_ears = ears
        self._make_sound = sound
        self._make_stream, self._find_monitors, self._blocked = stream, find_monitors, blocked
        self.port = 0
        self.hosts: set[str] = set()  # the names this page is opened under
        self._phones: list[_Phone] = []
        self._facts: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: Any = None
        self._pairing = False
        self.app = Starlette(
            routes=[
                *(Route(path, self._file, methods=["GET"]) for path in FILES),
                Route("/me", self._me, methods=["GET"]),
                Route("/pair", self._pair, methods=["POST"]),
                Route("/forget", self._forget, methods=["POST"]),
                WebSocketRoute("/live", self._live),
            ]
        )

    # Running -----------------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> int:
        """Start listening on this PC. Returns the port."""
        if self.running:
            return self.port
        import uvicorn

        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
        try:
            sock.bind((LOCAL, PORT))
        except OSError:
            sock.bind((LOCAL, 0))
        self.port = sock.getsockname()[1]
        self.hosts |= {f"{LOCAL}:{self.port}", f"localhost:{self.port}"}
        for name in ("uvicorn", "uvicorn.error", "uvicorn.asgi"):
            logging.getLogger(name).setLevel(logging.CRITICAL)
        self._server = uvicorn.Server(
            uvicorn.Config(
                self.app, http="h11", ws="websockets-sansio", loop="asyncio", log_config=None, access_log=False, server_header=False, date_header=False, lifespan="off",
                ws_max_size=256 * 1024, ws_ping_interval=20, ws_ping_timeout=20, timeout_graceful_shutdown=1, proxy_headers=False,
            )
        )  # fmt: skip
        ready = threading.Event()

        def _run() -> None:
            async def _main() -> None:
                self._loop = asyncio.get_running_loop()
                # A phone that leaves without a goodbye is nothing to report
                self._loop.set_exception_handler(
                    lambda loop, info: None if isinstance(info.get("exception"), ConnectionError) else loop.default_exception_handler(info)
                )
                watch = asyncio.create_task(self._watch())
                ready.set()
                try:
                    await self._server.serve(sockets=[sock])
                finally:
                    watch.cancel()

            touching.keep_awake(True)
            try:
                asyncio.run(_main())
            finally:
                touching.keep_awake(False)

        self._thread = threading.Thread(target=_run, name="skyhover-phone", daemon=True)
        self._thread.start()
        ready.wait(5)
        return self.port

    def stop(self) -> None:
        for phone in self._list():
            phone.send(None)
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=4)
        self._thread = None
        self.devices.cancel_code()

    def _list(self) -> list[_Phone]:
        with self._lock:
            return list(self._phones)

    @property
    def watching(self) -> list[str]:
        """Names of phones that have the page open."""
        return [p.device.name for p in self._list()]

    @property
    def in_control(self) -> str:
        return next((p.device.name for p in self._list() if p.touching), "")

    def publish(self, **facts: Any) -> None:
        """What is going on, for every phone. From any thread."""
        with self._lock:
            changed = {k: v for k, v in facts.items() if k not in self._facts or self._facts[k] != v}
            self._facts.update(changed)
        if changed:
            for phone in self._list():
                phone.send({"t": "facts", **changed})

    @property
    def listening(self) -> bool:
        """Whether a phone plays sound, and so can speak for SkyHover."""
        return any(p.playing is not None and p.playing.on for p in self._list())

    def speak(self, samples: Any, rate: int, saying: str = "") -> None:
        """SkyHover's voice (float samples, one channel) on the phones that play sound. `saying`: its words, if people may cut in."""
        size, now = max(1, rate // 4), time.monotonic()
        for phone in self._list():
            if phone.playing is not None and phone.playing.on:
                phone.saying = saying
                phone.speaks_until = max(now, phone.speaks_until) + len(samples) / rate
        for start in range(0, len(samples), size):
            data = package(samples[start : start + size].reshape(-1, 1), rate, "sharp", VOICE)
            for phone in self._list():
                if phone.playing is not None and phone.playing.on:
                    phone.send(data)

    def hurry(self) -> None:
        for phone in self._list():
            if phone.stream:
                phone.stream.hurry()

    def remove(self, id: str) -> None:
        """Forget a phone and close its page now."""
        self.devices.remove(id)
        for phone in self._list():
            if phone.device.id == id:
                self._end_touch(phone)
                phone.send(None)
        self._on_change()

    def end_touch(self) -> None:
        for phone in self._list():
            self._end_touch(phone)

    async def _watch(self) -> None:
        """Once a second: is Windows in the way, and was a phone put down while in control?"""
        last = None
        while True:
            phones = self._list()
            touching.keep_awake(True, screen=any(p.stream is not None and p.stream.on for p in phones))
            if phones:
                blocked = await asyncio.to_thread(self._blocked)
                if blocked != last:
                    last = blocked
                    self.publish(blocked=blocked)
                for phone in phones:
                    if phone.touching and time.monotonic() - phone.touched_at > TOUCH_IDLE_S:
                        self._end_touch(phone)
                    if self.devices_gone(phone):
                        phone.send(None)
                    if phone.ears is not None and time.monotonic() - phone.heard_at > QUIET_S:
                        self._close_ears(phone, "quiet")
            await asyncio.sleep(1.0)

    def devices_gone(self, phone: _Phone) -> bool:
        return all(d.id != phone.device.id for d in self.devices.list())

    # Who is asking ------------------------------------------------------------------------------

    def _known_host(self, conn: HTTPConnection) -> bool:
        """Only under our own names, so that another web page cannot point a name at this server."""
        return conn.headers.get("host", "").lower() in self.hosts and "tailscale-funnel-request" not in conn.headers

    def _same_page(self, conn: HTTPConnection) -> bool:
        """The request was made by our own page, not by another site open on the phone."""
        origin = conn.headers.get("origin", "").lower()
        host = conn.headers.get("host", "").lower()
        local = host in (f"{LOCAL}:{self.port}", f"localhost:{self.port}")
        return origin == ("http://" if local else "https://") + host

    @staticmethod
    def _account(conn: HTTPConnection) -> str:
        """Who Tailscale says it is. It removes this header from what the phone itself sends."""
        return conn.headers.get("tailscale-user-login", "")

    def _device(self, conn: HTTPConnection) -> Device | None:
        return self.devices.check(conn.cookies.get(COOKIE, ""), self._account(conn))

    @staticmethod
    def _answer(data: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(data, status_code=status, headers=SAFE_HEADERS)

    # Pages ----------------------------------------------------------------------------------------

    async def _file(self, request: Request) -> Response:
        if not self._known_host(request):
            return Response(status_code=421)
        name, kind = FILES[request.url.path]
        return FileResponse(PAGE / name, media_type=kind, headers=SAFE_HEADERS)

    async def _me(self, request: Request) -> Response:
        if not self._known_host(request):
            return Response(status_code=421)
        device = self._device(request)
        return self._answer({"paired": device is not None, "name": device.name if device else ""})

    async def _pair(self, request: Request) -> Response:
        """The code from the PC's screen, then a yes on the PC."""
        if not self._known_host(request) or not self._same_page(request):
            return Response(status_code=403)
        try:
            body = await request.body()
            data = json.loads(body) if len(body) < 2000 else {}
        except ValueError:
            data = {}
        if not isinstance(data, dict) or self._pairing or not self.devices.use_code(data.get("code")):
            await asyncio.sleep(1.0)  # guessing takes for ever
            return self._answer({"error": "This code has run out or was already used. Make a new one on your PC."}, 403)
        self._pairing = True
        try:
            loop = asyncio.get_running_loop()
            answer: asyncio.Future[bool] = loop.create_future()

            def _reply(yes: bool) -> None:
                loop.call_soon_threadsafe(lambda: None if answer.done() else answer.set_result(yes))

            number = str(data.get("number") or "")[:4]
            self._on_pair(clean_name(data.get("name")), number if number.isdigit() else "", _reply)
            try:
                allowed = await asyncio.wait_for(answer, CONFIRM_WAIT_S)
            except asyncio.TimeoutError:
                allowed = False
        finally:
            self._pairing = False
        if not allowed:
            return self._answer({"error": "This phone wasn't allowed on your PC."}, 403)
        device, key = self.devices.add(data.get("name"), self._account(request))
        self._on_change()
        reply = self._answer({"paired": True, "name": device.name})
        reply.set_cookie(COOKIE, key, max_age=60 * 24 * 3600, path="/", secure=True, httponly=True, samesite="strict")
        return reply

    async def _forget(self, request: Request) -> Response:
        if not self._known_host(request) or not self._same_page(request):
            return Response(status_code=403)
        if device := self._device(request):
            self.remove(device.id)
        reply = self._answer({"paired": False})
        reply.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return reply

    # The open page ----------------------------------------------------------------------------------

    async def _live(self, ws: WebSocket) -> None:
        device = self._device(ws) if self._known_host(ws) and self._same_page(ws) else None
        if device is None:
            await ws.close(4401)
            return
        if len(self._list()) >= MAX_PHONES:
            await ws.close(4429)
            return
        await ws.accept()
        phone = _Phone(device, asyncio.get_running_loop())
        phone.stream = self._make_stream(
            phone.send, phone.send, find=self._find_monitors, cover=self._hidden, pointer=touching.Touch.position
        )
        phone.stream.start()
        phone.playing = self._make_sound(phone.send)
        phone.playing.start()
        with self._lock:
            self._phones.append(phone)
            facts = dict(self._facts)
        self._on_change()
        try:
            found = [{"id": m.id, "w": m.width, "h": m.height, "main": m.main} for m in await asyncio.to_thread(self._find_monitors)]
        except Exception:
            found = []
        phone.send({"t": "facts", **facts, "me": device.name, "monitors": found, "may_touch": self._may_touch(), "touching": False})
        writer = asyncio.create_task(self._write(ws, phone))
        reader = asyncio.create_task(self._read(ws, phone))
        try:
            await asyncio.wait({writer, reader}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (writer, reader):
                task.cancel()
            phone.stream.stop()
            phone.playing.stop()
            self._close_ears(phone)
            self._end_touch(phone, tell=False)
            with self._lock:
                self._phones.remove(phone)
            with contextlib.suppress(Exception):
                await ws.close()
            self._on_change()

    async def _write(self, ws: WebSocket, phone: _Phone) -> None:
        with contextlib.suppress(WebSocketDisconnect, RuntimeError, OSError):
            while (what := await phone.out.get()) is not None:
                if isinstance(what, bytes):
                    await ws.send_bytes(what)
                else:
                    await ws.send_text(json.dumps(what))

    async def _read(self, ws: WebSocket, phone: _Phone) -> None:
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    return
                if (sound := message.get("bytes")) is not None:
                    if phone.ears is not None:
                        self._listen(phone, sound)
                    elif phone.sound is not None and len(phone.sound) + len(sound) <= MAX_SOUND:
                        phone.sound += sound
                    continue
                try:
                    data = json.loads(message.get("text") or "")
                    if isinstance(data, dict):
                        await self._handle(phone, str(data.get("t")), data)
                except (ValueError, TypeError, KeyError, OverflowError):
                    continue  # not something our page sends

    async def _handle(self, phone: _Phone, kind: str, data: dict) -> None:
        name = phone.device.name
        if kind == "drawn":
            phone.stream.drawn(int(data["n"]))
        elif kind == "view":
            monitor = data.get("monitor")
            phone.stream.show(on=bool(data.get("on")), monitor=int(monitor) if monitor is not None else None, quality=data.get("quality"))
        elif kind in _TOUCHES:
            self._touch(phone, kind, data)
        elif kind == "control":
            self._begin_touch(phone) if data.get("on") else self._end_touch(phone)
        elif kind == "ask":
            if words := str(data.get("text") or "").strip()[:MAX_WORDS]:
                more: dict[str, Any] = {}
                if data.get("spoken") is True:  # by the phone's own speech service
                    also = data.get("also")
                    more = {"spoken": True, "also": [str(a)[:300] for a in also[:4]] if isinstance(also, list) else []}
                self._on_command("ask", {"text": words, "monitor": self._looking_at(phone), **more}, name)
        elif kind == "stop":
            self._on_command("stop", {}, name)
        elif kind == "resume":
            self._end_touch(phone)
            self._on_command("resume", {"text": str(data.get("text") or "")[:MAX_WORDS]}, name)
        elif kind == "answer":
            self._on_command("answer", {"id": int(data["id"]), "yes": data.get("yes") is True, "pick": int(data.get("pick", -1))}, name)
        elif kind == "unlist":
            self._on_command("unlist", {"id": int(data["id"])}, name)
        elif kind == "power":
            self._on_command("power", {"on": data.get("on") is True}, name)
        elif kind in ("go", "restart"):
            self._on_command(kind, {}, name)
        elif kind == "listen":
            phone.playing.show(data.get("on") is True, str(data.get("how")))
        elif kind == "sound":
            await self._sound(phone, str(data.get("do")))

    @staticmethod
    def _looking_at(phone: _Phone) -> int:
        """The monitor on the phone, which is what "this window" means there. 0 if none."""
        return phone.stream.monitor.id if phone.stream.monitor else 0

    # An open microphone: the phone only sends sound, and the PC finds out where a request ends

    def _open_ears(self, phone: _Phone) -> None:
        self._close_ears(phone)
        if self._make_ears is None:
            return
        phone.sound, phone.heard_at, phone.speaks_until = None, time.monotonic(), 0.0  # the page stops the voice
        name, last = phone.device.name, [""]

        def _partial(text: str) -> None:
            if text and text != last[0]:
                last[0] = text
                phone.send({"t": "hearing", "text": text[:300]})

        def _cut_in() -> None:
            phone.speaks_until = 0.0
            phone.send({"t": "hush"})
            self._on_command("hush", {}, name)

        def _done(text: str, more: bool = False, over: bool = False) -> None:
            last[0] = ""
            words = text.strip()[:MAX_WORDS]
            if not words:
                return
            phone.send({"t": "heard", "text": words})
            if closes_mic(words):
                self._close_ears(phone, "asked")
                return
            self._on_command("ask", {"text": words, "monitor": self._looking_at(phone), "spoken": True, "open": True} | ({"more": True} if more else {}) | ({"over": True} if over else {}), name)

        phone.ears = self._make_ears(
            on_transcript=_done, on_partial=_partial, on_pause=_partial, on_goes_on=lambda text: _done(text, True), on_cut_in=_cut_in, on_over=lambda text: _done(text, over=True)
        )
        phone.send({"t": "ears", "on": True})

    def _close_ears(self, phone: _Phone, why: str = "") -> None:
        ears, phone.ears = phone.ears, None
        if ears is not None:
            ears.stop()
            phone.send({"t": "ears", "on": False, "why": why})

    @staticmethod
    def _listen(phone: _Phone, sound: bytes) -> None:
        phone.ears.saying = phone.saying
        phone.ears.muted = time.monotonic() < phone.speaks_until + (ECHO_S if phone.speaks_until else 0)  # it must not answer itself
        _level, speaking = phone.ears.feed(np.frombuffer(sound[: min(len(sound), 64000) // 2 * 2], np.int16))
        if speaking or phone.ears.muted:
            phone.heard_at = time.monotonic()

    async def _sound(self, phone: _Phone, do: str) -> None:
        if do == "open":
            self._open_ears(phone)
            return
        if do == "close":
            self._close_ears(phone)
            return
        if do == "start":
            phone.sound = bytearray()
            return
        sound, phone.sound = phone.sound, None
        if do != "end" or not sound:
            return
        words = ""
        if self._hear is not None:
            with contextlib.suppress(Exception):
                words = (await asyncio.to_thread(self._hear, bytes(sound))).strip()
        phone.send({"t": "heard", "text": words})
        if words:
            self._on_command("ask", {"text": words[:MAX_WORDS], "monitor": self._looking_at(phone), "spoken": True}, phone.device.name)

    # Touching ------------------------------------------------------------------------------------------

    def _begin_touch(self, phone: _Phone) -> None:
        if not self._may_touch():
            phone.send({"t": "facts", "may_touch": False, "touching": False})
            return
        for other in self._list():
            if other is not phone:
                self._end_touch(other)
        phone.touching, phone.touched_at = True, time.monotonic()
        phone.send({"t": "facts", "touching": True, "may_touch": True})
        self._on_change()

    def _end_touch(self, phone: _Phone, *, tell: bool = True) -> None:
        phone.touch.release()
        if phone.touching:
            phone.touching = False
            if tell:
                phone.send({"t": "facts", "touching": False})
            self._on_change()

    def _touch(self, phone: _Phone, kind: str, data: dict) -> None:
        if not phone.touching:
            return
        if not self._may_touch():  # switched off on the PC in the meantime
            self._end_touch(phone)
            return
        monitor = phone.stream.monitor
        if monitor is None:
            return
        phone.touched_at = time.monotonic()
        self._on_command("touched", {}, phone.device.name)  # first: the job must pause before this lands
        hand, area = phone.touch, monitor.area
        if kind == "move":
            sent = hand.move_by(_number(data["dx"]), _number(data["dy"]), area)
        elif kind == "to":
            sent = hand.move_to(area[0] + _number(data["x"]) * area[2], area[1] + _number(data["y"]) * area[3], area)
        elif kind == "click":
            sent = hand.click(str(data.get("b", "left")), int(data.get("n", 1)))
        elif kind == "button":
            sent = hand.button(str(data.get("b", "left")), bool(data["down"]))
        elif kind == "wheel":
            sent = hand.wheel(_number(data.get("dx", 0)), _number(data.get("dy", 0)))
        elif kind == "text":
            sent = hand.text(str(data["s"]))
        else:
            mods = data.get("mods")
            sent = hand.key(str(data["k"]), mods if isinstance(mods, list) else [])
        if not sent:
            self.publish(blocked=self._blocked() or "locked")
        phone.stream.hurry()


_TOUCHES = frozenset({"move", "to", "click", "button", "wheel", "text", "key"})


def _number(value: Any) -> float:
    number = float(value)
    if not -100000 < number < 100000:  # also false for nan
        raise ValueError(value)
    return number
