"""WorkTime platform helpers v1.0: idle time, foreground app/window, screenshots, user identity.
Only reads: seconds since last keyboard/mouse input, the app + title of the window in front, and
(when enabled by the admin) a screenshot. Never reads keystrokes or typed text.
"""
import getpass
import io
import os
import platform
import re
import subprocess
from pathlib import Path

if platform.system() == "Windows":
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


# ---------------------------------------------------------------- idle detection
def _make_idle_reader():
    system = platform.system()
    if system == "Windows":
        import ctypes
        from ctypes import wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        def read():
            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(lii)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                return None
            return ((ctypes.windll.kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0
        return read
    if system == "Darwin":
        def read():
            out = subprocess.run(["ioreg", "-c", "IOHIDSystem"], capture_output=True, text=True, timeout=5).stdout
            for line in out.splitlines():
                if "HIDIdleTime" in line:
                    return int(line.rsplit("=", 1)[1].strip()) / 1e9
            return None
        return read
    if system == "Linux" and os.environ.get("DISPLAY"):
        import ctypes
        import ctypes.util

        class XSSInfo(ctypes.Structure):
            _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                        ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("eventMask", ctypes.c_ulong)]
        xlib = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11"))
        xss = ctypes.cdll.LoadLibrary(ctypes.util.find_library("Xss"))
        xlib.XOpenDisplay.restype = ctypes.c_void_p
        xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        xlib.XDefaultRootWindow.restype = ctypes.c_ulong
        xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(XSSInfo)
        xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(XSSInfo)]
        dpy = xlib.XOpenDisplay(None)
        if not dpy:
            return None
        info = xss.XScreenSaverAllocInfo()

        def read():
            if not xss.XScreenSaverQueryInfo(dpy, xlib.XDefaultRootWindow(dpy), info):
                return None
            return info.contents.idle / 1000.0
        return read
    return None


try:
    IDLE_READER = _make_idle_reader()
except Exception:
    IDLE_READER = None


def idle_seconds():
    if not IDLE_READER:
        return None
    try:
        return IDLE_READER()
    except Exception:
        return None


# ---------------------------------------------------------------- foreground app / window
FRIENDLY = {
    "chrome": "Google Chrome", "msedge": "Microsoft Edge", "firefox": "Firefox", "brave": "Brave",
    "opera": "Opera", "iexplore": "Internet Explorer", "excel": "Excel", "winword": "Word",
    "powerpnt": "PowerPoint", "outlook": "Outlook", "onenote": "OneNote", "msaccess": "Access",
    "explorer": "File Explorer", "teams": "Microsoft Teams", "ms-teams": "Microsoft Teams",
    "whatsapp": "WhatsApp", "telegram": "Telegram", "zoom": "Zoom", "slack": "Slack",
    "code": "VS Code", "notepad": "Notepad", "notepad++": "Notepad++", "acrobat": "Adobe Acrobat",
    "acrord32": "Adobe Acrobat Reader", "photoshop": "Photoshop", "illustrator": "Illustrator",
    "anydesk": "AnyDesk", "teamviewer": "TeamViewer", "teamdesk": "TeamDesk", "filezilla": "FileZilla",
    "putty": "PuTTY", "cmd": "Command Prompt", "powershell": "PowerShell", "windowsterminal": "Windows Terminal",
    "lockapp": "Lock screen", "searchhost": "Windows Search", "shellexperiencehost": "Windows",
    "applicationframehost": "Windows app", "mstsc": "Remote Desktop", "spotify": "Spotify", "vlc": "VLC",
}
BROWSERS = {"Google Chrome", "Microsoft Edge", "Firefox", "Brave", "Opera", "Safari", "Arc", "Chromium",
            "Internet Explorer", "Vivaldi"}
BROWSER_SUFFIX = re.compile(r"\s*[-\u2013\u2014|]\s*(Google Chrome|Microsoft\u200b?\s*Edge|Mozilla Firefox|"
                            r"Firefox|Brave|Opera|Vivaldi|Chromium|Safari)\s*$", re.I)
MORE_PAGES = re.compile(r"\s+and \d+ more pages?", re.I)
PROFILE_SUFFIX = re.compile(r"\s+-\s+(Personal|Work|Profile \d+|Default)\s*$", re.I)


def friendly_app(exe):
    base = re.split(r"[\\/]", str(exe or ""))[-1].strip()
    key = re.sub(r"\.(exe|app)$", "", base, flags=re.I).lower()
    return FRIENDLY.get(key) or (re.sub(r"\.(exe|app)$", "", base, flags=re.I) or "Unknown")


