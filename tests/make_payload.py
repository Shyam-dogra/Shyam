"""Build a real 'day' payload with the agent's own code (for the sheet tests)."""
import json, sys, tempfile
sys.path.insert(0, "agent")
from wt_day import Day
d = Day(tempfile.mkdtemp(), 60, "2026-12-30")
for m in list(range(540, 571)) + list(range(574, 601)) + list(range(641, 661)): d.inputs.add(m)
for m in range(535, 671): d.on.add(m); d.polls[m] = [3 if m in d.inputs else 0, 6]
for m in range(540, 600): d.fg[m] = ["Google Chrome", "Funny cats - YouTube - Google Chrome"] if m < 560 else ["Excel", "Invoice.xlsx - Excel"]
for m in range(641, 661): d.fg[m] = ["Google Chrome", "Inbox - Gmail - Google Chrome"]
s = d.summary(5)
s.update(type="day", employee=sys.argv[1], computer=sys.argv[2], user=sys.argv[3], version="1.0",
         now={"status": "active", "app": "Excel", "title": "Invoice.xlsx - Excel"})
print(json.dumps(s))
