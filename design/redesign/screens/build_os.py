"""Flow.app's menu-bar health light and menus, the Windows notification-area icon and menu,
and notifications on both OSes (P2, the failure ladder). Writes screens/os/*.html."""
from pathlib import Path

import build_home as H

HERE = Path(__file__).resolve().parent
OUT = HERE / "os"
OUT.mkdir(exist_ok=True)
I = H.I

CSS = """
html, body { height: 100%; } body { overflow: hidden; }
.desk { position: relative; width: 100vw; height: 100vh; overflow: hidden; background: radial-gradient(120% 90% at 30% 10%, #E9E3DA, #CFC7BC); }
.mbar { position: absolute; left: 0; right: 0; top: 0; height: 30px; background: rgb(246 243 238 / .86); backdrop-filter: blur(20px);
        display: flex; align-items: center; gap: 18px; padding: 0 16px; font: 500 13px/18px -apple-system, var(--font-ui); color: #1C1B19; box-shadow: 0 1px 0 rgb(0 0 0 / .08); }
.mbar .sp { flex: 1; }
.mbar .ext { width: 28px; height: 22px; border-radius: 5px; display: grid; place-items: center; color: #1C1B19; position: relative; }
.mbar .ext.open { background: rgb(0 0 0 / .1); }
.mbar .ext .badge { position: absolute; right: 2px; bottom: 2px; width: 8px; height: 8px; border-radius: 50%; background: #1C1B19; box-shadow: 0 0 0 1.5px #F6F3EE; }
.mbar .clock { font-variant-numeric: tabular-nums; }
.mmenu { position: absolute; top: 34px; width: 300px; background: rgb(250 248 245 / .96); border-radius: 10px; padding: 5px;
         box-shadow: 0 0 0 .5px rgb(0 0 0 / .2), 0 12px 32px rgb(0 0 0 / .2); font: 13px/18px var(--font-ui); color: #1C1B19; }
.mmenu .mi { display: flex; align-items: center; gap: 8px; height: 24px; padding: 0 9px; border-radius: 5px; white-space: nowrap; }
.mmenu .mi .tx { overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.mmenu .mi.hl { background: #2F6FEB; color: #fff; }
.mmenu .mi .k { margin-left: auto; color: #8A857E; } .mmenu .mi.hl .k { color: #DCE6FB; }
.mmenu .mi .ic { width: 16px; display: grid; place-items: center; }
.mmenu .sep { height: 1px; background: rgb(0 0 0 / .1); margin: 5px 9px; }
.mmenu .status { padding: 6px 9px 4px; display: grid; gap: 2px; }
.mmenu .status b { font-weight: 600; display: flex; gap: 6px; align-items: center; }
.mmenu .status span { color: #6E6961; font-size: 12px; }
.mmenu .problem { padding: 6px 9px 4px; display: grid; gap: 2px; }
.mmenu .problem b { display: flex; gap: 6px; align-items: center; }
.mmenu .problem b { font-weight: 600; } .mmenu .problem span { color: #5E5850; font-size: 12px; }
.cap { position: absolute; font: 12px/16px var(--font-ui); color: #5E5850; }
.legend { position: absolute; left: 40px; top: 70px; display: grid; gap: 14px; }
.legend .l { display: flex; gap: 14px; align-items: center; font: 14px/20px var(--font-ui); color: #3A3631; }
.legend .chip { width: 36px; height: 26px; border-radius: 6px; background: rgb(246 243 238 / .9); box-shadow: 0 0 0 1px rgb(0 0 0 / .08); display: grid; place-items: center; color: #1C1B19; position: relative; }
.legend .chip .badge { position: absolute; right: 5px; bottom: 4px; width: 7px; height: 7px; border-radius: 50%; background: #1C1B19; box-shadow: 0 0 0 1.5px #F6F3EE; }
.legend .chip.dark { background: #2A2A2C; color: #F2F2F2; } .legend .chip.dark .badge { background: #F2F2F2; box-shadow: 0 0 0 1.5px #2A2A2C; }
/* Windows */
.wdesk { background: linear-gradient(160deg, #DAD7E8, #C9CFE0); }
.taskbar { position: absolute; left: 0; right: 0; bottom: 0; height: 48px; background: rgb(243 243 243 / .9); backdrop-filter: blur(20px); box-shadow: 0 -1px 0 rgb(0 0 0 / .08);
           display: flex; align-items: center; justify-content: flex-end; gap: 4px; padding: 0 12px; font: 12px/16px 'Segoe UI', var(--font-ui); color: #1B1B1B; }
.taskbar .ti { width: 32px; height: 40px; display: grid; place-items: center; border-radius: 4px; position: relative; color: #1B1B1B; }
.taskbar .ti.open { background: rgb(0 0 0 / .06); }
.taskbar .ti .ov { position: absolute; right: 4px; bottom: 9px; width: 10px; height: 10px; border-radius: 50%; display: grid; place-items: center; font-size: 8px; font-weight: 700; color: #fff; }
.taskbar .ti .ov.warn { background: #C25E00; } .taskbar .ti .ov.err { background: #C42B1C; }
.taskbar .clock { text-align: right; padding: 0 8px; }
.wmenu { position: absolute; right: 80px; bottom: 56px; width: 280px; background: #F9F9F9; border-radius: 8px; padding: 4px;
         box-shadow: 0 0 0 1px rgb(0 0 0 / .08), 0 8px 24px rgb(0 0 0 / .16); font: 14px/20px 'Segoe UI', var(--font-ui); color: #1B1B1B; }
.wmenu .mi { display: flex; align-items: center; gap: 12px; height: 32px; padding: 0 12px; border-radius: 4px; }
.wmenu .mi.hl { background: rgb(0 0 0 / .05); } .wmenu .mi .k { margin-left: auto; color: #6B6B6B; font-size: 12px; }
.wmenu .sep { height: 1px; background: rgb(0 0 0 / .08); margin: 4px 0; }
.wmenu .problem { padding: 8px 12px 4px; display: grid; gap: 2px; }
.wmenu .problem b { display: flex; gap: 8px; align-items: center; } .wmenu .problem b { font-weight: 600; } .wmenu .problem span { color: #5D5D5D; font-size: 12px; }
.wtip { position: absolute; right: 70px; bottom: 56px; background: #F9F9F9; border-radius: 6px; padding: 6px 10px; box-shadow: 0 0 0 1px rgb(0 0 0 / .08), 0 4px 12px rgb(0 0 0 / .12);
        font: 12px/16px 'Segoe UI', var(--font-ui); color: #1B1B1B; }
/* notifications */
.mnote { position: absolute; right: 14px; top: 40px; width: 360px; background: rgb(246 244 240 / .92); backdrop-filter: blur(24px); border-radius: 16px; padding: 12px 14px;
         box-shadow: 0 0 0 .5px rgb(0 0 0 / .15), 0 10px 30px rgb(0 0 0 / .15); display: grid; grid-template-columns: 34px 1fr; gap: 4px 10px; font: 13px/18px var(--font-ui); color: #1C1B19; }
.mnote .appic { width: 34px; height: 34px; border-radius: 8px; background: var(--base-pill-shell); color: #E6E8ED; display: grid; place-items: center; grid-row: span 2; }
.mnote b { font-weight: 600; } .mnote .t { color: #6E6961; font-size: 12px; float: right; font-weight: 400; }
.mnote .acts { grid-column: 2; display: flex; gap: 6px; margin-top: 6px; }
.mnote .acts button { height: 26px; padding: 0 12px; border-radius: 7px; border: 0; background: rgb(0 0 0 / .07); font: 500 12px/16px var(--font-ui); }
.wtoast { position: absolute; right: 12px; bottom: 60px; width: 364px; background: #F9F9F9; border-radius: 8px; padding: 14px 16px;
          box-shadow: 0 0 0 1px rgb(0 0 0 / .08), 0 8px 24px rgb(0 0 0 / .16); font: 14px/20px 'Segoe UI', var(--font-ui); color: #1B1B1B; display: grid; gap: 6px; }
.wtoast .h { display: flex; gap: 8px; align-items: center; font-size: 12px; color: #5D5D5D; }
.wtoast .h .ic { width: 16px; height: 16px; border-radius: 4px; background: var(--base-pill-shell); color: #E6E8ED; display: grid; place-items: center; }
.wtoast b { font-weight: 600; } .wtoast .acts { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-top: 6px; }
.wtoast .acts button { height: 32px; border-radius: 4px; border: 1px solid rgb(0 0 0 / .1); background: #FBFBFB; font: 14px/20px 'Segoe UI', var(--font-ui); }
.wtoast .acts button.p { background: #005FB8; color: #fff; border-color: #005FB8; }
"""

