"""
core/selection_reader.py — Захоплення виділеного тексту в будь-якій програмі Windows
без засмічення буфера обміну (UI Automation → Ctrl+C / Ctrl+Insert з резервною копією буфера)
та очищення тексту перед озвученням.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import re
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple
import uuid


SELECTION_COPY_EXTRA_INFO = 0x53564350  # 'SVCP'

_TERMINAL_EXES = frozenset({
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "windowsterminal.exe",
    "conhost.exe",
    "mintty.exe",
    "wt.exe",
    "alacritty.exe",
    "wezterm-gui.exe",
})

_URL_RE = re.compile(r"(?:https?://|ftp://|www\.)\S+", re.IGNORECASE)
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HSPACE_RE = re.compile(r"[ \t]+")

_CAPTURE_LOCK = threading.Lock()
_MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024

# Win32 / Clipboard / Input constants
_GMEM_MOVEABLE = 0x0002
_CF_TEXT = 1
_CF_OEMTEXT = 7
_CF_DIB = 8
_CF_UNICODETEXT = 13
_CF_HDROP = 15
_CF_LOCALE = 16
_CF_DIBV5 = 17
_SAFE_STANDARD_FORMATS = (
    _CF_UNICODETEXT,
    _CF_TEXT,
    _CF_OEMTEXT,
    _CF_LOCALE,
    _CF_HDROP,
    _CF_DIB,
    _CF_DIBV5,
)
_SAFE_NAMED_FORMATS = (
    "HTML Format",
    "Rich Text Format",
    "PNG",
    "text/html",
    "UniformResourceLocatorW",
    "Preferred DropEffect",
)

_INPUT_KEYBOARD = 1
_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002

_VK_C = 0x43
_VK_INSERT = 0x2D
_VK_LSHIFT = 0xA0
_VK_RSHIFT = 0xA1
_VK_LCONTROL = 0xA2
_VK_RCONTROL = 0xA3
_VK_LMENU = 0xA4
_VK_RMENU = 0xA5
_VK_LWIN = 0x5B
_VK_RWIN = 0x5C

_NON_CTRL_MOD_VKS = (_VK_LSHIFT, _VK_RSHIFT, _VK_LMENU, _VK_RMENU, _VK_LWIN, _VK_RWIN)
_RELEASE_BEFORE_COPY_VKS = (_VK_LSHIFT, _VK_RSHIFT, _VK_LMENU, _VK_RMENU, _VK_LWIN, _VK_RWIN, _VK_RCONTROL)

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_CLSCTX_INPROC_SERVER = 0x1
_COINIT_MULTITHREADED = 0x0
_RPC_E_CHANGED_MODE = 0x80010106
_UIA_TEXT_PATTERN_ID = 10014
_UIA_TEXT_PATTERN2_ID = 10024


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, raw: str) -> "_GUID":
        return cls.from_buffer_copy(uuid.UUID(raw).bytes_le)


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


_PROTOS_READY = False
_user32 = None
_kernel32 = None
_ole32 = None
_oleaut32 = None
_CLSID_CUIAutomation = None
_IID_IUIAutomation = None
_IID_IUIAutomationTextPattern = None
_SAFE_NAMED_FORMAT_IDS: Optional[Dict[int, str]] = None
_ANTI_HISTORY_FORMAT_IDS: Optional[Dict[str, int]] = None


def _ensure_win32_protos() -> bool:
    global _PROTOS_READY, _user32, _kernel32, _ole32, _oleaut32
    global _CLSID_CUIAutomation, _IID_IUIAutomation, _IID_IUIAutomationTextPattern
    if sys.platform != "win32":
        return False
    if _PROTOS_READY:
        return True
    try:
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        o32 = ctypes.windll.ole32
        oa32 = ctypes.windll.oleaut32

        k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.restype = wintypes.BOOL
        k32.GlobalSize.argtypes = [ctypes.c_void_p]
        k32.GlobalSize.restype = ctypes.c_size_t
        k32.GlobalFree.argtypes = [ctypes.c_void_p]
        k32.GlobalFree.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        u32.OpenClipboard.argtypes = [wintypes.HWND]
        u32.OpenClipboard.restype = wintypes.BOOL
        u32.CloseClipboard.argtypes = []
        u32.CloseClipboard.restype = wintypes.BOOL
        u32.EmptyClipboard.argtypes = []
        u32.EmptyClipboard.restype = wintypes.BOOL
        u32.GetClipboardData.argtypes = [wintypes.UINT]
        u32.GetClipboardData.restype = ctypes.c_void_p
        u32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        u32.SetClipboardData.restype = ctypes.c_void_p
        u32.EnumClipboardFormats.argtypes = [wintypes.UINT]
        u32.EnumClipboardFormats.restype = wintypes.UINT
        u32.GetClipboardFormatNameW.argtypes = [wintypes.UINT, wintypes.LPWSTR, ctypes.c_int]
        u32.GetClipboardFormatNameW.restype = ctypes.c_int
        u32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
        u32.RegisterClipboardFormatW.restype = wintypes.UINT
        u32.GetClipboardSequenceNumber.argtypes = []
        u32.GetClipboardSequenceNumber.restype = wintypes.DWORD
        u32.GetForegroundWindow.argtypes = []
        u32.GetForegroundWindow.restype = wintypes.HWND
        u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u32.GetWindowThreadProcessId.restype = wintypes.DWORD
        u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u32.GetAsyncKeyState.restype = wintypes.SHORT
        u32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        u32.SendInput.restype = wintypes.UINT

        o32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        o32.CoInitializeEx.restype = ctypes.c_long
        o32.CoUninitialize.argtypes = []
        o32.CoUninitialize.restype = None
        o32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_GUID),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        o32.CoCreateInstance.restype = ctypes.c_long

        oa32.SysFreeString.argtypes = [ctypes.c_void_p]
        oa32.SysFreeString.restype = None

        _user32 = u32
        _kernel32 = k32
        _ole32 = o32
        _oleaut32 = oa32
        _CLSID_CUIAutomation = _GUID.from_str("{FF48DBA4-60EF-4201-AA87-54103EEF594E}")
        _IID_IUIAutomation = _GUID.from_str("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")
        _IID_IUIAutomationTextPattern = _GUID.from_str("{32EBA289-3583-42C9-9C59-3B6D9A1E9B6A}")
        _PROTOS_READY = True
        return True
    except Exception:
        return False


def _com_method(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


def _com_release(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr is not None and ptr.value:
        try:
            _com_method(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass
        ptr.value = None


def clean_selection_text(text: str, *, strip_urls: bool = True, max_chars: int = 0) -> str:
    """Очищує виділений або скопійований текст перед передачею в TTS."""
    if not isinstance(text, str) or not text:
        return ""
    cleaned = _ZERO_WIDTH_RE.sub("", text)
    cleaned = _CONTROL_RE.sub("", cleaned)
    if strip_urls:
        cleaned = _URL_RE.sub("", cleaned)

    lines: List[str] = []
    for raw_line in cleaned.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = _HSPACE_RE.sub(" ", raw_line).strip()
        if line:
            lines.append(line)
    if not lines:
        return ""

    parts: List[str] = []
    for i, line in enumerate(lines):
        if i + 1 < len(lines):
            if line[-1] in ".!?…:;,-—":
                parts.append(line + " ")
            else:
                parts.append(line + ". ")
        else:
            parts.append(line)
    out = _HSPACE_RE.sub(" ", "".join(parts)).strip()
    if not out:
        return ""

    limit = max(0, int(max_chars or 0))
    if limit > 0 and len(out) > limit:
        window = out[:limit]
        min_split = int(limit * 0.7)
        cut_pos = -1
        for ch in (" ", "\t"):
            pos = window.rfind(ch)
            if pos >= min_split and pos > cut_pos:
                cut_pos = pos
        if cut_pos > 0:
            out = window[:cut_pos]
        else:
            out = window
        out = out.rstrip(" \t,;:-—")
    return out


def get_selected_text_uia() -> str:
    """Зчитує виділений текст через Windows UI Automation без торкання буфера обміну."""
    if not _ensure_win32_protos():
        return ""
    assert _ole32 is not None and _oleaut32 is not None
    assert _CLSID_CUIAutomation is not None and _IID_IUIAutomation is not None and _IID_IUIAutomationTextPattern is not None

    hr_init = int(_ole32.CoInitializeEx(None, _COINIT_MULTITHREADED))
    should_uninit = hr_init in (0, 1)
    if hr_init < 0 and (hr_init & 0xFFFFFFFF) != _RPC_E_CHANGED_MODE:
        return ""

    uia = ctypes.c_void_p()
    elem = ctypes.c_void_p()
    tp = ctypes.c_void_p()
    ranges = ctypes.c_void_p()
    try:
        hr = int(
            _ole32.CoCreateInstance(
                ctypes.byref(_CLSID_CUIAutomation),
                None,
                _CLSCTX_INPROC_SERVER,
                ctypes.byref(_IID_IUIAutomation),
                ctypes.byref(uia),
            )
        )
        if hr != 0 or not uia.value:
            return ""

        get_focused = _com_method(uia, 8, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
        hr = int(get_focused(uia, ctypes.byref(elem)))
        if hr != 0 or not elem.value:
            return ""

        get_pattern_as = _com_method(
            elem,
            14,
            ctypes.c_long,
            ctypes.c_int,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        for pattern_id in (_UIA_TEXT_PATTERN_ID, _UIA_TEXT_PATTERN2_ID):
            hr = int(
                get_pattern_as(
                    elem,
                    pattern_id,
                    ctypes.byref(_IID_IUIAutomationTextPattern),
                    ctypes.byref(tp),
                )
            )
            if hr == 0 and tp.value:
                break
            _com_release(tp)
        if not tp.value:
            return ""

        get_selection = _com_method(tp, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))
        hr = int(get_selection(tp, ctypes.byref(ranges)))
        if hr != 0 or not ranges.value:
            return ""

        get_length = _com_method(ranges, 3, ctypes.c_long, ctypes.POINTER(ctypes.c_int))
        length = ctypes.c_int(0)
        if int(get_length(ranges, ctypes.byref(length))) != 0 or length.value <= 0:
            return ""

        get_element = _com_method(ranges, 4, ctypes.c_long, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
        chunks: List[str] = []
        for idx in range(min(int(length.value), 32)):
            rng = ctypes.c_void_p()
            bstr = ctypes.c_void_p()
            try:
                if int(get_element(ranges, idx, ctypes.byref(rng))) != 0 or not rng.value:
                    continue
                get_text = _com_method(rng, 12, ctypes.c_long, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
                if int(get_text(rng, -1, ctypes.byref(bstr))) == 0 and bstr.value:
                    txt = ctypes.wstring_at(bstr.value)
                    if txt and txt.strip():
                        chunks.append(txt)
            finally:
                if bstr.value:
                    _oleaut32.SysFreeString(bstr)
                    bstr.value = None
                _com_release(rng)

        return "\n".join(chunks)
    except Exception:
        return ""
    finally:
        _com_release(ranges)
        _com_release(tp)
        _com_release(elem)
        _com_release(uia)
        if should_uninit:
            try:
                _ole32.CoUninitialize()
            except Exception:
                pass


def _open_clipboard_retry(attempts: int = 12, delay_sec: float = 0.01) -> bool:
    if not _ensure_win32_protos():
        return False
    assert _user32 is not None
    for i in range(max(1, attempts)):
        if _user32.OpenClipboard(None):
            return True
        if i + 1 < attempts:
            time.sleep(delay_sec)
    return False


def _get_safe_named_format_ids() -> Dict[int, str]:
    global _SAFE_NAMED_FORMAT_IDS
    if _SAFE_NAMED_FORMAT_IDS is not None:
        return _SAFE_NAMED_FORMAT_IDS
    mapping: Dict[int, str] = {}
    if _ensure_win32_protos():
        assert _user32 is not None
        for name in _SAFE_NAMED_FORMATS:
            fmt_id = int(_user32.RegisterClipboardFormatW(name))
            if fmt_id:
                mapping[fmt_id] = name
    _SAFE_NAMED_FORMAT_IDS = mapping
    return mapping


def _get_anti_history_format_ids() -> Dict[str, int]:
    global _ANTI_HISTORY_FORMAT_IDS
    if _ANTI_HISTORY_FORMAT_IDS is not None:
        return _ANTI_HISTORY_FORMAT_IDS
    mapping: Dict[str, int] = {}
    if _ensure_win32_protos():
        assert _user32 is not None
        for name in (
            "ExcludeClipboardContentFromMonitorProcessing",
            "CanIncludeInClipboardHistory",
            "CanUploadToCloudClipboard",
        ):
            fmt_id = int(_user32.RegisterClipboardFormatW(name))
            if fmt_id:
                mapping[name] = fmt_id
    _ANTI_HISTORY_FORMAT_IDS = mapping
    return mapping


def _read_hglobal_bytes(hmem: ctypes.c_void_p, max_bytes: int) -> Optional[bytes]:
    assert _kernel32 is not None
    size = int(_kernel32.GlobalSize(hmem))
    if size <= 0 or size > max_bytes:
        return None
    ptr = _kernel32.GlobalLock(hmem)
    if not ptr:
        return None
    try:
        return ctypes.string_at(ptr, size)
    finally:
        _kernel32.GlobalUnlock(hmem)


def snapshot_clipboard() -> List[Tuple[int, bytes]]:
    """Зберігає безпечні HGLOBAL-формати поточного буфера обміну для подальшого відновлення."""
    if not _open_clipboard_retry():
        return []
    assert _user32 is not None
    safe_ids = set(_SAFE_STANDARD_FORMATS) | set(_get_safe_named_format_ids().keys())
    snap: List[Tuple[int, bytes]] = []
    total_bytes = 0
    try:
        fmt = int(_user32.EnumClipboardFormats(0))
        while fmt:
            if fmt in safe_ids:
                hmem = _user32.GetClipboardData(fmt)
                if hmem:
                    raw = _read_hglobal_bytes(ctypes.c_void_p(hmem), _MAX_SNAPSHOT_BYTES - total_bytes)
                    if raw:
                        snap.append((fmt, raw))
                        total_bytes += len(raw)
                        if total_bytes >= _MAX_SNAPSHOT_BYTES:
                            break
            fmt = int(_user32.EnumClipboardFormats(fmt))
    except Exception:
        return snap
    finally:
        _user32.CloseClipboard()
    return snap


def read_clipboard_text() -> str:
    """Читає текстовий вміст буфера обміну (CF_UNICODETEXT або CF_TEXT)."""
    if not _open_clipboard_retry():
        return ""
    assert _user32 is not None and _kernel32 is not None
    try:
        hmem = _user32.GetClipboardData(_CF_UNICODETEXT)
        if hmem:
            h_ptr = ctypes.c_void_p(hmem)
            size = int(_kernel32.GlobalSize(h_ptr))
            if size >= 2:
                ptr = _kernel32.GlobalLock(h_ptr)
                if ptr:
                    try:
                        max_chars = size // 2
                        return ctypes.wstring_at(ptr, max_chars).split("\x00", 1)[0]
                    finally:
                        _kernel32.GlobalUnlock(h_ptr)
        hmem_ansi = _user32.GetClipboardData(_CF_TEXT)
        if hmem_ansi:
            h_ptr = ctypes.c_void_p(hmem_ansi)
            size = int(_kernel32.GlobalSize(h_ptr))
            if size >= 1:
                ptr = _kernel32.GlobalLock(h_ptr)
                if ptr:
                    try:
                        raw = ctypes.string_at(ptr, size).split(b"\x00", 1)[0]
                        return raw.decode("mbcs", errors="replace")
                    finally:
                        _kernel32.GlobalUnlock(h_ptr)
        return ""
    except Exception:
        return ""
    finally:
        _user32.CloseClipboard()


def _set_clipboard_bytes(fmt: int, raw: bytes) -> bool:
    assert _user32 is not None and _kernel32 is not None
    if not raw:
        return False
    hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
    if not hmem:
        return False
    h_ptr = ctypes.c_void_p(hmem)
    ptr = _kernel32.GlobalLock(h_ptr)
    if not ptr:
        _kernel32.GlobalFree(h_ptr)
        return False
    try:
        ctypes.memmove(ptr, raw, len(raw))
    finally:
        _kernel32.GlobalUnlock(h_ptr)
    res = _user32.SetClipboardData(int(fmt), h_ptr)
    if not res:
        _kernel32.GlobalFree(h_ptr)
        return False
    return True


def restore_clipboard(snapshot: List[Tuple[int, bytes]]) -> bool:
    """Відновлює буфер обміну зі знімка без засмічення історії буфера (Win+V)."""
    if not _open_clipboard_retry():
        return False
    assert _user32 is not None
    try:
        if not _user32.EmptyClipboard():
            return False
        if not snapshot:
            return True
        ok_any = False
        for fmt, raw in snapshot:
            if _set_clipboard_bytes(fmt, raw):
                ok_any = True
        if ok_any:
            anti_ids = _get_anti_history_format_ids()
            dword_one = ctypes.string_at(ctypes.byref(wintypes.DWORD(1)), ctypes.sizeof(wintypes.DWORD))
            dword_zero = ctypes.string_at(ctypes.byref(wintypes.DWORD(0)), ctypes.sizeof(wintypes.DWORD))
            if "ExcludeClipboardContentFromMonitorProcessing" in anti_ids:
                _set_clipboard_bytes(anti_ids["ExcludeClipboardContentFromMonitorProcessing"], dword_one)
            if "CanIncludeInClipboardHistory" in anti_ids:
                _set_clipboard_bytes(anti_ids["CanIncludeInClipboardHistory"], dword_zero)
            if "CanUploadToCloudClipboard" in anti_ids:
                _set_clipboard_bytes(anti_ids["CanUploadToCloudClipboard"], dword_zero)
        return ok_any
    except Exception:
        return False
    finally:
        _user32.CloseClipboard()


def get_foreground_exe_name() -> str:
    """Повертає ім'я виконуваного файлу активного вікна у нижньому регістрі."""
    if not _ensure_win32_protos():
        return ""
    assert _user32 is not None and _kernel32 is not None
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        hproc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(520)
            cch = wintypes.DWORD(len(buf))
            if _kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(cch)):
                return os.path.basename(buf.value).strip().lower()
        finally:
            _kernel32.CloseHandle(hproc)
    except Exception:
        pass
    return ""


