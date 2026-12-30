#!/usr/bin/env python3
"""WorkTime employee app v1.0

Runs on each employee computer and sends a daily work report to the company Google Sheet
(Google Apps Script web app). No own server needed.

Records (per local calendar day):
  PC on, Active, Idle, Breaks, Start/End   from "seconds since last keyboard/mouse input"
  Activity %                               share of 10-second checks with keyboard/mouse input
  Apps / Websites / Windows                app and window title in front (website = from browser tab title)
  Screenshots (admin can switch off)       every N minutes at a random moment, only while active
Never records keystrokes, typed text or passwords.
Settings (screenshots on/off, interval, blur, titles, idle limit, upload interval) come from the
Sheet's "Settings" tab, so the admin can change them without reinstalling.
"""
import argparse
import base64
import hashlib
import json
import os
import platform
import random
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

import wt_platform as plat
from wt_day import Day

VERSION = "1.0"
APP = "WorkTime"
DATA_DIR = Path(os.environ.get("WORKTIME_HOME", Path.home() / ".worktime"))
# Test hook: shrink a "minute" to a few seconds. All minute-based settings scale with it.
MINUTE = int(os.environ.get("WORKTIME_BUCKET_SECONDS", "60"))
POLL = max(1, min(10, MINUTE // 6))
KEEP_DAYS = 60
RESEND_DAYS = 14
MAX_PENDING_SHOTS = 300

DEFAULTS = {
    "idle_minutes": 5,          # no keyboard/mouse for this long = idle / break
    "titles": True,             # record window titles and websites (False = app names only)
    "screenshots": True,
    "screenshot_minutes": 10,
    "blur": False,              # blur screenshots
    "notify_screenshot": True,  # tell the employee when a screenshot was taken
    "upload_minutes": 10,
}


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def fmt_minutes(m):
    m = int(round(m or 0))
    return f"{m // 60}h {m % 60:02d}m"


class Tracker:
    def __init__(self, url, key, preset_settings):
        self.url, self.key = url, key
        self.lock = threading.Lock()
        self.settings = dict(DEFAULTS)
        self.settings.update({k: v for k, v in preset_settings.items() if k in DEFAULTS})
        self.settings.update(self._cached_settings())
        self.day = Day.load(DATA_DIR, MINUTE, time.strftime("%Y-%m-%d"))
        self.dirty, self.last_save = False, 0.0
        self.computer = socket.gethostname()
        self.user = plat.windows_user()
        self.name = plat.display_name()
        self.state = {"status": "starting", "app": "", "title": ""}
        self.last_sync = self.last_error = None
        self.on_change = None   # tray refresh
        self.notify = None      # tray notification
        self.wake = threading.Event()

    # ------------------------------------------------------------ settings
    def _cached_settings(self):
        try:
            return json.loads((DATA_DIR / "settings.json").read_text())
        except Exception:
            return {}

    def apply_settings(self, s):
        if not isinstance(s, dict):
            return
        clean = {}
        for k, default in DEFAULTS.items():
            if k not in s or s[k] in (None, ""):
                continue
            v = s[k]
            try:
                if isinstance(default, bool):
                    v = v if isinstance(v, bool) else str(v).strip().lower() in ("true", "yes", "1", "on")
                else:
                    v = max(1, float(v))
            except (TypeError, ValueError):
                continue
            clean[k] = v
        if clean and any(self.settings.get(k) != v for k, v in clean.items()):
            self.settings.update(clean)
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            (DATA_DIR / "settings.json").write_text(json.dumps(clean))
            log(f"settings from sheet: {clean}")

    def idle_limit(self):
        """Idle limit in real minutes (MINUTE is shrunk only in tests)."""
        return self.settings["idle_minutes"] * MINUTE / 60

    # ------------------------------------------------------------ sampling
    def bucket_of(self, t):
        lt = time.localtime(t)
        return time.strftime("%Y-%m-%d", lt), (lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec) // MINUTE

    def sample(self):
        now = time.time()
        date, b = self.bucket_of(now)
        idle = plat.idle_seconds()
        recent = idle is not None and idle < POLL * 3
        fg = plat.foreground() if recent else None
        if fg and not self.settings["titles"]:
            fg = (fg[0], "")
        with self.lock:
            if date != self.day.date:
                self.day.save()
                self.day = Day.load(DATA_DIR, MINUTE, date)
                self.wake.set()
            d = self.day
            new_bucket = b not in d.on
            d.on.add(b)
            p = d.polls.setdefault(b, [0, 0])
            p[1] += 1
            if idle is not None and idle < POLL + 1:
                p[0] += 1
            if recent:
                d2, b2 = self.bucket_of(now - idle)
                if d2 != date:
                    b2 = b
                d.inputs.add(b2)
                if fg and b2 not in d.fg:
                    d.fg[b2] = list(fg)
            self.dirty = True
            if new_bucket or now - self.last_save > 60:
                d.save()
                self.dirty, self.last_save = False, now
            limit = self.settings["idle_minutes"] * MINUTE
            status = "active" if (idle is not None and idle < limit) else ("idle" if idle is not None else "unknown")
            self.state = {"status": status, "app": fg[0] if fg else self.state.get("app", ""),
                          "title": fg[1] if fg else self.state.get("title", "")}
        if new_bucket and self.on_change:
            self.on_change()

    def run_sampler(self):
        while True:
            try:
                self.sample()
            except Exception as e:
                log(f"sample error: {e}")
            time.sleep(POLL)

    # ------------------------------------------------------------ screenshots
    def run_screenshots(self):
        """One screenshot per interval, at a random moment, only if the user is active."""
        slot_start = time.time()
        while True:
            interval = self.settings["screenshot_minutes"] * MINUTE
            at = slot_start + random.uniform(0.1, 0.9) * interval
            time.sleep(max(1, at - time.time()))
            slot_start += interval
            if time.time() - slot_start > interval:  # computer slept: realign
                slot_start = time.time()
            try:
                if self.settings["screenshots"]:
                    self.take_screenshot()
            except Exception as e:
                log(f"screenshot error: {e}")

    def take_screenshot(self):
        idle = plat.idle_seconds()
        if idle is None or idle > self.settings["idle_minutes"] * MINUTE:
            return
        jpg = plat.screenshot_jpeg(blur=self.settings["blur"])
        if not jpg:
            return
        now = time.time()
        date, b = self.bucket_of(now)
        with self.lock:
            win = range(max(0, b - int(self.settings["screenshot_minutes"])), b + 1)
            act = self.day.activity_pct(win)
            app, title = self.state.get("app", ""), self.state.get("title", "")
        shots = DATA_DIR / "shots"
        shots.mkdir(parents=True, exist_ok=True)
        pending = sorted(shots.glob("*.jpg"))
        for old in pending[:max(0, len(pending) - MAX_PENDING_SHOTS + 1)]:
            old.unlink(missing_ok=True)
            old.with_suffix(".json").unlink(missing_ok=True)
        stem = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{random.randint(0, 9999):04d}"
        (shots / f"{stem}.jpg").write_bytes(jpg)
        (shots / f"{stem}.json").write_text(json.dumps({
            "date": date, "time": time.strftime("%H:%M", time.localtime(now)), "app": app,
            "title": title if self.settings["titles"] else "", "activity_pct": act}))
        if self.settings["notify_screenshot"] and self.notify:
            self.notify("Screenshot taken")
        self.wake.set()

    # ------------------------------------------------------------ upload
    def post(self, data):
        body = json.dumps(dict(data, key=self.key)).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, method="POST", headers={
            "Content-Type": "text/plain;charset=utf-8", "User-Agent": f"{APP}/{VERSION}"})
        # Google Apps Script answers a POST with a redirect; urllib follows it with GET, as required.
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode("utf-8", "replace")
        try:
            res = json.loads(text)
        except ValueError:
            raise RuntimeError("Unexpected reply (check the web app URL and that access is 'Anyone')")
        if not res.get("ok"):
            raise RuntimeError(res.get("error") or "Sheet rejected the data")
        self.apply_settings(res.get("settings"))
        return res

    def identity(self):
        return {"employee": self.name, "computer": self.computer, "user": self.user, "version": VERSION}

    def day_payload(self, day, today):
        s = day.summary(self.idle_limit(), self.settings["titles"])
        s.update(self.identity(), type="day", idle_limit_min=self.settings["idle_minutes"])
        if today:
            s["now"] = dict(self.state)
        return s

    def sync(self):
        ok = True
        days_dir = DATA_DIR / "days"
        dates = sorted(p.stem for p in days_dir.glob("*.json")) if days_dir.exists() else []
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - RESEND_DAYS * 86400))
        for date in [d for d in dates if d >= cutoff]:
            with self.lock:
                today = date == self.day.date
                day = self.day if today else Day.load(DATA_DIR, MINUTE, date)
                data = self.day_payload(day, today)
            h = hashlib.sha256(json.dumps({k: v for k, v in data.items() if k != "now"}, sort_keys=True).encode()).hexdigest()[:16]
            if h == day.sent_hash and not today:
                continue
            try:
                self.post(data)
                with self.lock:
                    day.sent_hash = h
                    day.save()
                self.last_sync, self.last_error = time.time(), None
            except Exception as e:
                self.last_error = str(e)[:200]
                log(f"upload failed for {date}: {self.last_error}")
                return False
        # screenshots, oldest first
        shots = DATA_DIR / "shots"
        for jpg in sorted(shots.glob("*.jpg"))[:30] if shots.exists() else []:
            meta_p = jpg.with_suffix(".json")
            try:
                meta = json.loads(meta_p.read_text())
            except Exception:
                meta = {}
            data = dict(meta, **self.identity(), type="shot",
                        image_b64=base64.b64encode(jpg.read_bytes()).decode("ascii"))
            try:
                self.post(data)
                jpg.unlink(missing_ok=True)
                meta_p.unlink(missing_ok=True)
            except Exception as e:
                self.last_error = str(e)[:200]
                log(f"screenshot upload failed: {self.last_error}")
                ok = False
                break
        return ok

    def run_uploader(self):
        while True:
            try:
                self.sync()
                self.cleanup()
            except Exception as e:
                log(f"sync error: {e}")
            if self.on_change:
                self.on_change()
            wait = int(os.environ.get("WORKTIME_UPLOAD_SECONDS") or self.settings["upload_minutes"] * 60)
            self.wake.wait(wait)
            self.wake.clear()

    def cleanup(self):
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - KEEP_DAYS * 86400))
        for p in (DATA_DIR / "days").glob("*.json"):
            if p.stem < cutoff:
                p.unlink(missing_ok=True)

    # ------------------------------------------------------------ views for the employee
    def today_summary(self):
        with self.lock:
            return self.day.summary(self.idle_limit(), self.settings["titles"])

    def today_text(self):
        s = self.today_summary()
        if not s["start"]:
            return "Today: no activity yet"
        return f"Today: active {fmt_minutes(s['active_min'])} (since {s['start']})"

    def sync_text(self):
        if self.last_error:
            return "Not sent yet (will retry)"
        if self.last_sync:
            return "Report sent at " + time.strftime("%H:%M", time.localtime(self.last_sync))
        return "Sending report..."

    def apps_text(self):
        s = self.today_summary()
        if not s["apps"]:
            return "No activity yet today."
        lines = [f"Active {fmt_minutes(s['active_min'])}, idle {fmt_minutes(s['idle_min'])}, "
                 f"activity {s['activity_pct'] if s['activity_pct'] is not None else '-'}%", "", "Apps:"]
        lines += [f"  {a}: {fmt_minutes(m)}" for a, m in s["apps"][:10]]
        if s["sites"]:
            lines += ["", "Websites:"] + [f"  {a}: {fmt_minutes(m)}" for a, m in s["sites"][:10]]
        return "\n".join(lines)

    def week_text(self):
        out = []
        for i in range(6, -1, -1):
            date = time.strftime("%Y-%m-%d", time.localtime(time.time() - i * 86400))
            with self.lock:
                day = self.day if date == self.day.date else Day.load(DATA_DIR, MINUTE, date)
                s = day.summary(self.idle_limit(), self.settings["titles"])
            out.append(f"{date}   {s['start']}-{s['end']}   active {fmt_minutes(s['active_min'])}   "
                       f"idle {fmt_minutes(s['idle_min'])}" if s["start"] else f"{date}   no activity")
        return "\n".join(out)