STATES_ICONS = [("voice", "Ready", "", "Everything works."), ("mic", "Listening", "", "While you hold the keys."),
                ("working", "Working", "", "Refine or Ask is with your agent."), ("warning", "Needs you", "", "Something to fix. The menu’s first line says what."),
                ("stopped", "Stopped", "", "Dictation has stopped.")]


def doc(title, body, win=False):
    return f"""<!doctype html><html lang="en" data-theme="light"><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="../../system/tokens.css"><link rel="stylesheet" href="../../system/components.css"><style>{CSS}</style></head>
<body>{H.SPRITE}<div class="desk {"wdesk" if win else ""}">{body}</div></body></html>"""


def mbar(icon="voice", open_=False, badge=False, extra="", clock="16:42"):
    return (f'<div class="mbar"><b></b><span>Terminal</span><span>Shell</span><span>Edit</span><span>View</span><span class="sp"></span>'
            f'<span class="ext">{I("bell")}</span><span class="ext {"open" if open_ else ""}" style="margin-right:-6px">{I(icon)}</span>{extra}'
            f'<span class="ext">{I("search")}</span><span class="clock">Fri 12 Dec {clock}</span></div>')

def legend():
    rows = "".join(
        f'<div class="l"><span class="chip">{I(ic)}{"<span class=badge></span>" if b else ""}</span>'
        f'<span class="chip dark">{I(ic)}{"<span class=badge></span>" if b else ""}</span><span><b style="font-weight:600">{n}</b> · {d}</span></div>'
        for ic, n, b, d in STATES_ICONS)
    return doc("Menu bar · health light", mbar() + f'<div class="legend">{rows}</div>')