def is_foreground_terminal(exe_name: Optional[str] = None) -> bool:
    """Перевіряє, чи активне вікно є терміналом (де Ctrl+C = SIGINT, а копіювання — Ctrl+Insert)."""
    name = (exe_name if exe_name is not None else get_foreground_exe_name()).strip().lower()
    return name in _TERMINAL_EXES


def _emit_key_events(events: List[Tuple[int, int]]) -> None:
    assert _user32 is not None
    if not events:
        return
    arr = (_INPUT * len(events))()
    for i, (vk, flags) in enumerate(events):
        arr[i].type = _INPUT_KEYBOARD
        arr[i].ki = _KEYBDINPUT(
            wVk=int(vk),
            wScan=0,
            dwFlags=int(flags),
            time=0,
            dwExtraInfo=SELECTION_COPY_EXTRA_INFO,
        )
    _user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT))


def _send_copy_shortcut(use_ctrl_insert: bool = False) -> None:
    if not _ensure_win32_protos():
        return
    assert _user32 is not None

    # Чекаємо до 220 мс, поки користувач відпустить Shift/Alt/Win із хоткея,
    # щоб Ctrl+Shift+X не перетворився на Ctrl+Shift+C (DevTools у браузері).
    deadline = time.monotonic() + 0.22
    while time.monotonic() < deadline:
        if not any(bool(_user32.GetAsyncKeyState(vk) & 0x8000) for vk in _NON_CTRL_MOD_VKS):
            break
        time.sleep(0.015)

    release_events: List[Tuple[int, int]] = []
    for vk in _RELEASE_BEFORE_COPY_VKS:
        if _user32.GetAsyncKeyState(vk) & 0x8000:
            release_events.append((vk, _KEYEVENTF_KEYUP))
    if release_events:
        _emit_key_events(release_events)

    lctrl_already_down = bool(_user32.GetAsyncKeyState(_VK_LCONTROL) & 0x8000)
    copy_events: List[Tuple[int, int]] = []
    if not lctrl_already_down:
        copy_events.append((_VK_LCONTROL, 0))
    if use_ctrl_insert:
        copy_events.append((_VK_INSERT, _KEYEVENTF_EXTENDEDKEY))
        copy_events.append((_VK_INSERT, _KEYEVENTF_EXTENDEDKEY | _KEYEVENTF_KEYUP))
    else:
        copy_events.append((_VK_C, 0))
        copy_events.append((_VK_C, _KEYEVENTF_KEYUP))
    if not lctrl_already_down:
        copy_events.append((_VK_LCONTROL, _KEYEVENTF_KEYUP))
    _emit_key_events(copy_events)


