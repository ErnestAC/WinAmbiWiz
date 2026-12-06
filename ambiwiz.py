#!/usr/bin/env python3
"""
AmbiWiz - Windows

Windows desktop capture -> average screen color -> enhanced color
-> identical RGB value sent to every configured WiZ light.

Uses DXcam / Windows Desktop Duplication.

Both WiZ lights are treated as ONE illumination zone.
"""

import colorsys
import ctypes
import importlib.util
import ctypes.wintypes
import json
import socket
import sys
import time

import dxcam
import numpy as np


# ============================================================
# CONFIGURATION
# ============================================================

# ------------------------------------------------------------
# WIZ LIGHTS
# ------------------------------------------------------------

WIZ_LIGHTS = [
    "10.0.0.153",
    "10.0.0.50",
]

WIZ_PORT = 38899


# ------------------------------------------------------------
# CAPTURE
# ------------------------------------------------------------

# DXGI monitor/output index.
# 0 = primary monitor
CAPTURE_MONITOR = 0

CAPTURE_FPS = 30

# Capture backend:
#   "dxgi"  = Desktop Duplication (default, fastest)
#   "winrt" = Windows Graphics Capture. Often more reliable with
#             fullscreen games/videos. Requires:
#             python -m pip install "dxcam[winrt]"
CAPTURE_BACKEND = "dxgi"

# If a fullscreen app is in the foreground and no NEW frame has
# arrived for this many seconds, the capture is recreated.
# (Desktop Duplication frequently stalls when a game switches
# to/from fullscreen, which would otherwise freeze the lights
# on the last desktop color.)
STALE_FRAME_TIMEOUT = 2.0

# Low-resolution GDI fallback.
# While a fullscreen app has frozen the main capture, the screen
# is downscaled with GDI to a tiny image (SAMPLE_COLUMNS x
# SAMPLE_ROWS) so the lights keep following the picture.
GDI_FALLBACK = True

# If GDI only sees black, ask the fullscreen window to render
# itself (PrintWindow). Works for many borderless/DirectX games
# but costs more per frame.
PRINTWINDOW_FALLBACK = True

# While on the fallback, retry the main capture this often
# (seconds) to see whether it works again.
MAIN_CAPTURE_RETRY_INTERVAL = 10.0

# After this many stale-capture restarts in a row while
# fullscreen, automatically switch from "dxgi" to "winrt"
# (only if the winrt extras are installed).
AUTO_FALLBACK_AFTER = 3

# Number of pixels sampled horizontally/vertically.
SAMPLE_COLUMNS = 32
SAMPLE_ROWS = 18


# ------------------------------------------------------------
# UPDATE
# ------------------------------------------------------------

UPDATE_INTERVAL = 0.05

# Higher = follows screen changes faster.
SMOOTHING = 0.25

# Only send to WiZ if RGB changed by this amount.
COLOR_THRESHOLD = 2


# ------------------------------------------------------------
# COLOR PROCESSING
# ------------------------------------------------------------

DARK_THRESHOLD = 10

SATURATION_BOOST = 1.60
BRIGHTNESS_BOOST = 1.35
MIN_BRIGHTNESS = 0.08
CONTRAST = 1.20

BLACK_SCREEN_THRESHOLD = 8


# ------------------------------------------------------------
# DEBUG
# ------------------------------------------------------------

# Print calculated colors.
SHOW_COLOR = True

# How often to print color information.
DEBUG_INTERVAL = 1.0


# ============================================================
# GLOBAL STATE
# ============================================================

ambient_color = [0.0, 0.0, 0.0]

last_sent_color = [-100, -100, -100]

last_debug_time = 0.0

last_frame_time = 0.0

active_backend = CAPTURE_BACKEND


def winrt_available():
    try:
        return importlib.util.find_spec(
            "winrt.windows.graphics.capture"
        ) is not None
    except Exception:
        return False


# ============================================================
# UTILITY
# ============================================================

def clamp(value, minimum=0.0, maximum=255.0):
    return max(minimum, min(maximum, value))


def clamp_rgb(values):
    return tuple(
        int(round(clamp(value)))
        for value in values
    )