def ready_menu():
    m = ('<div class="mmenu" style="right:178px">'
         f'<div class="status"><b>{I("voice")} Ready</b><span>MacBook Pro Microphone · Claude Code</span></div><div class="sep"></div>'
         '<div class="mi hl"><span class="ic"></span>Open Flow</div>'
         '<div class="mi"><span class="ic"></span>Open notes<span class="k">⌥⇧S</span></div>'
         '<div class="mi"><span class="ic"></span><span class="tx">Paste last: “Look at why the export job…”</span><span class="k">⌥⇧Z</span></div><div class="sep"></div>'
         f'<div class="mi"><span class="ic">{I("check")}</span>Show the pill</div>'
         f'<div class="mi"><span class="ic">{I("check")}</span>Hold a draft for Terminal</div>'
         '<div class="mi"><span class="ic"></span>Pin to Terminal</div>'
         '<div class="mi"><span class="ic"></span>Microphone<span class="k">›</span></div>'
         '<div class="mi"><span class="ic"></span>Hide the pill for an hour</div><div class="sep"></div>'
         '<div class="mi"><span class="ic"></span>Settings…<span class="k">⌘,</span></div>'
         '<div class="mi"><span class="ic"></span>Quit Flow<span class="k">⌘Q</span></div></div>')
    return doc("Menu bar · Ready", mbar(open_=True) + m)

def needs_menu():
    m = ('<div class="mmenu" style="right:178px">'
         f'<div class="problem"><b>{I("warning")} Your shortcut can’t reach Flow</b><span>Input Monitoring is off. Clicking the pill still works.</span></div>'
         '<div class="mi hl"><span class="ic"></span>Open Input Monitoring…</div>'
         '<div class="mi"><span class="ic"></span>Help: Flow isn’t in the list…</div><div class="sep"></div>'
         '<div class="mi"><span class="ic"></span>Open Flow</div>'
         '<div class="mi"><span class="ic"></span><span class="tx">Paste last: “Look at why the export job…”</span><span class="k">⌥⇧Z</span></div>'
         f'<div class="mi"><span class="ic">{I("check")}</span>Show the pill</div><div class="sep"></div>'
         '<div class="mi"><span class="ic"></span>Settings…<span class="k">⌘,</span></div>'
         '<div class="mi"><span class="ic"></span>Quit Flow<span class="k">⌘Q</span></div></div>')
    return doc("Menu bar · Needs you", mbar("warning", open_=True) + m)

def fixed():
    n = (f'<div class="mnote"><span class="appic">{I("voice")}</span><div><b>Flow</b><span class="t">now</span></div>'
         '<div><b>Your shortcut works again</b><br>Input Monitoring is on.</div></div>')
    return doc("Notification · Mac · fixed", mbar() + n)

