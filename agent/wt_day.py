"""WorkTime day record v1.0

One JSON file per local calendar day. Time is kept in "buckets" (1 bucket = 1 minute in production).
  on      : buckets in which the app was running (PC on and signed in)
  inputs  : buckets in which keyboard/mouse input happened
  polls   : bucket -> [polls with input, all polls]  (for activity %)
  fg      : bucket -> [app, window title] first seen while the user was active
"""
import collections
import json
import os
from pathlib import Path

from wt_platform import BROWSERS, site_from_title


class Day:
    def __init__(self, data_dir, bucket_seconds, date, raw=None):
        raw = raw or {}
        self.data_dir = Path(data_dir)
        self.B = bucket_seconds
        self.date = date
        self.inputs = set(raw.get("input") or [])
        self.on = set(raw.get("on") or [])
        self.polls = {int(k): list(v) for k, v in (raw.get("polls") or {}).items()}
        self.fg = {int(k): list(v) for k, v in (raw.get("fg") or {}).items()}
        self.sent_hash = raw.get("sent_hash")

    @staticmethod
    def file(data_dir, date):
        return Path(data_dir) / "days" / f"{date}.json"

    @classmethod
    def load(cls, data_dir, bucket_seconds, date):
        try:
            raw = json.loads(cls.file(data_dir, date).read_text(encoding="utf-8"))
            if raw.get("bucket_seconds", bucket_seconds) != bucket_seconds:
                raw = {}
        except Exception:
            raw = {}
        return cls(data_dir, bucket_seconds, date, raw)

    def save(self):
        p = self.file(self.data_dir, self.date)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "date": self.date, "bucket_seconds": self.B, "input": sorted(self.inputs), "on": sorted(self.on),
            "polls": {str(k): v for k, v in sorted(self.polls.items())},
            "fg": {str(k): v for k, v in sorted(self.fg.items())},
            "sent_hash": self.sent_hash,
        }), encoding="utf-8")
        os.replace(tmp, p)

    # ------------------------------------------------------------ helpers
    def hhmm(self, b):
        s = b * self.B
        return f"{s // 3600:02d}:{(s % 3600) // 60:02d}"

    def periods(self, idle_minutes):
        """Active periods: input buckets merged when the gap is within the idle limit."""
        limit = max(1, int(round(idle_minutes * 60 / self.B)))
        out = []
        for b in sorted(self.inputs):
            if out and b - out[-1][1] <= limit:
                out[-1][1] = b
            else:
                out.append([b, b])
        return out

    def activity_pct(self, buckets):
        i = t = 0
        for b in buckets:
            p = self.polls.get(b)
            if p:
                i += p[0]
                t += p[1]
        return round(100 * i / t) if t else None

    # ------------------------------------------------------------ summary
    def summary(self, idle_minutes, titles=True):
        to_min = self.B / 60
        per = self.periods(idle_minutes)
        active = [b for s, e in per for b in range(s, e + 1)]
        active_set = set(active)
        on_count = max(len(self.on), len(active_set))

        # What was in front during each active bucket (gap buckets inherit the last seen window)
        owner = {}
        fg_sorted = sorted(self.fg)
        for s, e in per:
            prev = [b for b in fg_sorted if b <= s]
            cur = self.fg[prev[-1]] if prev else None
            for b in range(s, e + 1):
                if b in self.fg:
                    cur = self.fg[b]
                owner[b] = cur or ["Unknown", ""]

        apps, sites, wins = collections.Counter(), collections.Counter(), collections.Counter()
        for b, (app, title) in owner.items():
            apps[app] += 1
            if titles:
                if app in BROWSERS:
                    sites[site_from_title(title)] += 1
                wins[f"{app}: {title}" if title else app] += 1

        # Breaks = idle gaps between active periods
        breaks = [[self.hhmm(per[i][1] + 1), self.hhmm(per[i + 1][0]),
                   round((per[i + 1][0] - per[i][1] - 1) * to_min, 1)] for i in range(len(per) - 1)]

        # Hourly
        per_hour = 3600 // self.B
        hourly = []
        for h in range(24):
            hb = range(h * per_hour, (h + 1) * per_hour)
            on_h = [b for b in hb if b in self.on or b in active_set]
            if not on_h:
                continue
            act_h = [b for b in hb if b in active_set]
            top = collections.Counter(owner[b][0] for b in act_h).most_common(1)
            hourly.append([h, round(len(act_h) * to_min, 1), self.activity_pct(act_h), top[0][0] if top else ""])

        def top(counter, n):
            return [[k, round(v * to_min, 1)] for k, v in counter.most_common(n)]

        return {
            "date": self.date,
            "start": self.hhmm(per[0][0]) if per else "",
            "end": self.hhmm(per[-1][1] + 1) if per else "",
            "active_min": round(len(active_set) * to_min, 1),
            "idle_min": round((on_count - len(active_set)) * to_min, 1),
            "on_min": round(on_count * to_min, 1),
            "break_min": round(sum(x[2] for x in breaks), 1),
            "activity_pct": self.activity_pct(active),
            "periods": ", ".join(f"{self.hhmm(s)}-{self.hhmm(e + 1)}" for s, e in per),
            "breaks": breaks,
            "hourly": hourly,
            "apps": top(apps, 15),
            "sites": top(sites, 15),
            "windows": top(wins, 25),
        }