def capture_selected_or_clipboard_text(
    *,
    allow_clipboard_fallback: bool = True,
    wait_timeout_sec: float = 0.28,
) -> Tuple[str, str]:
    """
    Захоплює виділений текст в активній програмі (без втрати буфера обміну),
    або повертає текст із буфера обміну, якщо нічого не виділено.

    Повертає кортеж `(text, source)`, де `source` ∈ {"selection", "clipboard", ""}.
    """
    with _CAPTURE_LOCK:
        uia_text = get_selected_text_uia()
        if uia_text and uia_text.strip():
            return uia_text, "selection"

        if not _ensure_win32_protos():
            return "", ""
        assert _user32 is not None

        snapshot = snapshot_clipboard()
        prev_text = read_clipboard_text()
        seq_before = int(_user32.GetClipboardSequenceNumber())

        _send_copy_shortcut(use_ctrl_insert=is_foreground_terminal())

        seq_changed = False
        deadline = time.monotonic() + max(0.04, float(wait_timeout_sec))
        while time.monotonic() < deadline:
            if int(_user32.GetClipboardSequenceNumber()) != seq_before:
                seq_changed = True
                break
            time.sleep(0.015)

        if seq_changed:
            copied_text = ""
            try:
                copied_text = read_clipboard_text()
            finally:
                restore_clipboard(snapshot)
            if copied_text and copied_text.strip():
                return copied_text, "selection"

        if allow_clipboard_fallback and prev_text and prev_text.strip():
            return prev_text, "clipboard"
        return "", ""