def stopped_menu():
    m = ('<div class="mmenu" style="right:178px">'
         f'<div class="problem"><b>{I("stopped")} Dictation has stopped</b><span>It quit at 16:58.</span></div>'
         '<div class="mi hl"><span class="ic"></span>Restart dictation</div>'
         '<div class="mi"><span class="ic"></span>Report the crash…</div><div class="sep"></div>'
         '<div class="mi"><span class="ic"></span>Open Flow</div>'
         '<div class="mi"><span class="ic"></span>Settings…<span class="k">⌘,</span></div>'
         '<div class="mi"><span class="ic"></span>Quit Flow<span class="k">⌘Q</span></div></div>')
    return doc("Menu bar · Stopped", mbar("stopped", open_=True, clock="17:02") + m)

def mac_note():
    n = (f'<div class="mnote"><span class="appic">{I("voice")}</span><div><b>Flow</b><span class="t">now</span></div>'
         '<div><b>Your shortcut can’t reach Flow</b><br>Input Monitoring is off. Turn it on to use your shortcut.</div>'
         '<div class="acts"><button>Open Input Monitoring</button></div></div>')
    return doc("Notification · Mac · needs you", mbar("warning") + n)


def tray(state="ready", menu=True, tip=False):
    ov = {"ready": "", "needs": '<span class="ov warn">!</span>', "stopped": '<span class="ov err">×</span>'}[state]
    clock = "17:02" if state == "stopped" else "16:42"
    tb = (f'<div class="taskbar"><span class="ti">{I("chevron-up")}</span><span class="ti {"open" if menu else ""}">{I("voice")}{ov}</span>'
          f'<span class="ti">{I("speaker")}</span><span class="clock">{clock}<br>12/12/2026</span></div>')
    if tip:
        t = {"ready": "Flow: ready", "needs": "Flow: microphone blocked", "stopped": "Flow: dictation stopped"}[state]
        return doc(f"Notification area · tooltip · {state}", tb + f'<div class="wtip">{t}</div>', win=True)
    head = {"ready": f'<div class="problem"><b>{I("voice")} Ready</b><span>Microphone (Realtek) · Claude Code</span></div><div class="sep"></div>',
            "needs": f'<div class="problem"><b>{I("warning")} Microphone blocked</b><span>Windows privacy settings block it.</span></div><div class="mi hl">Open microphone settings</div><div class="sep"></div>',
            "stopped": f'<div class="problem"><b>{I("stopped")} Dictation has stopped</b><span>It quit at 16:58.</span></div><div class="mi hl">Restart dictation</div><div class="mi">Report the crash…</div><div class="sep"></div>'}[state]
    body = ('<div class="mi">Open notes<span class="k">Alt+Shift+S</span></div><div class="mi">Paste last<span class="k">Alt+Shift+Z</span></div>'
            '<div class="mi">✓  Show the pill</div><div class="mi">Microphone<span class="k">›</span></div><div class="mi">Hide the pill for an hour</div><div class="sep"></div>') if state != "stopped" else ""
    m = (f'<div class="wmenu">{head}<div class="mi {"hl" if state == "ready" else ""}">Open Flow</div>{body}'
         '<div class="mi">Settings</div><div class="mi">Quit Flow</div></div>')
    return doc(f"Notification area · menu · {state}", tb + m, win=True)

def win_toast():
    tb = (f'<div class="taskbar"><span class="ti">{I("chevron-up")}</span><span class="ti">{I("voice")}<span class="ov err">×</span></span>'
          f'<span class="ti">{I("speaker")}</span><span class="clock">17:02<br>12/12/2026</span></div>')
    t = (f'<div class="wtoast"><div class="h"><span class="ic">{I("voice")}</span>Flow</div><b>Dictation has stopped</b>'
         '<span>Holding your shortcut does nothing until it restarts.</span><div class="acts"><button>Report the crash…</button><button class="p">Restart dictation</button></div></div>')
    return doc("Notification · Windows · stopped", tb + t, win=True)


STATES = {
    "1-menubar-health-light": legend, "2-menubar-ready-menu": ready_menu, "3-menubar-needs-you": needs_menu,
    "4-menubar-fixed": fixed, "5-menubar-stopped": stopped_menu, "6-notification-mac": mac_note,
    "7-tray-menu-ready": tray, "8-tray-menu-needs-you": lambda: tray("needs"), "9-tray-menu-stopped": lambda: tray("stopped"),
    "10-tray-tooltip": lambda: tray("needs", menu=False, tip=True), "11-notification-windows": win_toast,
}

if __name__ == "__main__":
    for name, fn in STATES.items():
        (OUT / f"{name}.html").write_text(fn(), encoding="utf-8")
    print(len(STATES), "states")