def color_changed(old, new):
    return any(
        abs(old[index] - new[index]) >= COLOR_THRESHOLD
        for index in range(3)
    )


# ============================================================
# COLOR ENHANCEMENT
# ============================================================

def enhance_color(rgb):

    r, g, b = rgb

    r /= 255.0
    g /= 255.0
    b /= 255.0

    h, s, v = colorsys.rgb_to_hsv(r, g, b)

    # Saturation
    s *= SATURATION_BOOST
    s = max(0.0, min(1.0, s))

    # Brightness
    v *= BRIGHTNESS_BOOST

    if v > 0.0:
        v = max(v, MIN_BRIGHTNESS)

    v = max(0.0, min(1.0, v))

    r, g, b = colorsys.hsv_to_rgb(h, s, v)

    # Contrast
    r = ((r - 0.5) * CONTRAST) + 0.5
    g = ((g - 0.5) * CONTRAST) + 0.5
    b = ((b - 0.5) * CONTRAST) + 0.5

    r = max(0.0, min(1.0, r))
    g = max(0.0, min(1.0, g))
    b = max(0.0, min(1.0, b))

    return (
        r * 255.0,
        g * 255.0,
        b * 255.0,
    )


# ============================================================
# SCREEN COLOR
# ============================================================

def calculate_screen_color(frame):

    if frame is None:
        return None

    try:
        height, width = frame.shape[:2]
    except Exception:
        return None

    if width <= 0 or height <= 0:
        return None

    step_x = max(1, width // SAMPLE_COLUMNS)
    step_y = max(1, height // SAMPLE_ROWS)

    total_r = 0.0
    total_g = 0.0
    total_b = 0.0

    count = 0

    for y in range(0, height, step_y):

        for x in range(0, width, step_x):

            pixel = frame[y, x]

            # DXcam BGRA
            b = int(pixel[0])
            g = int(pixel[1])
            r = int(pixel[2])

            # Ignore almost-black pixels.
            if r + g + b < DARK_THRESHOLD:
                continue

            total_r += r
            total_g += g
            total_b += b

            count += 1

    if count == 0:
        return 0.0, 0.0, 0.0

    return (
        total_r / count,
        total_g / count,
        total_b / count,
    )


# ============================================================
# WIZ
# ============================================================

def send_wiz_color(rgb):

    r = int(rgb[0])
    g = int(rgb[1])
    b = int(rgb[2])

    # ONE command.
    # Both lights receive the exact same values.
    command = {
        "method": "setPilot",
        "params": {
            "state": True,
            "r": r,
            "g": g,
            "b": b,
        },
    }

    data = json.dumps(command).encode("utf-8")

    for ip in WIZ_LIGHTS:

        try:

            with socket.socket(
                socket.AF_INET,
                socket.SOCK_DGRAM
            ) as sock:

                sock.settimeout(1.0)

                sock.sendto(
                    data,
                    (ip, WIZ_PORT)
                )

        except OSError as error:

            print(
                f"WiZ error ({ip}): {error}",
                flush=True
            )


# ============================================================
# SMOOTHING
# ============================================================

def smooth_color(current, target):

    for channel in range(3):

        current[channel] += (
            target[channel] - current[channel]
        ) * SMOOTHING


# ============================================================
# FULLSCREEN DETECTION
# ============================================================

_user32 = ctypes.windll.user32

MONITOR_DEFAULTTONEAREST = 2


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.DWORD),
        ("rcMonitor", ctypes.wintypes.RECT),
        ("rcWork", ctypes.wintypes.RECT),
        ("dwFlags", ctypes.wintypes.DWORD),
    ]


def foreground_is_fullscreen():
    """True if the foreground window covers its whole monitor."""

    try:
        hwnd = _user32.GetForegroundWindow()

        if not hwnd:
            return False

        # Ignore the desktop and the shell (taskbar).
        if hwnd in (
            _user32.GetDesktopWindow(),
            _user32.GetShellWindow(),
        ):
            return False

        rect = ctypes.wintypes.RECT()

        if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False

        monitor = _user32.MonitorFromWindow(
            hwnd,
            MONITOR_DEFAULTTONEAREST
        )

        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)

        if not _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return False

        mon = info.rcMonitor

        return (
            rect.left <= mon.left
            and rect.top <= mon.top
            and rect.right >= mon.right
            and rect.bottom >= mon.bottom
        )

    except Exception:
        return False


