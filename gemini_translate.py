#!/usr/bin/env python3
"""Ctrl+C+C instant translate via Gemini API (Windows).

Select text, press Ctrl+C twice quickly: the clipboard text is sent to
Gemini and the translation appears in a small topmost popup.
Japanese -> English, anything else -> Japanese.

Ctrl+Alt+O starts PCOT-style OCR translation: drag a rectangle over
text that cannot be copied (e.g. game screens); the captured region is
sent to Gemini, which reads and translates it.
"""
import base64
import json
import os
import queue
import socket
import struct
import sys
import threading
import traceback
import time
import tkinter as tk
import urllib.error
import urllib.request
import zlib

from pynput import keyboard, mouse
import pyperclip

# Dark theme palette
BG = "#1e1e1e"
PANEL = "#252526"
FG = "#e6e6e6"
MUTED = "#9d9d9d"
BORDER = "#3f3f46"
BUTTON_BG = "#333333"
BUTTON_ACTIVE = "#454545"
ACCENT = "#8ab4f8"

def _load_api_key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        return key
    # For auto-start: keep the key in api_key.txt next to this script.
    # The first non-empty, non-comment line is used.
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "api_key.txt")
    try:
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except OSError:
        pass
    return ""


API_KEY = _load_api_key()
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
DOUBLE_PRESS_SECONDS = 0.6
HOTKEY = os.environ.get("GEMINI_TRANSLATE_HOTKEY", "ctrl-c").lower()
SELECTION_ICON = os.environ.get("GEMINI_TRANSLATE_SELECTION_ICON", "1") != "0"
# Hook-free mode: no global keyboard/mouse hooks at all. Hotkeys come from
# RegisterHotKey and Ctrl+C+C is detected via clipboard-update messages,
# so the process never observes other input (much less keylogger-like).
NO_HOOKS = os.environ.get("GEMINI_TRANSLATE_NO_HOOKS", "0") == "1"


def _log_crash(exc_type, exc, tb):
    """Append uncaught exceptions to gemini_translate.log next to the script."""
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gemini_translate.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
            traceback.print_exception(exc_type, exc, tb, file=f)
            f.write("\n")
    except Exception:
        pass


sys.excepthook = _log_crash
threading.excepthook = lambda args: _log_crash(args.exc_type, args.exc_value, args.exc_traceback)

_ctrl_down = False
_alt_down = False
_shift_down = False
_last_ctrl_c = 0.0
_stop = threading.Event()
_suppress_clipboard_until = 0.0  # ignore clipboard updates we caused


def translate(text):
    prompt = (
        "Translate the following text into Japanese if it is not Japanese, "
        "otherwise into English. Output only the translation.\n\n" + text
    )
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode()
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": API_KEY},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason", "")
        raise RuntimeError(f"翻訳結果が返りませんでした。{reason}".strip())
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts).strip()
    if not text:
        raise RuntimeError("翻訳結果が空でした。")
    return text


def _gemini_text(parts):
    body = json.dumps({"contents": [{"parts": parts}]}).encode()
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": API_KEY},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason", "")
        raise RuntimeError(f"結果が返りませんでした。{reason}".strip())
    out = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in out).strip()
    if not text:
        raise RuntimeError("結果が空でした。")
    return text


def translate_image(png_bytes):
    """OCR + translate a captured screen region (PCOT-style)."""
    prompt = (
        "Read all text in this image exactly as written, then translate it "
        "into Japanese if it is not Japanese, otherwise into English. "
        "Keep line breaks. Output in this exact format:\n"
        "【原文】\n<the text as read>\n\n【訳文】\n<the translation>\n"
        "If there is no readable text, output only: 文字が読み取れませんでした。"
    )
    return _gemini_text([
        {"text": prompt},
        {"inline_data": {
            "mime_type": "image/png",
            "data": base64.b64encode(png_bytes).decode(),
        }},
    ])


def _encode_png(width, height, bgra):
    """Encode 32bpp BGRA pixels (top-down) as PNG bytes, no dependencies."""
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # filter: none
        row = bgra[y * stride:(y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3] = row[2::4]
        rgb[1::3] = row[1::4]
        rgb[2::3] = row[0::4]
        raw += rgb

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + chunk(b"IEND", b""))


