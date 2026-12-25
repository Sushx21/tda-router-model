"""Native Windows Desktop App for Aura (powered by Freefall, WebView2 via pywebview).

Double-click Aura.lnk (or run pythonw.exe desktop_app.py) to open Aura in a
solid opaque native Windows window with Tata Steel Blue styling, dark navy
title bar, custom taskbar icon, embedded loopback bridge, and clean shutdown.
"""

from __future__ import annotations

import ctypes
import os
import socket
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
ICON_PATH = REPO_ROOT / "ui" / "aura.ico"
LOG_PATH = REPO_ROOT / ".scratch" / "desktop_app.log"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_streams() -> None:
    """Prevent crashes under pythonw.exe / CreateNoWindow where stdout/stderr may be None."""
    if sys.stdout is None or sys.stderr is None:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        sink = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = sink
        if sys.stderr is None:
            sys.stderr = sink


_ensure_streams()


def _show_error_box(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
            return
        except Exception:
            pass
    print(f"{title}: {message}", file=sys.stderr)


def _init_win32_shell() -> None:
    """Set Windows AppUserModelID and Per-Monitor DPI awareness before window creation."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Aura.Desktop.0.3")
    except Exception:
        pass
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def _style_native_window(title: str, icon_path: Path) -> None:
    """Apply Windows 10/11 immersive dark title bar and custom Win32 icon to the window."""
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi
    # Wait briefly for WinForms/WebView2 HWND to appear
    hwnd = 0
    for _ in range(30):
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            break
        time.sleep(0.08)
    if not hwnd:
        return

    # Safety clamp: guarantee the window is ALWAYS visibly inside the primary work area
    try:
        from ctypes import wintypes

        wr = wintypes.RECT()
        wa = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(wr)) and user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0):
            ww, wh = wr.right - wr.left, wr.bottom - wr.top
            if wr.right > wa.right or wr.left < wa.left or wr.bottom > wa.bottom or wr.top < wa.top:
                nx = max(wa.left + 16, wa.right - ww - 24)
                ny = max(wa.top + 16, min(wr.top, wa.bottom - wh - 16))
                SWP_NOSIZE = 0x0001
                SWP_NOZORDER = 0x0004
                user32.SetWindowPos(hwnd, 0, int(nx), int(ny), 0, 0, SWP_NOSIZE | SWP_NOZORDER)
    except Exception:
        pass

    # Bring window to foreground cleanly on launch
    try:
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass

    # Enforce solid opaque Win11 window frame (no Mica/Acrylic transparency), dark title bar,
    # deep royal-slate caption (#0E1525 -> BGR 0x0025150E), and Tata Blue Pantone 2727 C border (#307FE2 -> BGR 0x00E27F30)
    dark = ctypes.c_int(1)
    for attr in (20, 19):
        try:
            dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(dark), ctypes.sizeof(dark))
        except Exception:
            pass
    try:
        no_backdrop = ctypes.c_int(1)  # DWMSBT_NONE (opaque)
        dwmapi.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(no_backdrop), ctypes.sizeof(no_backdrop))
    except Exception:
        pass
    try:
        caption_bgr = ctypes.c_uint32(0x0025150E)  # #0E1525
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption_bgr), ctypes.sizeof(caption_bgr))
        border_bgr = ctypes.c_uint32(0x00E27F30)  # #307FE2 (Tata Blue / Pantone 2727 C)
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_bgr), ctypes.sizeof(border_bgr))
    except Exception:
        pass

    # Apply multi-size .ico to title bar (ICON_SMALL=0) and taskbar/Alt+Tab (ICON_BIG=1)
    if icon_path.is_file():
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        WM_SETICON = 0x0080
        try:
            user32.LoadImageW.argtypes = [
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
            ]
            user32.LoadImageW.restype = ctypes.c_void_p
            h_small = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            h_big = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            if h_small:
                user32.SendMessageW(hwnd, WM_SETICON, 0, h_small)
            if h_big:
                user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
        except Exception:
            pass


def _pick_free_port(preferred: int = 8787) -> int:
    for candidate in (preferred, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", candidate))
                return int(s.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError("Could not bind a free loopback TCP port on 127.0.0.1")


def _wait_health(port: int, timeout_s: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout_s
    url = f"http://127.0.0.1:{port}/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.8) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.08)
    return False


class _EmbeddedBridge:
    """Runs ui_server.app on a daemon thread and cleanly stops it on window close."""

    def __init__(self, port: int) -> None:
        import uvicorn
        import ui_server

        self.port = port
        self.ui_server = ui_server
        config = uvicorn.Config(
            ui_server.app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            log_config=None,
            access_log=False,
        )
        self.server = uvicorn.Server(config)
        # Prevent uvicorn from installing signal handlers on a non-main thread
        self.server.install_signal_handlers = lambda: None
        self.thread = threading.Thread(target=self.server.run, name="freefall-ui-bridge", daemon=True)

    def start(self) -> None:
        self.thread.start()
        if not _wait_health(self.port, timeout_s=12.0):
            raise RuntimeError(f"Embedded Freefall bridge failed to listen on 127.0.0.1:{self.port}")

    def stop(self) -> None:
        try:
            self.ui_server._MIC.stop()
        except Exception:
            pass
        # Terminate any active freefall child processes cleanly
        for run in list(self.ui_server._RUNS.values()):
            proc = run.get("proc")
            if proc is not None and proc.returncode is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self.server.should_exit = True
        self.thread.join(timeout=2.5)


def _dock_top_right(win_w: int, win_h: int) -> tuple[int | None, int | None]:
    """Return DPI-adjusted logical top-right (x, y) inside primary monitor work area."""
    if sys.platform != "win32":
        return None, None
    try:
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        rect = wintypes.RECT()
        SPI_GETWORKAREA = 0x0030
        if u32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
            try:
                dpi = u32.GetDpiForSystem()
                scale = max(1.0, float(dpi) / 96.0)
            except Exception:
                scale = 1.0
            work_left = rect.left / scale
            work_top = rect.top / scale
            work_right = rect.right / scale
            x = max(work_left + 16, work_right - win_w - 24)
            y = work_top + 24
            return int(round(x)), int(round(y))
    except Exception:
        pass
    return None, None


def run_self_check() -> int:
    """Headless verification mode: verify pywebview, icon, and embedded bridge lifecycle."""
    import webview  # noqa: F401

    assert ICON_PATH.is_file(), f"Missing icon: {ICON_PATH}"
    port = _pick_free_port(0)
    bridge = _EmbeddedBridge(port)
    bridge.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/status",
            headers={"X-Freefall-UI-Token": bridge.ui_server.SESSION_TOKEN},
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            assert resp.status == 200
            body = resp.read().decode("utf-8")
            assert '"version"' in body
        print(f"DESKTOP SELF-CHECK OK: port={port}, icon={ICON_PATH.name}, webview={webview.__file__}")
        return 0
    finally:
        bridge.stop()


def main() -> int:
    if "--check" in sys.argv:
        return run_self_check()
    smoke_window = "--smoke-window" in sys.argv

    _init_win32_shell()
    window_title = "Aura"
    bridge: _EmbeddedBridge | None = None

    try:
        import webview

        port = _pick_free_port(8787)
        bridge = _EmbeddedBridge(port)
        bridge.start()
        win_w, win_h = 450, 650
        pos_x, pos_y = _dock_top_right(win_w, win_h)
        win = webview.create_window(
            title=window_title,
            url=f"http://127.0.0.1:{port}",
            x=pos_x,
            y=pos_y,
            width=win_w,
            height=win_h,
            min_size=(400, 500),
            transparent=False,
            background_color="#0E1525",
            text_select=True,
        )

        def on_shown() -> None:
            threading.Thread(
                target=_style_native_window,
                args=(window_title, ICON_PATH),
                daemon=True,
            ).start()

        def on_loaded() -> None:
            if smoke_window:
                # Verify JS bootstrap connected, then close cleanly after brief pause
                def _verify_and_close() -> None:
                    time.sleep(1.2)
                    try:
                        title_txt = win.evaluate_js("document.title + ' | connected=' + Boolean(window.__FREEFALL_UI__ && window.__FREEFALL_UI__.connected)")
                        print("WEBVIEW2 SMOKE OK:", title_txt, flush=True)
                    finally:
                        win.destroy()

                threading.Thread(target=_verify_and_close, daemon=True).start()

        def on_closing() -> None:
            bridge.stop()

        win.events.shown += on_shown
        win.events.loaded += on_loaded
        win.events.closing += on_closing

        # Persistent WebView2 profile folder inside .scratch (gitignored) so permissions stay clean
        storage_dir = REPO_ROOT / ".scratch" / "webview2-profile"
        storage_dir.mkdir(parents=True, exist_ok=True)
        webview.start(
            gui="edgechromium",
            icon=str(ICON_PATH) if ICON_PATH.is_file() else None,
            storage_path=str(storage_dir),
            private_mode=False,
        )
        bridge.stop()
        return 0
    except Exception:
        if bridge is not None:
            bridge.stop()
        err = traceback.format_exc()
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            LOG_PATH.write_text(err, encoding="utf-8")
        except Exception:
            pass
        _show_error_box(
            "Aura — Launch Error",
            f"Could not start Aura.\n\nSee log: {LOG_PATH}\n\n{err.splitlines()[-1]}",
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