# ---------------------------------------------------------------- tray
def make_icon(ok=True, size=64):
    from PIL import Image, ImageDraw
    color = (37, 99, 235, 255) if ok else (120, 128, 140, 255)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 64
    d.ellipse([4 * s, 4 * s, 60 * s, 60 * s], fill=color)
    d.ellipse([10 * s, 10 * s, 54 * s, 54 * s], fill=(255, 255, 255, 255))
    d.line([32 * s, 32 * s, 32 * s, 16 * s], fill=color, width=max(2, int(5 * s)))
    d.line([32 * s, 32 * s, 44 * s, 38 * s], fill=color, width=max(2, int(5 * s)))
    return img


def show_message(title, text):
    try:
        if platform.system() == "Windows":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, title, 0x40 | 0x40000)
            return
        if platform.system() == "Darwin":
            import subprocess
            esc = lambda v: '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
            subprocess.run(["osascript", "-e", f'display dialog {esc(text)} with title {esc(title)} buttons {{"OK"}}'], timeout=600)
            return
    except Exception:
        pass
    print(title + "\n" + text)


ABOUT = (f"{APP} {VERSION}\n\nYour employer uses {APP} to record working time on this computer:\n"
         "- when the computer is on, and when the keyboard or mouse is in use (active / idle / breaks)\n"
         "- which app and window is in front, including browser tab titles (websites)\n"
         "- screenshots at random moments while you are active, if switched on by your employer\n\n"
         "It does NOT record keystrokes, typed text or passwords.\n"
         "Use 'Show my day' to see what is recorded today.")