def capture_region_png(x, y, width, height):
    """Capture a screen rectangle via GDI BitBlt; returns PNG bytes."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    screen_dc = user32.GetDC(None)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
    old = gdi32.SelectObject(mem_dc, bitmap)
    try:
        SRCCOPY = 0x00CC0020
        if not gdi32.BitBlt(mem_dc, 0, 0, width, height,
                            screen_dc, x, y, SRCCOPY):
            raise RuntimeError("画面の取り込みに失敗しました。")
        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = width
        header.biHeight = -height  # top-down
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0  # BI_RGB
        buf = ctypes.create_string_buffer(width * height * 4)
        if not gdi32.GetDIBits(mem_dc, bitmap, 0, height, buf,
                               ctypes.byref(header), 0):
            raise RuntimeError("画面の取り込みに失敗しました。")
        return _encode_png(width, height, buf.raw)
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)




def _hide_from_taskbar(win):
    """Tool-window style: no taskbar button (resident, but invisible)."""
    try:
        import ctypes

        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        style = ctypes.windll.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongPtrW(
            hwnd, GWL_EXSTYLE,
            (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
    except Exception:
        pass


def _dark_title_bar(root):
    """Ask Windows to draw the title bar dark (best effort)."""
    try:
        import ctypes

        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        value = ctypes.c_int(1)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Windows 10 2004+ / 11)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        pass



def _clamp_to_virtual_screen(win, px, py, width, height, dx=12, dy=12):
    """Place a window near the pointer, clamped to the work area of the
    monitor under the pointer so it never hides under the taskbar."""
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.windll.user32
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        monitor = user32.MonitorFromPoint(
            wintypes.POINT(int(px), int(py)), 2)  # MONITOR_DEFAULTTONEAREST
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            raise OSError("GetMonitorInfoW failed")
        work = info.rcWork
        vx, vy = work.left, work.top
        vw, vh = work.right - work.left, work.bottom - work.top
    except Exception:
        vx, vy = 0, 0
        vw, vh = win.winfo_screenwidth(), win.winfo_screenheight()
    x = min(px + dx, vx + vw - width - 4)
    y = min(py + dy, vy + vh - height - 4)
    return max(vx + 4, x), max(vy + 4, y)


def _fit_popup():
    """Grow/shrink popup height to fit the text; no scrollbar.
    Width stays 520 (the base shape); only height follows line count."""
    if _popup is None or _text_box is None:
        return
    try:
        _popup.update_idletasks()
        counted = _text_box.count("1.0", "end-1c", "displaylines")
        lines = counted[0] if counted else 1
        lines = max(2, min(lines, 40))
        _text_box.configure(height=lines)
        _popup.update_idletasks()
        width = 520
        height = max(300, _popup.winfo_reqheight())  # base shape; only grows
        try:
            import ctypes
            from ctypes import wintypes

            work = wintypes.RECT()
            # SPI_GETWORKAREA: primary monitor area excluding the taskbar
            if ctypes.windll.user32.SystemParametersInfoW(
                    0x0030, 0, ctypes.byref(work), 0):
                height = min(height, max(300, work.bottom - work.top - 8))
        except Exception:
            pass
        x = _popup.winfo_rootx()
        y = _popup.winfo_rooty()
        x, y = _clamp_to_virtual_screen(_popup, x - 12, y - 12, width, height)
        _popup.geometry(f"{width}x{height}{x:+d}{y:+d}")
        _bounds[:] = [x, y, x + width, y + height]
    except tk.TclError:
        pass


# --- Popup UI (single Tk root on the main thread) -------------------------
# Creating a fresh Tk interpreter per popup in worker threads made Windows
# show the busy (hourglass) cursor on consecutive translations. Instead the
# main thread owns one hidden root; hotkey/translation threads talk to it
# through a queue, and each popup is a Toplevel of that root.

_ui_queue = queue.Queue()
_popup = None          # current Toplevel or None
_text_box = None
_closed = threading.Event()
_mouse_listener = None
_esc_listener = None
_bounds = [0, 0, 0, 0]
_opened_at = 0.0
_generation = 0        # ignore results from superseded requests
_icon = None           # selection icon Toplevel or None
_icon_bounds = None
_selection_hwnd = None


def request_popup(text):
    _ui_queue.put(("show", text))


def _popup_from_clipboard(delay=0.0):
    def worker():
        if delay:
            time.sleep(delay)
        try:
            text = pyperclip.paste().strip()
        except Exception:
            text = ""
        if text:
            request_popup(text)

    threading.Thread(target=worker, daemon=True).start()


def _close_popup():
    global _popup, _text_box, _mouse_listener, _esc_listener
    for listener in (_mouse_listener, _esc_listener):
        if listener is not None:
            listener.stop()
    _mouse_listener = None
    _esc_listener = None
    if _popup is not None:
        try:
            _popup.destroy()
        except tk.TclError:
            pass
    _popup = None
    _text_box = None


def _start_translation(original):
    global _generation
    _generation += 1
    generation = _generation
    if _text_box is not None:
        _text_box.delete("1.0", "end")
        _text_box.insert("1.0", "翻訳中…")
        _fit_popup()

    def worker():
        try:
            result = translate(original)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                payload = json.loads(e.read().decode("utf-8", "replace"))
                error = payload.get("error", {})
                detail = error.get("message") or error.get("status") or ""
            except Exception:
                pass
            result = f"翻訳に失敗しました（HTTP {e.code}、モデル: {MODEL}）。"
            if detail:
                result += f"\n{detail}"
            result += "\n無料枠の制限、APIキー、モデル名を確認してください。"
        except Exception as e:  # network error, unexpected response, ...
            result = f"翻訳に失敗しました。\n{e}"
        _ui_queue.put(("result", generation, result))

    threading.Thread(target=worker, daemon=True).start()


def _start_ocr_translation(png_bytes):
    global _generation
    _generation += 1
    generation = _generation
    if _text_box is not None:
        _text_box.delete("1.0", "end")
        _text_box.insert("1.0", "読み取り・翻訳中…")
        _fit_popup()

    def worker():
        try:
            result = translate_image(png_bytes)
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                payload = json.loads(e.read().decode("utf-8", "replace"))
                error = payload.get("error", {})
                detail = error.get("message") or error.get("status") or ""
            except Exception:
                pass
            result = f"OCR翻訳に失敗しました（HTTP {e.code}、モデル: {MODEL}）。"
            if detail:
                result += f"\n{detail}"
            result += "\n無料枠の制限、APIキー、モデル名を確認してください。"
        except Exception as e:
            result = f"OCR翻訳に失敗しました。\n{e}"
        _ui_queue.put(("result", generation, result))

    threading.Thread(target=worker, daemon=True).start()


_overlay = None


def _create_ocr_overlay(root):
    """PCOT-style region picker: drag a rectangle, Esc/right-click cancels."""
    global _overlay
    if _overlay is not None:
        return
    _hide_icon()
    try:
        import ctypes

        user32 = ctypes.windll.user32
        vx = user32.GetSystemMetrics(76)
        vy = user32.GetSystemMetrics(77)
        vw = user32.GetSystemMetrics(78)
        vh = user32.GetSystemMetrics(79)
    except Exception:
        vx, vy = 0, 0
        vw, vh = root.winfo_screenwidth(), root.winfo_screenheight()
    win = tk.Toplevel(root)
    _overlay = win
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.attributes("-alpha", 0.25)
    win.configure(bg="#000000", cursor="crosshair")
    win.geometry(f"{vw}x{vh}{vx:+d}{vy:+d}")
    _hide_from_taskbar(win)
    canvas = tk.Canvas(win, bg="#000000", highlightthickness=0, cursor="crosshair")
    canvas.pack(fill="both", expand=True)
    state = {"x0": None, "y0": None, "rect": None}

    def close():
        global _overlay
        _overlay = None
        try:
            win.destroy()
        except tk.TclError:
            pass

    def on_press(event):
        state["x0"], state["y0"] = event.x, event.y
        if state["rect"] is not None:
            canvas.delete(state["rect"])
        state["rect"] = canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline=ACCENT, width=2)

    def on_drag(event):
        if state["rect"] is not None:
            canvas.coords(state["rect"], state["x0"], state["y0"],
                          event.x, event.y)

    def on_release(event):
        if state["x0"] is None:
            close()
            return
        x0, x1 = sorted((state["x0"], event.x))
        y0, y1 = sorted((state["y0"], event.y))
        close()
        if x1 - x0 < 10 or y1 - y0 < 10:
            return  # too small: treat as cancel

        def capture():
            try:
                png = capture_region_png(vx + x0, vy + y0, x1 - x0, y1 - y0)
            except Exception as e:
                _log_crash(type(e), e, e.__traceback__)
                png = None
            if png:
                _ui_queue.put(("ocr", png))

        # Let the overlay disappear before capturing.
        root.after(120, capture)

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)
    canvas.bind("<ButtonPress-3>", lambda _e: close())
    win.bind("<Escape>", lambda _e: close())
    try:
        win.lift()
        win.focus_force()
    except tk.TclError:
        pass


def _create_popup(root, original):
    """Dark popup near the pointer; outside click / Esc dismisses it."""
    global _popup, _text_box, _mouse_listener, _esc_listener, _opened_at
    _closed.clear()
    _opened_at = time.time()
    win = tk.Toplevel(root)
    _popup = win
    win.title("Gemini翻訳")
    win.attributes("-topmost", True)
    win.configure(bg=BG, cursor="arrow")
    width, height = 520, 300
    px, py = win.winfo_pointerx(), win.winfo_pointery()
    x, y = _clamp_to_virtual_screen(win, px, py, width, height)
    win.geometry(f"{width}x{height}{x:+d}{y:+d}")
    _dark_title_bar(win)
    _hide_from_taskbar(win)
    _bounds[:] = [x, y, x + width, y + height]

    text_box = tk.Text(
        win,
        wrap="word",
        font=("Yu Gothic UI", 11),
        bg=PANEL,
        fg=FG,
        insertbackground=FG,
        selectbackground="#264f78",
        selectforeground="#ffffff",
        relief="flat",
        borderwidth=0,
        highlightthickness=1,
        highlightbackground=BORDER,
        highlightcolor=BORDER,
        padx=8,
        pady=8,
        cursor="arrow",
    )
    _text_box = text_box

    copy_button = None

    def copy_result():
        global _suppress_clipboard_until
        text = text_box.get("1.0", "end").strip()
        if not text or text == "翻訳中…":
            return
        _suppress_clipboard_until = time.time() + 1.0
        pyperclip.copy(text)
        if copy_button is not None:
            copy_button.configure(text="コピーしました")
            def restore_label():
                try:
                    copy_button.configure(text="訳文をコピー")
                except tk.TclError:
                    pass

            win.after(1200, restore_label)

    buttons = tk.Frame(win, bg=BG)
    buttons.pack(side="bottom", fill="x", padx=8, pady=(0, 8))
    text_box.pack(fill="both", expand=True, padx=8, pady=8)
    button_style = dict(
        bg=BUTTON_BG,
        fg=FG,
        activebackground=BUTTON_ACTIVE,
        activeforeground=FG,
        relief="flat",
        borderwidth=0,
        padx=10,
        pady=4,
        font=("Yu Gothic UI", 10),
        cursor="hand2",
    )
    copy_button = tk.Button(buttons, text="訳文をコピー", command=copy_result, **button_style)
    copy_button.pack(side="left")
    tk.Button(buttons, text="閉じる (Esc)", command=_close_popup, **button_style).pack(side="right")
    win.bind("<Escape>", lambda _e: _close_popup())
    win.protocol("WM_DELETE_WINDOW", _close_popup)

    def check_focus():
        try:
            focused = win.focus_get()
        except tk.TclError:
            return
        if focused is None or not str(focused).startswith(str(win)):
            _close_popup()

    win.bind("<FocusOut>", lambda _e: win.after(150, check_focus))

    def refresh_bounds(_event=None):
        _bounds[0] = win.winfo_rootx()
        _bounds[1] = win.winfo_rooty()
        _bounds[2] = _bounds[0] + win.winfo_width()
        _bounds[3] = _bounds[1] + win.winfo_height()

    win.bind("<Configure>", refresh_bounds)
    win.after(50, refresh_bounds)

    def on_click(cx, cy, _button, pressed):
        if not pressed or _closed.is_set():
            return
        if time.time() - _opened_at < 0.3:
            return
        # Top margin covers the title bar so dragging it does not close.
        if not (_bounds[0] - 4 <= cx <= _bounds[2] + 4 and _bounds[1] - 40 <= cy <= _bounds[3] + 4):
            _closed.set()

    if not NO_HOOKS:
        _mouse_listener = mouse.Listener(on_click=on_click)
        _mouse_listener.start()

        def on_esc(key):
            if key == keyboard.Key.esc:
                _closed.set()

        _esc_listener = keyboard.Listener(on_press=on_esc)
        _esc_listener.start()
    # In hook-free mode the popup closes via FocusOut / Esc binding /
    # close button only; no global input is observed. Tk focus alone does
    # not notice other apps taking the foreground, so poll that instead.
    if NO_HOOKS:
        def watch_foreground():
            if _closed.is_set() or _popup is not win:
                return
            try:
                import ctypes

                user32 = ctypes.windll.user32
                foreground = user32.GetForegroundWindow()
                own = {win.winfo_id(),
                       user32.GetParent(win.winfo_id())}
                if foreground and foreground not in own and \
                        time.time() - _opened_at > 1.0:
                    _close_popup()
                    return
            except Exception:
                pass
            win.after(300, watch_foreground)

        win.after(300, watch_foreground)

    try:
        win.lift()
        win.focus_force()
        text_box.focus_set()
    except tk.TclError:
        pass

    if original is not None:
        _start_translation(original)



def _hide_icon():
    global _icon, _icon_bounds
    if _icon is not None:
        try:
            _icon.destroy()
        except tk.TclError:
            pass
    _icon = None
    _icon_bounds = None


def _capture_selection_and_translate():
    """Copy the current selection with a synthetic Ctrl+C and translate it.

    Runs in a worker thread after the icon is hidden. Focus is explicitly
    returned to the window that held the selection, because destroying
    the icon does not reliably restore it. Previous clipboard is restored.
    """
    global _last_ctrl_c
    try:
        import ctypes

        if _selection_hwnd:
            ctypes.windll.user32.SetForegroundWindow(_selection_hwnd)
    except Exception:
        pass
    time.sleep(0.05)
    try:
        previous = pyperclip.paste()
    except Exception:
        previous = ""
    text = ""
    for _attempt in range(2):
        try:
            pyperclip.copy("")  # sentinel: tells us whether the copy worked
        except Exception:
            pass
        controller = keyboard.Controller()
        with controller.pressed(keyboard.Key.ctrl):
            controller.press("c")
            controller.release("c")
        _last_ctrl_c = 0.0  # synthetic Ctrl+C must not pair with a real one
        # Poll the clipboard instead of a fixed wait: usually ready in
        # a few tens of milliseconds.
        deadline = time.time() + 0.6
        while time.time() < deadline:
            try:
                text = pyperclip.paste().strip()
            except Exception:
                text = ""
            if text:
                break
            time.sleep(0.03)
        if text:
            break
    try:
        pyperclip.copy(previous)
    except Exception:
        pass
    if text:
        request_popup(text)
    else:
        try:
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gemini_translate.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " selection capture failed\n")
        except Exception:
            pass


def _create_icon(root, px, py):
    """Small DeepL-like button shown after text is selected by dragging."""
    global _icon, _icon_bounds, _selection_hwnd
    _hide_icon()
    try:
        import ctypes

        _selection_hwnd = ctypes.windll.user32.GetForegroundWindow()
    except Exception:
        _selection_hwnd = None
    if _popup is not None:
        return
    win = tk.Toplevel(root)
    _icon = win
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.configure(bg=BORDER)
    width, height = 76, 30
    x, y = _clamp_to_virtual_screen(win, px, py, width, height, dx=10, dy=14)
    win.geometry(f"{width}x{height}{x:+d}{y:+d}")
    _icon_bounds = [x, y, x + width, y + height]
    # Non-activating window: clicking the button must not steal focus
    # from the app holding the selection, or the copy will miss.
    try:
        import ctypes

        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        GWL_EXSTYLE = -20
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        style = ctypes.windll.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongPtrW(
            hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        )
    except Exception:
        pass

    def on_icon_click():
        _hide_icon()
        threading.Thread(target=_capture_selection_and_translate, daemon=True).start()

    tk.Button(
        win,
        text="G 翻訳",
        command=on_icon_click,
        bg=PANEL,
        fg=FG,
        activebackground=BUTTON_ACTIVE,
        activeforeground=FG,
        relief="flat",
        borderwidth=0,
        font=("Yu Gothic UI", 10, "bold"),
        cursor="hand2",
    ).pack(fill="both", expand=True, padx=1, pady=1)
    win.after(3500, lambda: _hide_icon() if _icon is win else None)


# Global mouse watcher for selection gestures (drag / double-click).
_SHELL_CLASSES = {
    "Shell_TrayWnd",            # taskbar (primary)
    "Shell_SecondaryTrayWnd",   # taskbar (other monitors)
    "Progman",                  # desktop
    "WorkerW",                  # desktop / wallpaper host
    "SHELLDLL_DefView",         # desktop icon view
    "SysListView32",            # desktop icons / Explorer list
    "#32768",                   # popup menu
    "NotifyIconOverflowWindow", # system tray overflow
    "TopLevelWindowForOverflowXamlIsland",
}


def _window_class_at(cx, cy):
    """Class name of the top-level window under the point, or ''."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.WindowFromPoint(wintypes.POINT(cx, cy))
        if not hwnd:
            return ""
        root = user32.GetAncestor(hwnd, 2)  # GA_ROOT
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(root or hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def _is_text_cursor():
    """True when the pointer is the I-beam shown over selectable text."""
    try:
        import ctypes
        from ctypes import wintypes

        class CURSORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE),
                ("ptScreenPos", wintypes.POINT),
            ]

        user32 = ctypes.windll.user32
        info = CURSORINFO()
        info.cbSize = ctypes.sizeof(CURSORINFO)
        if not user32.GetCursorInfo(ctypes.byref(info)):
            return False
        ibeam = user32.LoadCursorW(None, 32513)  # IDC_IBEAM
        return bool(info.hCursor) and info.hCursor == ibeam
    except Exception:
        return False


