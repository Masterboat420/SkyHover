"""Fast, privacy-safe Windows UI Automation (UIA) foreground element extractor.

Walks the active non-SkyHover window with a tight wall-clock budget (~180 ms)
to extract clickable controls and map their centers into screenshot coordinates.
Never reads ValuePattern on password fields.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Sequence

from freefall.act.mapping import Mapping

GW_HWNDNEXT = 2
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080

# UIA ControlTypeId values for interactive elements
_CONTROL_TYPE_NAMES: dict[int, str] = {
    50000: "Button",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50007: "ListItem",
    50011: "MenuItem",
    50013: "RadioButton",
    50019: "TabItem",
    50024: "TreeItem",
    50030: "Document",
}


@dataclass
class UIAElement:
    role: str
    name: str
    cx: int
    cy: int
    is_password: bool = False


@dataclass
class UIASnapshot:
    hwnd: int = 0
    process_name: str = ""
    window_title: str = ""
    window_rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    elements: list[UIAElement] = field(default_factory=list)
    elapsed_ms: float = 0.0

    def format_prompt_block(self, max_chars: int = 2200) -> str:
        """Render a compact text representation suitable for fast LLM grounding."""
        if not self.hwnd and not self.elements:
            return ""
        l, t, r, b = self.window_rect
        header = f'Active window: {self.process_name or "unknown"} — "{self.window_title[:80]}" rect=({l},{t},{r},{b})'
        if not self.elements:
            return header + "\nClickable UI elements: (none exposed)"
        lines = [header, "Clickable UI elements (screenshot px):"]
        total = len(header) + len(lines[1]) + 2
        for el in self.elements:
            safe_name = el.name.replace("\r", " ").replace("\n", " ").strip()[:64]
            if el.is_password:
                safe_name = "[PASSWORD FIELD]"
            line = f'- [{el.role}] "{safe_name}" ({el.cx}, {el.cy})'
            if total + len(line) + 1 > max_chars:
                break
            lines.append(line)
            total += len(line) + 1
        return "\n".join(lines)


def _process_name_for_pid(pid: int) -> str:
    if pid <= 0 or sys.platform != "win32":
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _find_target_hwnd(exclude_hwnds: Sequence[int] = ()) -> int:
    if sys.platform != "win32":
        return 0
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    excluded = {int(h) for h in exclude_hwnds if h}
    own_pid = os.getpid()

    def _is_usable(hwnd: int) -> bool:
        if not hwnd or hwnd in excluded:
            return False
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return False
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == own_pid:
            return False
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if ex_style & WS_EX_TOOLWINDOW:
            return False
        length = user32.GetWindowTextLengthW(hwnd)
        return length > 0

    fg = int(user32.GetForegroundWindow() or 0)
    if _is_usable(fg):
        return fg
    cur = fg
    for _ in range(40):
        cur = int(user32.GetWindow(cur, GW_HWNDNEXT) or 0)
        if not cur:
            break
        if _is_usable(cur):
            return cur
    return 0


def format_elements(
    *,
    process_name: str,
    window_title: str,
    window_rect: tuple[int, int, int, int],
    raw_items: Sequence[tuple[str, str, int, int, bool]],
) -> UIASnapshot:
    """Pure helper (unit-testable off-Windows) converting tuples into a UIASnapshot."""
    elements = [
        UIAElement(role=role, name="[PASSWORD FIELD]" if is_pw else name, cx=cx, cy=cy, is_password=is_pw)
        for role, name, cx, cy, is_pw in raw_items
    ]
    return UIASnapshot(
        hwnd=1,
        process_name=process_name,
        window_title=window_title,
        window_rect=window_rect,
        elements=elements,
    )


def extract_foreground_uia(
    *,
    mapping: Mapping | None = None,
    exclude_hwnds: Sequence[int] = (),
    max_elements: int = 60,
    budget_ms: float = 180.0,
) -> UIASnapshot:
    """Extract interactive UIA controls from the active app window within budget_ms."""
    t0 = time.perf_counter()
    if sys.platform != "win32":
        return UIASnapshot()

    hwnd = _find_target_hwnd(exclude_hwnds)
    if not hwnd:
        return UIASnapshot(elapsed_ms=(time.perf_counter() - t0) * 1000.0)

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    title_buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, title_buf, 256)
    window_title = title_buf.value

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name = _process_name_for_pid(int(pid.value))

    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    win_rect = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))

    snapshot = UIASnapshot(hwnd=hwnd, process_name=proc_name, window_title=window_title, window_rect=win_rect)
    deadline = t0 + (budget_ms / 1000.0)

    com_inited = False
    try:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        com_inited = True

        if getattr(sys, "frozen", False):
            comtypes.client.gen_dir = None

        uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
        uia = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}",
            interface=uia_mod.IUIAutomation,
        )
        root = uia.ElementFromHandle(hwnd)
        if not root:
            return snapshot

        # Build OR condition over interactive ControlTypeIds
        conds = [
            uia.CreatePropertyCondition(30003, ct_id)  # UIA_ControlTypePropertyId
            for ct_id in _CONTROL_TYPE_NAMES
        ]
        or_cond = conds[0]
        for c in conds[1:]:
            or_cond = uia.CreateOrCondition(or_cond, c)

        # Prefer TreeScope_Descendants (4) with a cache request for speed
        cache = uia.CreateCacheRequest()
        for prop_id in (30003, 30005, 30011, 30001, 30019):
            # ControlType, Name, AutomationId, BoundingRectangle, IsPassword
            cache.AddProperty(prop_id)
        cache.TreeScope = 1  # Element

        found = root.FindAllBuildCache(4, or_cond, cache)
        count = found.Length if found else 0
        seen: set[tuple[str, str, int, int]] = set()

        for i in range(count):
            if time.perf_counter() >= deadline or len(snapshot.elements) >= max_elements:
                break
            try:
                el = found.GetElement(i)
                ct_id = int(el.CachedControlType)
                role = _CONTROL_TYPE_NAMES.get(ct_id, "")
                if not role:
                    continue
                is_pw = bool(el.CachedIsPassword)
                name = str(el.CachedName or "").strip()
                if not name and not is_pw:
                    name = str(el.CachedAutomationId or "").strip()
                if not name and not is_pw:
                    continue
                br = el.CachedBoundingRectangle
                w = int(br.right - br.left)
                h = int(br.bottom - br.top)
                if w <= 2 or h <= 2:
                    continue
                gx = br.left + w / 2.0
                gy = br.top + h / 2.0
                if mapping is not None:
                    shot = mapping.to_shot(gx, gy)
                    if shot is None:
                        continue
                    cx, cy = shot
                else:
                    cx, cy = int(gx), int(gy)
                key = (role, name[:32], cx // 4, cy // 4)
                if key in seen:
                    continue
                seen.add(key)
                snapshot.elements.append(
                    UIAElement(
                        role=role,
                        name="[PASSWORD FIELD]" if is_pw else name,
                        cx=cx,
                        cy=cy,
                        is_password=is_pw,
                    )
                )
            except Exception:
                continue
    except Exception:
        pass
    finally:
        if com_inited:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass
        snapshot.elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return snapshot