def run_tray(tracker, start_threads):
    import pystray
    M = pystray.MenuItem

    def popup(title, fn):
        return lambda *_: threading.Thread(target=lambda: show_message(title, fn()), daemon=True).start()

    icon = pystray.Icon(APP, make_icon(False), APP, menu=pystray.Menu(
        M(lambda _: tracker.today_text(), None, enabled=False),
        M(lambda _: tracker.sync_text(), None, enabled=False),
        pystray.Menu.SEPARATOR,
        M("Show my day", popup(f"{APP}: today", tracker.apps_text), default=True),
        M("Show my last 7 days", popup(f"{APP}: last 7 days", tracker.week_text)),
        M(f"About {APP}", popup(APP, lambda: ABOUT)),
    ))
    state = {"ok": None}

    def refresh():
        ok = tracker.last_error is None and tracker.last_sync is not None
        if ok != state["ok"]:
            state["ok"] = ok
            icon.icon = make_icon(ok)
        icon.title = f"{APP}: {tracker.today_text()}"[:63]
        try:
            icon.update_menu()
        except Exception:
            pass

    def notify(text):
        try:
            icon.notify(text, APP)
        except Exception:
            pass
    tracker.on_change, tracker.notify = refresh, notify

    def setup(ic):
        ic.visible = True
        start_threads()
        refresh()
    icon.run(setup=setup)