_TEXT_APPS = {
    # Editors whose text cursor is not the standard I-beam handle.
    "notepad++.exe",
    "code.exe",
    "sublime_text.exe",
    "notepad.exe",
    "wordpad.exe",
    "winword.exe",
    "excel.exe",
    "powerpnt.exe",
    "windowsterminal.exe",
    "powershell.exe",
    "pwsh.exe",
    "cmd.exe",
}


def _foreground_process_name():
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(
                handle, 0, buf, ctypes.byref(size)
            ):
                return os.path.basename(buf.value).lower()
            return ""
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


# --- Excluded apps (settings GUI: Ctrl+Shift+,) ---------------------------
# While an excluded app is in front (or running at all, if so configured),
# translation triggers do nothing. Exit and settings hotkeys always work.

_SETTINGS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "settings.json")


def _load_settings():
    try:
        with open(_SETTINGS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return {
            "excluded_processes": sorted({
                str(p).strip().lower()
                for p in data.get("excluded_processes", []) if str(p).strip()
            }),
            "exclude_while_running": bool(data.get("exclude_while_running")),
        }
    except Exception:
        return {"excluded_processes": [], "exclude_while_running": False}


_settings = _load_settings()


def _save_settings():
    with open(_SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(_settings, f, ensure_ascii=False, indent=2)


def _running_process_names():
    """Unique lowercase exe names of running processes (Toolhelp snapshot)."""
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260),
            ]

        kernel32 = ctypes.windll.kernel32
        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
        if snapshot == -1:
            return []
        names = set()
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            if kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
                while True:
                    if entry.szExeFile:
                        names.add(entry.szExeFile.lower())
                    if not kernel32.Process32NextW(snapshot, ctypes.byref(entry)):
                        break
        finally:
            kernel32.CloseHandle(snapshot)
        return sorted(names)
    except Exception:
        return []