def site_from_title(title):
    """Best-effort website name from a browser tab title, e.g. 'Funny cats - YouTube' -> 'YouTube'."""
    t = MORE_PAGES.sub("", BROWSER_SUFFIX.sub("", title or "")).strip()
    t = PROFILE_SUFFIX.sub("", t).strip()
    if not t or t.lower() in ("new tab", "new private tab", "untitled"):
        return "New tab"
    parts = [x.strip() for x in re.split(r"\s[-\u2013\u2014|]\s|\s/\s", t) if x.strip()]
    last = parts[-1] if parts else t
    return last[:60] if len(last) <= 40 else t[:60]


def _make_foreground_reader():
    system = platform.system()
    if system == "Windows":
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32

        def read():
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return None
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            exe = ""
            h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if h:
                try:
                    size = wintypes.DWORD(1024)
                    pbuf = ctypes.create_unicode_buffer(1024)
                    if kernel32.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)):
                        exe = pbuf.value
                finally:
                    kernel32.CloseHandle(h)
            return friendly_app(exe), buf.value
        return read
    if system == "Darwin":
        script = ('tell application "System Events" to set p to first application process whose frontmost is true\n'
                  'set n to name of p\nset t to ""\n'
                  'try\nset t to name of front window of p\nend try\nreturn n & "\n" & t')

        def read():
            out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5).stdout
            name, _, title = out.rstrip("\n").partition("\n")
            return (name.strip() or "Unknown"), title.strip()
        return read
    if system == "Linux" and os.environ.get("DISPLAY"):
        from Xlib import X, display as xdisplay
        d = xdisplay.Display()
        root = d.screen().root
        A = {n: d.intern_atom(n) for n in ("_NET_ACTIVE_WINDOW", "_NET_WM_NAME", "_NET_WM_PID", "UTF8_STRING")}

        def read():
            prop = root.get_full_property(A["_NET_ACTIVE_WINDOW"], X.AnyPropertyType)
            if not prop or not prop.value or not prop.value[0]:
                return None
            w = d.create_resource_object("window", prop.value[0])
            name = w.get_full_property(A["_NET_WM_NAME"], A["UTF8_STRING"])
            title = name.value.decode("utf-8", "replace") if name else (w.get_wm_name() or "")
            pidp = w.get_full_property(A["_NET_WM_PID"], X.AnyPropertyType)
            app = "Unknown"
            if pidp and pidp.value:
                try:
                    app = friendly_app(Path(f"/proc/{pidp.value[0]}/comm").read_text().strip())
                except OSError:
                    pass
            return app, title
        return read
    return None


try:
    FG_READER = _make_foreground_reader()
except Exception:
    FG_READER = None


def foreground():
    """(app, window title) of the window in front, or None."""
    if not FG_READER:
        return None
    try:
        r = FG_READER()
        if r:
            return str(r[0])[:80], str(r[1])[:200]
    except Exception:
        pass
    return None


# ---------------------------------------------------------------- identity
def windows_user():
    return getpass.getuser()


def display_name():
    """Full name of the signed-in user where the OS knows it, else the login name."""
    system = platform.system()
    try:
        if system == "Windows":
            import ctypes
            fn = ctypes.windll.secur32.GetUserNameExW
            size = ctypes.c_ulong(0)
            fn(3, None, ctypes.byref(size))  # 3 = NameDisplay
            if size.value:
                buf = ctypes.create_unicode_buffer(size.value)
                if fn(3, buf, ctypes.byref(size)) and buf.value.strip():
                    return buf.value.strip()
        elif system == "Darwin":
            out = subprocess.run(["id", "-F"], capture_output=True, text=True, timeout=5).stdout.strip()
            if out:
                return out
        else:
            import pwd
            gecos = pwd.getpwnam(getpass.getuser()).pw_gecos.split(",")[0].strip()
            if gecos:
                return gecos
    except Exception:
        pass
    return getpass.getuser()


# ---------------------------------------------------------------- screenshot
def screenshot_jpeg(max_width=1600, quality=60, blur=False):
    """All monitors as one JPEG (bytes), or None if capture is not possible."""
    try:
        import mss
        from PIL import Image, ImageFilter
        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
            shot = sct.grab(sct.monitors[0])
            img = Image.frombuffer("RGB", shot.size, shot.bgra, "raw", "BGRX", 0, 1)
        if img.width > max_width:
            img = img.resize((max_width, int(img.height * max_width / img.width)), Image.BILINEAR)
        if blur:
            img = img.filter(ImageFilter.GaussianBlur(radius=max(4, img.width // 160)))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True)
        return buf.getvalue()
    except Exception:
        return None