# ============================================================
# LOW-RES GDI FALLBACK CAPTURE
# ============================================================

_gdi32 = ctypes.windll.gdi32

_HANDLE = ctypes.wintypes.HANDLE
_HDC = ctypes.wintypes.HDC
_HWND = ctypes.wintypes.HWND

_user32.GetDC.restype = _HDC
_user32.GetDC.argtypes = [_HWND]
_user32.ReleaseDC.argtypes = [_HWND, _HDC]
_user32.GetForegroundWindow.restype = _HWND
_user32.GetDesktopWindow.restype = _HWND
_user32.GetShellWindow.restype = _HWND
_user32.GetWindowRect.argtypes = [_HWND, ctypes.POINTER(ctypes.wintypes.RECT)]
_user32.MonitorFromWindow.restype = _HANDLE
_user32.MonitorFromWindow.argtypes = [_HWND, ctypes.wintypes.DWORD]
_user32.GetMonitorInfoW.argtypes = [_HANDLE, ctypes.c_void_p]
_user32.PrintWindow.argtypes = [_HWND, _HDC, ctypes.wintypes.UINT]

_gdi32.CreateCompatibleDC.restype = _HDC
_gdi32.CreateCompatibleDC.argtypes = [_HDC]
_gdi32.CreateCompatibleBitmap.restype = _HANDLE
_gdi32.CreateCompatibleBitmap.argtypes = [_HDC, ctypes.c_int, ctypes.c_int]
_gdi32.CreateDIBSection.restype = _HANDLE
_gdi32.CreateDIBSection.argtypes = [
    _HDC, ctypes.c_void_p, ctypes.wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), _HANDLE, ctypes.wintypes.DWORD,
]
_gdi32.SelectObject.restype = _HANDLE
_gdi32.SelectObject.argtypes = [_HDC, _HANDLE]
_gdi32.DeleteObject.argtypes = [_HANDLE]
_gdi32.DeleteDC.argtypes = [_HDC]
_gdi32.SetStretchBltMode.argtypes = [_HDC, ctypes.c_int]
_gdi32.SetBrushOrgEx.argtypes = [_HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
_gdi32.StretchBlt.argtypes = [
    _HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    _HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.wintypes.DWORD,
]
_gdi32.GdiFlush.argtypes = []

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
HALFTONE = 4
PW_RENDERFULLCONTENT = 0x00000002


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.wintypes.DWORD),
        ("biWidth", ctypes.wintypes.LONG),
        ("biHeight", ctypes.wintypes.LONG),
        ("biPlanes", ctypes.wintypes.WORD),
        ("biBitCount", ctypes.wintypes.WORD),
        ("biCompression", ctypes.wintypes.DWORD),
        ("biSizeImage", ctypes.wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.wintypes.LONG),
        ("biYPelsPerMeter", ctypes.wintypes.LONG),
        ("biClrUsed", ctypes.wintypes.DWORD),
        ("biClrImportant", ctypes.wintypes.DWORD),
    ]


def _monitor_rect(hwnd):
    monitor = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    if not _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    r = info.rcMonitor
    return r.left, r.top, r.right - r.left, r.bottom - r.top