_running_cache = (0.0, [])


def _is_excluded():
    global _running_cache
    excluded = _settings["excluded_processes"]
    if not excluded:
        return False
    if _foreground_process_name() in excluded:
        return True
    if _settings["exclude_while_running"]:
        now = time.time()
        if now - _running_cache[0] > 2.0:
            _running_cache = (now, _running_process_names())
        return bool(set(excluded) & set(_running_cache[1]))
    return False


_settings_win = None


def _create_settings_window(root):
    """Dark settings GUI: pick apps where translation triggers stay off."""
    global _settings_win
    if _settings_win is not None:
        try:
            _settings_win.lift()
            _settings_win.focus_force()
            return
        except tk.TclError:
            _settings_win = None
    win = tk.Toplevel(root)
    _settings_win = win
    win.title("Gemini即訳 設定")
    win.attributes("-topmost", True)
    win.configure(bg=BG)
    win.geometry("520x560")
    _dark_title_bar(win)
    _hide_from_taskbar(win)
    font = ("Yu Gothic UI", 10)
    button_style = dict(
        bg=BUTTON_BG, fg=FG, activebackground=BUTTON_ACTIVE,
        activeforeground=FG, relief="flat", borderwidth=0,
        padx=10, pady=4, font=font, cursor="hand2")

    tk.Label(win, text="このアプリが前面のときは翻訳を動かさない",
             bg=BG, fg=FG, font=("Yu Gothic UI", 11, "bold")).pack(
        anchor="w", padx=12, pady=(12, 4))
    tk.Label(win, text="ゲームやアプリを選んで「除外に追加」。Ctrl+C+C・G翻訳ボタン・OCRが止まります。",
             bg=BG, fg=MUTED, font=font, wraplength=490,
             justify="left").pack(anchor="w", padx=12)

    list_frame = tk.Frame(win, bg=BG)
    list_frame.pack(fill="both", expand=True, padx=12, pady=8)
    running_box = tk.Listbox(
        list_frame, bg=PANEL, fg=FG, selectbackground="#264f78",
        relief="flat", font=font, exportselection=False)
    excluded_box = tk.Listbox(
        list_frame, bg=PANEL, fg=FG, selectbackground="#264f78",
        relief="flat", font=font, exportselection=False)
    tk.Label(list_frame, text="起動中のアプリ", bg=BG, fg=MUTED,
             font=font).grid(row=0, column=0, sticky="w")
    tk.Label(list_frame, text="除外リスト", bg=BG, fg=MUTED,
             font=font).grid(row=0, column=1, sticky="w")
    running_box.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
    excluded_box.grid(row=1, column=1, sticky="nsew")
    list_frame.columnconfigure(0, weight=1)
    list_frame.columnconfigure(1, weight=1)
    list_frame.rowconfigure(1, weight=1)

    def refresh():
        running_box.delete(0, "end")
        for name in _running_process_names():
            if name not in _settings["excluded_processes"]:
                running_box.insert("end", name)
        excluded_box.delete(0, "end")
        for name in _settings["excluded_processes"]:
            excluded_box.insert("end", name)

    def add_selected():
        selection = running_box.curselection()
        if not selection:
            return
        name = running_box.get(selection[0])
        if name not in _settings["excluded_processes"]:
            _settings["excluded_processes"].append(name)
            _settings["excluded_processes"].sort()
            _save_settings()
        refresh()

    def remove_selected():
        selection = excluded_box.curselection()
        if not selection:
            return
        name = excluded_box.get(selection[0])
        _settings["excluded_processes"].remove(name)
        _save_settings()
        refresh()

    manual = tk.Entry(win, bg=PANEL, fg=FG, insertbackground=FG,
                      relief="flat", font=font)
    manual.pack(fill="x", padx=12)
    manual.insert(0, "手入力（例: game.exe）")

    def add_manual():
        name = manual.get().strip().lower()
        if name and name.endswith(".exe") and \
                name not in _settings["excluded_processes"]:
            _settings["excluded_processes"].append(name)
            _settings["excluded_processes"].sort()
            _save_settings()
            refresh()

    running_var = tk.BooleanVar(value=_settings["exclude_while_running"])

    def toggle_running():
        _settings["exclude_while_running"] = bool(running_var.get())
        _save_settings()

    tk.Checkbutton(
        win, text="前面でなくても、起動している間ずっと止める",
        variable=running_var, command=toggle_running, bg=BG, fg=FG,
        selectcolor=PANEL, activebackground=BG, activeforeground=FG,
        font=font).pack(anchor="w", padx=12, pady=(8, 0))

    buttons = tk.Frame(win, bg=BG)
    buttons.pack(fill="x", padx=12, pady=12)
    tk.Button(buttons, text="除外に追加", command=add_selected,
              **button_style).pack(side="left")
    tk.Button(buttons, text="手入力を追加", command=add_manual,
              **button_style).pack(side="left", padx=6)
    tk.Button(buttons, text="除外から外す", command=remove_selected,
              **button_style).pack(side="left")
    tk.Button(buttons, text="再読み込み", command=refresh,
              **button_style).pack(side="left", padx=6)
    tk.Button(buttons, text="閉じる", command=win.destroy,
              **button_style).pack(side="right")

    def on_destroy(_event):
        global _settings_win
        if _event.widget is win:
            _settings_win = None

    win.bind("<Destroy>", on_destroy)
    win.bind("<Escape>", lambda _e: win.destroy())
    refresh()
    try:
        win.lift()
        win.focus_force()
    except tk.TclError:
        pass