# ---------------------------------------------------------------- plumbing
def app_dir():
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def load_preset():
    preset = {}
    try:
        import worktime_preset  # generated by build_agent.py, not in git
        preset.update(worktime_preset.PRESET)
    except Exception:
        pass
    try:
        preset.update(json.loads((app_dir() / "worktime.json").read_text(encoding="utf-8-sig")))
    except Exception:
        pass
    return preset


def redirect_output_to_log():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lp = DATA_DIR / "worktime.log"
    try:
        if lp.exists() and lp.stat().st_size > 1_000_000:
            os.replace(lp, DATA_DIR / "worktime.old.log")
    except OSError:
        pass
    sys.stdout = sys.stderr = open(lp, "a", encoding="utf-8", buffering=1)


_lock = None


def single_instance():
    global _lock
    if platform.system() == "Windows":
        import ctypes
        _lock = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\WorkTimeAgent")
        return ctypes.windll.kernel32.GetLastError() != 183
    import fcntl
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _lock = open(DATA_DIR / "worktime.lock", "w")
    try:
        fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def ensure_macos_autostart():
    if platform.system() != "Darwin" or not getattr(sys, "frozen", False):
        return
    plist = Path.home() / "Library/LaunchAgents/com.worktime.agent.plist"
    body = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.worktime.agent</string>
