"""Fake a user on an X display: an active window (with title + pid) and mouse movement."""
import os, sys, time
from Xlib import X, Xatom, display
from pynput.mouse import Controller
d = display.Display(); root = d.screen().root
A = lambda n: d.intern_atom(n)
def window(title, pid):
    w = root.create_window(0, 0, 200, 100, 0, d.screen().root_depth)
    w.change_property(A("_NET_WM_NAME"), A("UTF8_STRING"), 8, title.encode())
    w.change_property(A("_NET_WM_PID"), Xatom.CARDINAL, 32, [pid])
    return w
def activate(w):
    root.change_property(A("_NET_ACTIVE_WINDOW"), Xatom.WINDOW, 32, [w.id]); d.flush()
mouse = Controller()
def work(seconds):
    end = time.time() + seconds
    while time.time() < end:
        x, y = mouse.position; mouse.position = ((x + 37) % 1200, (y + 23) % 700); time.sleep(0.5)
# pids of real processes so /proc/<pid>/comm resolves; names are mapped via FRIENDLY
chrome = window("Funny cats - YouTube - Google Chrome", int(sys.argv[1]))
excel = window("Invoice.xlsx - Excel", int(sys.argv[2]))
activate(chrome); work(30)        # ~5 "minutes" on YouTube
activate(excel); work(30)         # ~5 "minutes" in Excel
print("idle now", flush=True); time.sleep(60)   # ~10 "minutes" idle -> break
activate(excel); work(12)         # back to work ~2 "minutes"
print("done", flush=True)