_press_pos = None
_press_time = 0.0
_last_click = (0.0, 0, 0)


def _on_global_click(cx, cy, button, pressed):
    global _press_pos, _press_time, _last_click
    if button != mouse.Button.left:
        return
    if pressed:
        _press_pos = (cx, cy)
        _press_time = time.time()
        if _icon_bounds and not (
            _icon_bounds[0] <= cx <= _icon_bounds[2]
            and _icon_bounds[1] <= cy <= _icon_bounds[3]
        ):
            _ui_queue.put(("icon_hide",))
        return
    if _press_pos is None or _popup is not None:
        _press_pos = None
        return
    if _is_excluded():
        _press_pos = None
        return
    dx = cx - _press_pos[0]
    dy = cy - _press_pos[1]
    duration = time.time() - _press_time
    _press_pos = None
    window_class = _window_class_at(cx, cy)
    if window_class in _SHELL_CLASSES:
        return  # taskbar / desktop / menus: no text selection there
    if (dx * dx + dy * dy) ** 0.5 >= 15 and 0.12 <= duration <= 10:
        _ui_queue.put(("icon", cx, cy))  # drag selection
        return
    now = time.time()
    last_time, last_x, last_y = _last_click
    _last_click = (now, cx, cy)
    if (
        now - last_time < 0.45
        and abs(cx - last_x) < 8
        and abs(cy - last_y) < 8
    ):
        text_cursor = _is_text_cursor()
        proc = _foreground_process_name()
        if text_cursor or proc in _TEXT_APPS:
            _ui_queue.put(("icon", cx, cy))  # double-click word selection