<key>ProgramArguments</key><array><string>{sys.executable}</string></array>
<key>RunAtLoad</key><true/>
</dict></plist>
"""
    try:
        if not plist.exists() or plist.read_text() != body:
            plist.parent.mkdir(parents=True, exist_ok=True)
            plist.write_text(body)
    except OSError as e:
        log(f"auto-start setup failed: {e}")


def main():
    preset = load_preset()
    p = argparse.ArgumentParser(description=f"{APP} employee app")
    p.add_argument("--url", default=os.environ.get("WORKTIME_URL") or preset.get("url"), help="Google Apps Script web app URL")
    p.add_argument("--key", default=os.environ.get("WORKTIME_KEY") or preset.get("key"), help="Same as SECRET in Code.gs")
    p.add_argument("--tray", action="store_true")
    p.add_argument("--console", action="store_true")
    p.add_argument("--status", action="store_true", help="Print today and the last 7 days, then exit")
    p.add_argument("--sync-now", action="store_true", help="Send unsent data once, then exit")
    args = p.parse_args()

    packaged_gui = getattr(sys, "frozen", False) and platform.system() in ("Windows", "Darwin")
    tray = (args.tray or packaged_gui) and not (args.console or args.status or args.sync_now)
    if tray:
        redirect_output_to_log()
    if not args.url or not args.key:
        msg = f"{APP} is not set up on this computer. Please ask your admin for the {APP} installer."
        log(msg)
        if tray and platform.system() == "Windows":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, APP, 0x10)
        sys.exit(1)

    t = Tracker(args.url, args.key, preset)
    if args.status:
        print(t.apps_text() + "\n\nLast 7 days:\n" + t.week_text())
        return
    if args.sync_now:
        sys.exit(0 if t.sync() else 2)
    if not single_instance():
        log(f"{APP} is already running.")
        return
    if plat.IDLE_READER is None:
        log("Warning: cannot read keyboard/mouse activity here; only 'PC on' time will be recorded.")
    log(f"{APP} {VERSION} started for {t.name} ({t.user}@{t.computer}); settings {t.settings}")

    def start_threads():
        for fn in (t.run_sampler, t.run_uploader, t.run_screenshots):
            threading.Thread(target=fn, daemon=True).start()

    if tray:
        ensure_macos_autostart()
        try:
            run_tray(t, start_threads)
            return
        except Exception as e:
            log(f"Tray icon unavailable ({e}); running in background.")
    start_threads()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        log("Stopped.")


if __name__ == "__main__":
    main()