class GdiCapture:
    """
    Very cheap low-resolution screen capture.

    Downscales the monitor that holds the foreground window into a
    tiny BGRA image using GDI HALFTONE stretching (which averages
    pixels), so the result works directly with
    calculate_screen_color().
    """

    def __init__(self, width=SAMPLE_COLUMNS, height=SAMPLE_ROWS):
        self.width = width
        self.height = height

        self.screen_dc = _user32.GetDC(None)
        self.mem_dc = _gdi32.CreateCompatibleDC(self.screen_dc)

        header = _BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        header.biWidth = width
        header.biHeight = -height  # top-down
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0  # BI_RGB

        self._bits = ctypes.c_void_p()
        self.bitmap = _gdi32.CreateDIBSection(
            self.mem_dc, ctypes.byref(header), 0,
            ctypes.byref(self._bits), None, 0,
        )
        if not self.bitmap:
            raise OSError("CreateDIBSection failed")

        self._old = _gdi32.SelectObject(self.mem_dc, self.bitmap)
        _gdi32.SetStretchBltMode(self.mem_dc, HALFTONE)
        _gdi32.SetBrushOrgEx(self.mem_dc, 0, 0, None)

        self._buffer = (ctypes.c_ubyte * (width * height * 4)).from_address(
            self._bits.value
        )

        # PrintWindow scratch surface (full window size).
        self._pw_dc = None
        self._pw_bitmap = None
        self._pw_old = None
        self._pw_size = None

    def _read(self):
        _gdi32.GdiFlush()
        return np.frombuffer(self._buffer, dtype=np.uint8).reshape(
            self.height, self.width, 4
        ).copy()

    def _grab_screen(self, hwnd):
        rect = _monitor_rect(hwnd)
        if rect is None:
            return None
        x, y, w, h = rect
        ok = _gdi32.StretchBlt(
            self.mem_dc, 0, 0, self.width, self.height,
            self.screen_dc, x, y, w, h,
            SRCCOPY | CAPTUREBLT,
        )
        return self._read() if ok else None

    def _ensure_pw_surface(self, w, h):
        if self._pw_size == (w, h):
            return
        self._release_pw_surface()
        self._pw_dc = _gdi32.CreateCompatibleDC(self.screen_dc)
        self._pw_bitmap = _gdi32.CreateCompatibleBitmap(self.screen_dc, w, h)
        self._pw_old = _gdi32.SelectObject(self._pw_dc, self._pw_bitmap)
        self._pw_size = (w, h)

    def _release_pw_surface(self):
        if self._pw_dc:
            _gdi32.SelectObject(self._pw_dc, self._pw_old)
            _gdi32.DeleteObject(self._pw_bitmap)
            _gdi32.DeleteDC(self._pw_dc)
        self._pw_dc = self._pw_bitmap = self._pw_old = self._pw_size = None

    def _grab_window(self, hwnd):
        rect = ctypes.wintypes.RECT()
        if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w <= 0 or h <= 0:
            return None
        self._ensure_pw_surface(w, h)
        if not _user32.PrintWindow(hwnd, self._pw_dc, PW_RENDERFULLCONTENT):
            return None
        ok = _gdi32.StretchBlt(
            self.mem_dc, 0, 0, self.width, self.height,
            self._pw_dc, 0, 0, w, h,
            SRCCOPY,
        )
        return self._read() if ok else None

    def grab(self):
        hwnd = _user32.GetForegroundWindow()

        frame = self._grab_screen(hwnd)

        # Exclusive-fullscreen games often show up black to GDI.
        if (
            PRINTWINDOW_FALLBACK
            and hwnd
            and (frame is None or int(frame[:, :, :3].max()) <= DARK_THRESHOLD)
        ):
            window_frame = self._grab_window(hwnd)
            if window_frame is not None:
                frame = window_frame

        return frame

    def release(self):
        self._release_pw_surface()
        if self.mem_dc:
            _gdi32.SelectObject(self.mem_dc, self._old)
            _gdi32.DeleteObject(self.bitmap)
            _gdi32.DeleteDC(self.mem_dc)
            self.mem_dc = None
        if self.screen_dc:
            _user32.ReleaseDC(None, self.screen_dc)
            self.screen_dc = None


# ============================================================
# CREATE CAMERA
# ============================================================

def create_camera():

    print(
        "Creating Windows desktop capture...",
        flush=True
    )

    camera = dxcam.create(
        output_idx=CAPTURE_MONITOR,
        output_color="BGRA",
        backend=active_backend,
        processor_backend="numpy",
        max_buffer_len=8,
    )

    if active_backend == "winrt":
        print(
            "Capture: Windows Graphics Capture (WinRT)",
            flush=True
        )
    else:
        print(
            "Capture: Windows Desktop Duplication",
            flush=True
        )

    print(
        f"DXGI monitor/output index: "
        f"{CAPTURE_MONITOR}",
        flush=True
    )

    return camera