def _ui_poll(root):
    if _stop.is_set():
        _close_popup()
        root.destroy()
        return
    try:
        while True:
            message = _ui_queue.get_nowait()
            if message[0] == "show":
                if _popup is None:
                    _create_popup(root, message[1])
                else:
                    # Consecutive translation: reuse the open popup.
                    _closed.clear()
                    _start_translation(message[1])
            elif message[0] == "icon":
                _create_icon(root, message[1], message[2])
            elif message[0] == "icon_hide":
                _hide_icon()
            elif message[0] == "ocr_overlay":
                _create_ocr_overlay(root)
            elif message[0] == "settings":
                _create_settings_window(root)
            elif message[0] == "ocr":
                if _popup is None:
                    _create_popup(root, None)
                else:
                    _closed.clear()
                _start_ocr_translation(message[1])
            elif message[0] == "result":
                _, generation, result = message
                if generation == _generation and _text_box is not None:
                    _text_box.delete("1.0", "end")
                    _text_box.insert("1.0", result)
                    _fit_popup()
    except queue.Empty:
        pass
    except Exception:
        _log_crash(*sys.exc_info())
    if _popup is not None and _closed.is_set():
        _close_popup()
    root.after(50, _ui_poll, root)


def _popup_from_clipboard(delay=0.0):
    def worker():
        if delay:
            time.sleep(delay)
        try:
            text = pyperclip.paste().strip()
        except Exception:
            text = ""
        if text:
            request_popup(text)

    threading.Thread(target=worker, daemon=True).start()


def on_ctrl_c():
    global _last_ctrl_c
    now = time.time()
    if now - _last_ctrl_c < DOUBLE_PRESS_SECONDS:
        _last_ctrl_c = 0.0
        # Give Windows a moment to put the second copy on the clipboard.
        # In a thread: sleeping here would stall modifier-key tracking.
        _popup_from_clipboard(delay=0.15)
    else:
        _last_ctrl_c = now


def on_press(key):
    global _ctrl_down, _alt_down, _shift_down
    if key == keyboard.Key.esc:
        _ui_queue.put(("icon_hide",))
        return
    if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
        _ctrl_down = True
        return
    if key in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr):
        _alt_down = True
        return
    if key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
        _shift_down = True
        return
    if not _ctrl_down:
        return
    # Global exit shortcut, useful when console Ctrl+C is not delivered.
    char = getattr(key, "char", None)
    vk = getattr(key, "vk", None)
    if _shift_down and ((char and char.lower() in ("q", "\x11")) or vk == 0x51):  # VK_Q
        _stop.set()
        return False
    # PCOT-style OCR: Ctrl+Alt+O opens the region picker.
    # (PCOT defaults are Ctrl+Shift+..., Firefox uses Ctrl+Shift+O for
    # the Library, so Ctrl+Alt+O avoids both.)
    if _alt_down and ((char and char.lower() in ("o", "\x0f")) or vk == 0x4F):  # VK_O
        if not _is_excluded():
            _ui_queue.put(("ocr_overlay",))
        return
    # Settings GUI: Ctrl+Shift+, (always available, even in excluded apps).
    if _shift_down and vk == 0xBC:  # VK_OEM_COMMA
        _ui_queue.put(("settings",))
        return
    if _is_excluded():
        return
    # DeepL also uses Ctrl+C+C. Set GEMINI_TRANSLATE_HOTKEY=ctrl-alt-c
    # to trigger with Ctrl+Alt+C and keep both apps enabled.
    if HOTKEY == "ctrl-alt-c" and not _alt_down:
        return
    if HOTKEY != "ctrl-alt-c" and _alt_down:
        return
    # With Ctrl held, pynput reports 'c' on some layouts and '\x03' on others.
    char = getattr(key, "char", None)
    vk = getattr(key, "vk", None)
    if (char and char.lower() in ("c", "\x03")) or vk == 0x43:  # VK_C
        if HOTKEY == "ctrl-alt-c":
            # Ctrl+Alt+C does not copy in most apps, so this is a single
            # trigger pressed after an ordinary Ctrl+C copy.
            global _last_ctrl_c
            now = time.time()
            if now - _last_ctrl_c < 1.0:
                return
            _last_ctrl_c = now
            _popup_from_clipboard()
        else:
            on_ctrl_c()


def on_release(key):
    global _ctrl_down, _alt_down, _shift_down
    if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
        _ctrl_down = False
    if key in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr):
        _alt_down = False
    if key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
        _shift_down = False