# ============================================================
# START CAMERA
# ============================================================

def start_camera():

    camera = create_camera()

    camera.start(
        target_fps=CAPTURE_FPS,
        video_mode=True,
    )

    # Give DXcam a moment to obtain the first frame.
    time.sleep(0.25)

    return camera


# ============================================================
# STOP CAMERA
# ============================================================

def stop_camera(camera):

    if camera is None:
        return

    try:
        camera.stop()
    except Exception:
        pass

    try:
        camera.release()
    except Exception:
        pass


# ============================================================
# GET FRAME
# ============================================================

def get_frame(camera):

    try:

        frame = camera.get_latest_frame()

        if frame is not None:
            return frame

    except Exception as error:

        print(
            f"Capture read error: {error}",
            flush=True
        )

    return None


# ============================================================
# UPDATE LIGHTS
# ============================================================

def update_lights(frame):

    global last_sent_color
    global last_debug_time

    target_color = calculate_screen_color(frame)

    if target_color is None:
        return

    screen_brightness = (
        sum(target_color) / 3.0
    )

    # Completely black screen.
    if screen_brightness <= BLACK_SCREEN_THRESHOLD:

        target_color = (
            0.0,
            0.0,
            0.0,
        )

    else:

        target_color = enhance_color(
            target_color
        )

    # Smooth toward target.
    smooth_color(
        ambient_color,
        target_color
    )

    rgb = clamp_rgb(
        ambient_color
    )

    # Debug output.
    now = time.monotonic()

    if (
        SHOW_COLOR
        and now - last_debug_time >= DEBUG_INTERVAL
    ):

        print(
            f"SCREEN={tuple(round(x) for x in target_color)} "
            f"OUTPUT={rgb}",
            flush=True
        )

        last_debug_time = now

    # Only send if color changed enough.
    if color_changed(
        last_sent_color,
        rgb
    ):

        send_wiz_color(rgb)

        last_sent_color = list(rgb)


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("==========================================")
    print(" AmbiWiz - Windows")
    print("==========================================")
    print()

    print("Illumination zone:")

    for ip in WIZ_LIGHTS:
        print(f"  -> {ip}")

    print()

    print(
        "Both lights will always receive "
        "the exact same RGB value."
    )

    print()

    print("Color enhancement:")
    print(
        f"  Saturation boost  : "
        f"{SATURATION_BOOST:.2f}x"
    )
    print(
        f"  Brightness boost  : "
        f"{BRIGHTNESS_BOOST:.2f}x"
    )
    print(
        f"  Minimum brightness: "
        f"{MIN_BRIGHTNESS:.2f}"
    )
    print(
        f"  Contrast          : "
        f"{CONTRAST:.2f}x"
    )

    print()

    global active_backend

    camera = None

    # Stale-frame tracking.
    last_frame_ticks = None
    last_new_frame_time = time.monotonic()
    fresh_frames = 0
    stale_restarts = 0

    # Low-res fallback.
    gdi = None
    using_fallback = False
    last_restart_time = 0.0

    def fallback_lighting(duration):
        """Drive the lights from the GDI capture for `duration`
        seconds while the main capture is unavailable."""

        nonlocal gdi

        end = time.monotonic() + duration

        while time.monotonic() < end:

            if GDI_FALLBACK:
                try:
                    if gdi is None:
                        gdi = GdiCapture()
                    gdi_frame = gdi.grab()
                    if gdi_frame is not None:
                        update_lights(gdi_frame)
                except Exception as error:
                    print(
                        f"GDI fallback error: {error}",
                        flush=True
                    )
                    time.sleep(1)

            time.sleep(UPDATE_INTERVAL)

    try:

        while True:

            # ------------------------------------------------
            # Create/recreate camera
            # ------------------------------------------------

            if camera is None:

                try:

                    camera = start_camera()

                    last_frame_ticks = None
                    fresh_frames = 0

                    if not using_fallback:
                        last_new_frame_time = time.monotonic()
                        print()
                        print(
                            "AmbiWiz capture is active."
                        )
                        print()

                except Exception as error:

                    print()
                    print(
                        "ERROR starting Windows "
                        "screen capture:"
                    )
                    print(error)

                    if active_backend == "winrt":
                        print(
                            "WinRT capture unavailable; "
                            "falling back to Desktop "
                            "Duplication. (Install with: "
                            'python -m pip install "dxcam[winrt]")'
                        )
                        active_backend = "dxgi"

                    print(
                        "Retrying in 2 seconds "
                        "(using low-res fallback meanwhile)..."
                    )

                    fallback_lighting(2)

                    continue

            # ------------------------------------------------
            # Get latest frame
            # ------------------------------------------------

            frame = get_frame(camera)

            if frame is None:

                # The DXGI device may have been lost,
                # the monitor may have changed, or Windows
                # may temporarily have interrupted capture.

                print(
                    "No frame available. "
                    "Reinitializing capture...",
                    flush=True
                )

                stop_camera(camera)

                camera = None

                fallback_lighting(1)

                continue

            # ------------------------------------------------
            # Detect a frozen capture
            # ------------------------------------------------
            # With video_mode=True, DXcam repeats the previous
            # frame when no new one arrives. When a fullscreen
            # app takes over the display, Desktop Duplication
            # can stop delivering frames entirely, so the
            # lights would freeze on the old desktop color.
            # Detect that via the frame timestamp, switch to the
            # low-res GDI fallback, and periodically retry the
            # main capture.

            now = time.monotonic()

            try:
                frame_ticks = camera.latest_frame_ticks
            except Exception:
                frame_ticks = None

            if frame_ticks != last_frame_ticks:
                last_frame_ticks = frame_ticks
                last_new_frame_time = now
                fresh_frames += 1
            elif now - last_new_frame_time > 0.5:
                fresh_frames = 0

            fullscreen = foreground_is_fullscreen()

            stale = (
                fullscreen
                and now - last_new_frame_time
                >= STALE_FRAME_TIMEOUT
            )

            if using_fallback:
                # Leave the fallback once the main capture is
                # clearly delivering frames again, or the
                # fullscreen app is gone.
                if not fullscreen or fresh_frames >= 3:
                    print(
                        "Main capture is working again.",
                        flush=True
                    )
                    using_fallback = False
                    stale_restarts = 0
            elif stale:
                print(
                    "Fullscreen app froze the main capture. "
                    "Using low-res fallback capture...",
                    flush=True
                )
                using_fallback = True
                last_restart_time = now

            if using_fallback:

                if GDI_FALLBACK:
                    try:
                        if gdi is None:
                            gdi = GdiCapture()
                        gdi_frame = gdi.grab()
                        if gdi_frame is not None:
                            frame = gdi_frame
                    except Exception as error:
                        print(
                            f"GDI fallback error: {error}",
                            flush=True
                        )

                # Periodically recreate the main capture to see
                # whether it works again.
                if (
                    now - last_restart_time
                    >= MAIN_CAPTURE_RETRY_INTERVAL
                ):
                    last_restart_time = now
                    stale_restarts += 1

                    stop_camera(camera)
                    camera = None

                    if (
                        active_backend == "dxgi"
                        and AUTO_FALLBACK_AFTER > 0
                        and stale_restarts >= AUTO_FALLBACK_AFTER
                        and winrt_available()
                    ):
                        print(
                            "Desktop Duplication keeps stalling "
                            "in fullscreen; trying WinRT capture.",
                            flush=True
                        )
                        active_backend = "winrt"
                        stale_restarts = 0

            # ------------------------------------------------
            # Process
            # ------------------------------------------------

            try:

                update_lights(frame)

            except Exception as error:

                print(
                    f"Color processing error: {error}",
                    flush=True
                )

            time.sleep(
                UPDATE_INTERVAL
            )

    except KeyboardInterrupt:

        print()
        print("Stopping AmbiWiz...")

    finally:

        stop_camera(camera)

        if gdi is not None:
            gdi.release()

        print(
            "AmbiWiz stopped."
        )


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    main()