_instance_lock = None


def _acquire_single_instance():
    """Bind a localhost port so a second copy exits instead of double-firing."""
    global _instance_lock
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 49321))
        sock.listen(1)
    except OSError:
        sock.close()
        return False
    _instance_lock = sock
    return True


def _hotkey_thread():
    """Hook-free triggers via RegisterHotKey + clipboard-update messages.

    The OS only notifies us about our own hotkeys and clipboard changes;
    no other keyboard or mouse input is observed.
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    WM_HOTKEY = 0x0312
    WM_CLIPBOARDUPDATE = 0x031D
    MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
    hotkeys = {
        1: (MOD_CONTROL | MOD_ALT, 0x4F),     # Ctrl+Alt+O: OCR
        2: (MOD_CONTROL | MOD_SHIFT, 0xBC),   # Ctrl+Shift+,: settings
        3: (MOD_CONTROL | MOD_SHIFT, 0x51),   # Ctrl+Shift+Q: quit
        4: (MOD_CONTROL | MOD_ALT, 0x43),     # Ctrl+Alt+C: translate clipboard
    }

    WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_longlong, wintypes.HWND, wintypes.UINT,
        wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    last_copy = [0.0]

    def wnd_proc(hwnd, msg, wparam, lparam):
        if msg == WM_HOTKEY:
            action = wparam
            if action == 1:
                if not _is_excluded():
                    _ui_queue.put(("ocr_overlay",))
            elif action == 2:
                _ui_queue.put(("settings",))
            elif action == 3:
                _stop.set()
                user32.PostQuitMessage(0)
            elif action == 4:
                if not _is_excluded():
                    _popup_from_clipboard()
            return 0
        if msg == WM_CLIPBOARDUPDATE:
            now = time.time()
            if now < _suppress_clipboard_until or _is_excluded():
                last_copy[0] = 0.0
                return 0
            # Two copies in quick succession = Ctrl+C+C.
            if now - last_copy[0] < 0.8:
                last_copy[0] = 0.0
                _popup_from_clipboard(delay=0.05)
            else:
                last_copy[0] = now
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.DefWindowProcW.restype = ctypes.c_longlong
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    proc = WNDPROC(wnd_proc)
    cls = WNDCLASSW()
    cls.lpfnWndProc = proc
    cls.hInstance = kernel32.GetModuleHandleW(None)
    cls.lpszClassName = "GeminiTranslateHotkeyWindow"
    if not user32.RegisterClassW(ctypes.byref(cls)):
        raise RuntimeError("ホットキー用ウィンドウの登録に失敗しました。")
    hwnd = user32.CreateWindowExW(
        0, cls.lpszClassName, "GeminiTranslate", 0,
        0, 0, 0, 0, None, None, cls.hInstance, None)
    if not hwnd:
        raise RuntimeError("ホットキー用ウィンドウの作成に失敗しました。")
    for hotkey_id, (mods, vk) in hotkeys.items():
        user32.RegisterHotKey(hwnd, hotkey_id, mods | MOD_NOREPEAT, vk)
    user32.AddClipboardFormatListener(hwnd)
    msg = wintypes.MSG()
    while not _stop.is_set():
        result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
        if result <= 0:
            break
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    user32.RemoveClipboardFormatListener(hwnd)
    for hotkey_id in hotkeys:
        user32.UnregisterHotKey(hwnd, hotkey_id)
    user32.DestroyWindow(hwnd)


if __name__ == "__main__":
    if not _acquire_single_instance():
        raise SystemExit("Gemini即訳は既に起動しています。")
    if not API_KEY:
        raise SystemExit("GEMINI_API_KEY環境変数か、同じフォルダのapi_key.txtにAPIキーを設定してください。")
    try:
        import ctypes

        # Physical pixels, so OCR capture coordinates match the overlay.
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        pass
    usage = "Ctrl+Cでコピー後、Ctrl+Alt+Cを1回" if HOTKEY == "ctrl-alt-c" else "Ctrl+Cを2回"
    print(f"Gemini即訳: テキストを選択して {usage} 押してください。画面範囲のOCR翻訳は Ctrl+Alt+O、設定（除外アプリ）は Ctrl+Shift+, です。終了は Ctrl+Shift+Q、またはコンソールで Ctrl+C。")
    root = tk.Tk()
    root.withdraw()  # hidden root; popups are Toplevels of this
    root.after(50, _ui_poll, root)
    if NO_HOOKS:
        print("フックなしモード: 全入力の見張りは行いません。Ctrl+C+Cはコピー2回で検出します。")
        threading.Thread(target=_hotkey_thread, daemon=True).start()

        def check_stop():
            if _stop.is_set():
                root.destroy()
            else:
                root.after(200, check_stop)

        root.after(200, check_stop)
        try:
            root.mainloop()
        except KeyboardInterrupt:
            pass
    else:
        listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        listener.start()
        selection_listener = None
        if SELECTION_ICON:
            selection_listener = mouse.Listener(on_click=_on_global_click)
            selection_listener.start()
        try:
            root.mainloop()
        except KeyboardInterrupt:
            pass
        finally:
            listener.stop()
            if selection_listener is not None:
                selection_listener.stop()
    print("Gemini即訳を終了しました。")
