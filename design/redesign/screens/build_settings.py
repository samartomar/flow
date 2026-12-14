"""Settings: a dialog over Flow Home (⌘,). Value + Change rows; keys recorded by pressing;
the microphone, languages, project and speech-model pickers. Writes screens/settings/*.html."""
from pathlib import Path

import build_home as H

HERE = Path(__file__).resolve().parent
OUT = HERE / "settings"
OUT.mkdir(exist_ok=True)
I, keys, meter = H.I, H.keys, H.meter

CSS = """
.scrimwin { position: fixed; inset: 0; background: rgb(36 33 28 / .32); display: grid; place-items: center; }
.sdlg { width: 820px; height: 640px; background: var(--sheet); border-radius: 14px; box-shadow: var(--elev-3); display: grid; grid-template-columns: 200px 1fr; overflow: hidden; }
.compact .sdlg { width: 760px; height: 600px; grid-template-columns: 180px 1fr; }
.snav { background: var(--canvas); border-right: 1px solid var(--line); padding: 16px 10px; display: flex; flex-direction: column; gap: 2px; }
.snav h2 { margin: 0 10px 12px; font: 600 16px/24px var(--font-ui); }
.snav a { display: flex; gap: 10px; align-items: center; height: 32px; padding: 0 10px; border-radius: 8px; color: var(--ink-2); text-decoration: none; font: 400 14px/20px var(--font-ui); }
.snav a.on { background: var(--sheet); color: var(--ink); font-weight: 500; box-shadow: var(--elev-1); }
.smain { display: flex; flex-direction: column; min-width: 0; }
.shead { display: flex; align-items: center; padding: 16px 20px 12px; }
.shead h3 { margin: 0; font: 600 18px/26px var(--font-ui); flex: 1; }
.sbody { flex: 1; overflow: hidden; padding: 2px 20px 20px; -webkit-mask-image: linear-gradient(180deg, #000 calc(100% - 28px), transparent); display: grid; gap: 18px; align-content: start; }
.sgroup h4 { margin: 0 0 8px; font: 500 13px/18px var(--font-ui); color: var(--ink-3); }
.sbody .rows .row .name { width: 150px; }
.pop { border-radius: 12px; background: var(--raised); box-shadow: var(--elev-3); padding: 8px; display: grid; gap: 2px; }
.pop .opt { display: grid; grid-template-columns: 22px 1fr auto; gap: 10px; align-items: center; padding: 9px 10px; border-radius: 8px; }
.pop .opt.on { background: var(--selected); }
.pop .opt .sub { display: block; font: var(--text-caption); color: var(--ink-3); }
.pop .opt .meter { height: 16px; }
.pop .opt.busy { color: var(--ink-3); }
.pop .foot { display: flex; gap: 8px; justify-content: space-between; align-items: center; padding: 8px 6px 2px; border-top: 1px solid var(--line); margin-top: 4px; }
.langs { display: grid; grid-template-columns: 1fr 1fr; gap: 2px 16px; }
.lang { display: flex; gap: 10px; align-items: center; height: 34px; padding: 0 8px; border-radius: 8px; }
.lang .box { width: 18px; height: 18px; border-radius: 5px; border: 1.4px solid var(--control-edge); display: grid; place-items: center; flex: none; }
.lang.on .box { background: var(--primary); border-color: var(--primary); color: var(--on-primary); }
.lang .sample { margin-left: auto; color: var(--ink-3); font: var(--text-caption); }
.searchbox { display: flex; gap: 8px; align-items: center; height: 36px; padding: 0 12px; border-radius: 8px; box-shadow: 0 0 0 1px var(--control-edge); color: var(--ink-3); }
.note-line { display: flex; gap: 8px; align-items: flex-start; color: var(--ink-2); }
.note-line .icon { color: var(--ink-3); margin-top: 2px; flex: none; }
.build { border-radius: 12px; box-shadow: 0 0 0 1px var(--line); padding: 16px; display: grid; gap: 10px; }
.build .top { display: flex; gap: 12px; align-items: center; }
.build .top b { font: 600 15px/22px var(--font-ui); }
.recorder.warn { border-style: solid; border-color: var(--needs-you-mark); background: var(--needs-you-tint); }
.recorder.warn .icon { color: var(--needs-you-mark); }
.projects .pr { display: grid; grid-template-columns: 20px 1fr auto; gap: 10px; align-items: center; padding: 10px 12px; border-radius: 8px; }
.projects .pr.on { background: var(--selected); }
.projects .pr .p { color: var(--ink-3); font: var(--text-caption); display: block; }
"""


def nav(active):
    items = [("every", "settings", "Every day"), ("keys", "keyboard", "Shortcuts"), ("speech", "models", "Speech"),
             ("agent", "terminal", "Agent and projects"), ("mac", "app", "This Mac"), ("data", "shield", "Your data")]
    return ('<nav class="snav"><h2>Settings</h2>' + "".join(
        f'<a class="{"on" if i == active else ""}" href="#">{I(ic)}{t}</a>' for i, ic, t in items) + "</nav>")


def row(name, value, sub="", ctrl=None, cls=""):
    c = ctrl if ctrl is not None else '<button class="btn btn-secondary sm">Change</button>'
    s = f'<span class="sub">{sub}</span>' if sub else ""
    return f'<div class="row {cls}"><span class="name">{name}</span><span class="value">{value}{s}</span>{c}</div>'


def switch(on=True):
    return f'<span class="switch-row"><span class="switch {"on" if on else ""}"></span><span class="state">{"On" if on else "Off"}</span></span>'


def dialog(active, title, body, compact=False, extra=""):
    close = f'<button class="icon-btn" aria-label="Close" title="Close  Esc">{I("close")}</button>'
    d = (f'<div class="scrimwin"><div class="sdlg">{nav(active)}<div class="smain"><div class="shead"><h3>{title}</h3>{close}</div>'
         f'<div class="sbody">{body}</div></div></div>{extra}</div>')
    home = H.home_default(compact, hover=None)
    return home.replace("</head>", f"<style>{CSS}</style></head>").replace("</body>", d + "</body>")


MIC = "MacBook Pro Microphone"
HINDI = "Hindi and Hinglish speech isn’t supported. English with an Indian accent is."
RECORD_ONLY = "Your answer is saved, but it doesn’t narrow detection yet."


def every_day(compact=False):
    body = ('<div class="sgroup"><h4>Listening</h4><div class="rows">'
            + row("Microphone", f'{MIC} {meter()}', "Prefers AirPods Pro when connected")
            + row("Languages", "English, Español", HINDI)
            + "</div></div>"
            '<div class="sgroup"><h4>Sending and sounds</h4><div class="rows">'
            + row("Send word", "Say “boom” to send a held draft", "“enter boom” also presses Enter")
            + row("Sounds", "A tick when Flow starts and stops listening", ctrl=switch(True))
            + row("Pause media", "Music and video pause while you talk", ctrl=switch(True))
            + row("Show the pill", "Keep it on screen when you’re not talking", ctrl=switch(True))
            + "</div></div>")
    return dialog("every", "Every day", body, compact)


def mic_picker(compact=False):
    opts = [
        (True, MIC, "Built in", [4, 7, 11, 6, 9, 5, 4, 4, 4]),
        (False, "AirPods Pro", "Connected · preferred when on", [3, 3, 3, 3, 3, 3, 3, 3, 3]),
        (False, "Studio USB Mic", "In use by another app", None),
    ]
    o = ""
    for on, name, sub, m in opts:
        busy = m is None
        right = (f'<span class="tag needs-you">{I("warning")} Busy</span>' if busy else meter(m, live=on))
        o += (f'<div class="opt {"on" if on else ""} {"busy" if busy else ""}"><span>{I("check") if on else ""}</span>'
              f'<span>{name}<span class="sub">{sub}</span></span>{right}</div>')
    pop = (f'<div class="pop" style="position:absolute;left:{350 if not compact else 320}px;top:{150 if not compact else 145}px;width:340px">'
           f'<div style="padding:4px 10px 6px;font-weight:500">Speak, and see which one hears you</div>{o}'
           f'<div class="foot"><span class="switch-row"><span class="switch on"></span><span class="state">Prefer AirPods when connected</span></span></div></div>')
    body = every_day(compact)
    return body.replace('</div></div></div></body>', pop + '</div></div></div></body>') if False else body.replace(
        '<div class="sbody">', '<div class="sbody" style="position:relative">', 1).replace("</body>", f'<div style="position:fixed;inset:0;pointer-events:none"><div style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:{820 if not compact else 760}px;height:{640 if not compact else 600}px">{pop}</div></div></body>')


def languages(compact=False):
    langs = [("English", "Hello", True), ("Español", "Hola", True), ("Deutsch", "Hallo", False), ("Français", "Bonjour", False),
             ("Italiano", "Ciao", False), ("Português", "Olá", False), ("Polski", "Cześć", False), ("Русский", "Привет", False),
             ("Українська", "Привіт", False), ("Nederlands", "Hallo", False), ("Svenska", "Hej", False), ("Čeština", "Ahoj", False)]
    ls = "".join(f'<div class="lang {"on" if on else ""}"><span class="box">{I("check") if on else ""}</span>{n}<span class="sample">{s}</span></div>' for n, s, on in langs)
    body = (f'<div class="searchbox">{I("search")} Search 25 languages</div>'
            '<div class="sgroup"><h4>Which languages do you speak?</h4>'
            f'<div class="langs">{ls}</div><button class="btn btn-secondary sm" style="margin-top:6px">Show 13 more {I("chevron-down")}</button></div>'
            f'<div class="note-line">{I("info")}<span>{HINDI}<br>{RECORD_ONLY}</span></div>'
            '<div style="display:flex;gap:8px;justify-content:flex-end"><button class="btn btn-secondary">Choose all 25</button><button class="btn btn-primary">Use these 2</button></div>')
    back = '<button class="btn btn-secondary sm" style="margin-right:10px">Every day</button>'
    return dialog("every", back + "Languages", body, compact)


def shortcuts(compact=False, state="list"):
    rec = {
        "list": "",
        "listening": f'<div class="recorder listening">{I("keyboard")}<span class="say">Hold the keys you want for Dictate <span class="caret"></span></span><button class="btn btn-secondary sm">Cancel</button></div>',
        "button-listening": f'<div class="recorder listening">{I("keyboard")}<span class="say">Hold keys, or press a mouse or headset button <span class="caret"></span></span><button class="btn btn-secondary sm">Cancel</button></div>',
        "button-recorded": f'<div class="recorder ok">{I("check")}<span class="say">Dictate is now <strong>Mouse side button (back)</strong>. Hold it to talk.</span><button class="btn btn-secondary sm">Undo</button></div>',
        "button-refused": f'<div class="recorder warn">{I("warning")}<span class="say"><strong>The right button opens menus.</strong> Use a side button, the middle button or a headset button.</span><button class="btn btn-primary sm">Try again</button></div>',
        "headset": f'<div class="recorder ok">{I("check")}<span class="say">Ask is now <strong>the call button on Jabra Evolve2</strong>. Hold it to ask.</span><button class="btn btn-secondary sm">Undo</button></div>',
        "refused": f'<div class="recorder warn">{I("warning")}<span class="say"><strong>VoiceOver uses ⌃ ⌥.</strong> Flow gives these up while VoiceOver runs.</span><button class="btn btn-primary sm">Try again</button></div>',
    }[state]
    body = (rec + '<div class="sgroup"><h4>Talking</h4><div class="rows">'
            + row("Dictate", ('<span class="kbd" style="padding:0 8px">Mouse side button (back)</span>' if state == "button-recorded" else keys("⌃", "⌘")),
                  "Hold to talk, tap for hands-free", cls="is-hover" if state != "list" else "")
            + row("Ask", ('<span class="kbd" style="padding:0 8px">Jabra Evolve2 · call button</span>' if state == "headset" else keys("⌃", "⌥", "⌘")), "Hold to ask")
            + "</div></div>"
            '<div class="sgroup"><h4>One press</h4><div class="rows">'
            + row("Paste last", keys("⌥", "⇧", "Z"))
            + row("Refine what landed", keys("⌥", "⇧", "X"))
            + row("Open notes", keys("⌥", "⇧", "S"))
            + row("Send a held draft", keys("⌃", "⌥", "↩"))
            + "</div></div>"
            '<div class="sgroup"><h4>Refine as a style</h4><div class="rows">'
            + row("Prompt", keys("⌥", "⇧", "1"))
            + row("Email", keys("⌥", "⇧", "2"))
            + row("Chat message", '<span class="ink-3">No key</span>', ctrl='<button class="btn btn-secondary sm">Set key</button>')
            + "</div></div>")
    return dialog("keys", "Shortcuts", body, compact)


def speech(compact=False, downloading=False):
    st = (f'<div class="bar" style="max-width:320px"><i style="width:62%"></i></div><span class="t-caption">400 of 640 MB · you can dictate meanwhile</span>' if downloading
          else '<span class="t-caption">Installed · 640 MB on this Mac · runs on the GPU</span>')
    st = ('<div class="bar" style="max-width:320px;margin-top:6px"><i style="width:62%"></i></div><span class="t-caption">Downloading, 400 of 640 MB. You can dictate meanwhile.</span>' if downloading
          else '<span class="t-caption">Ready · 25 European languages</span>')
    body = ('<div class="rows">'
            + row("Recognition", "On this Mac. Your voice never leaves it.", ctrl='')
            + f'<div class="row"><span class="name">Model</span><span class="value">Parakeet<br>{st}</span>' + ('<button class="btn btn-secondary sm">Pause</button>' if downloading else '') + '</div>'
            + row("How well it hears you", "On the Dictate page", ctrl='<button class="btn btn-secondary sm">Open Dictate</button>')
            + "</div>")
    return dialog("speech", "Speech", body, compact)


def agent(compact=False, picker=False):
    allp = [("billing", "Used today", True), ("export-service", "Tuesday", False), ("notes-site", "21 Nov", False)]
    shown = [p for p in allp if p[0].startswith("bil")] if picker else allp
    projects = ('<div class="rows projects">' + "".join(
                f'<div class="pr {"on" if on else ""}">{I("folder")}<span>{n}<span class="p">{w}</span></span>{I("check") if on else ""}</div>' for n, w, on in shown)
                + ('' if picker else f'<div class="pr">{I("close")}<span>No project<span class="p">Ask answers about anything</span></span></div>') + '</div>')
    body = ('<div class="sgroup"><h4>Your agent</h4><div class="rows">'
            + row("Agent", f"Claude Code {I('check')}", "Found on this Mac · signed in", ctrl='<button class="btn btn-secondary sm">Change</button>')
            + row("Read answers aloud", "Speak Ask’s answers as they arrive", ctrl=switch(False))
            + "</div></div>"
            '<div class="sgroup"><h4>Ask is about</h4>'
            + (f'<div class="searchbox" style="margin-bottom:8px">{I("search")} bil<span class="caret" style="height:16px"></span></div>' if picker else "")
            + projects + f'<button class="btn btn-secondary sm" style="margin-top:8px">{I("plus")} Add a folder…</button></div>')
    return dialog("agent", "Agent and projects", body, compact)


def this_mac(compact=False, update=False):
    seg = '<div class="seg"><button>Light</button><button>Dark</button><button class="on">Match the system</button></div>'
    body = ('<div class="sgroup"><h4>This Mac</h4><div class="rows">'
            + row("Open at login", "Start Flow when you log in", ctrl=switch(True))
            + row("Apps Flow ignores", "1Password, Keychain Access", "Flow never listens or pastes there")
            + row("Look", "", ctrl=seg)
            + row("Text size", "100%")
            + (row("Updates", "Flow 0.9.3 is available", "Download and install the update to use it.", ctrl='<button class="btn btn-primary sm">Download</button>') if update
               else row("Updates", "Flow 0.9.2", ctrl='<button class="btn btn-secondary sm">Check now</button>'))
            + "</div></div>")
    return dialog("mac", "This Mac", body, compact)


def your_data(compact=False):
    body = ('<div class="sgroup"><h4>Your data</h4><div class="rows">'
            + row("History", "Kept 30 days", ctrl='<button class="btn btn-secondary sm">Change</button>')
            + row("What leaves this Mac", "Text for Refine and Ask goes to Claude Code. Your voice never leaves.", ctrl='<button class="btn btn-secondary sm">See it</button>')
            + row("Setup report", "What Flow saw, to share when asking for help", ctrl='<button class="btn btn-secondary sm">Copy report…</button>')
            + row("Start over", "Forget history, corrections or voice tuning", ctrl='<button class="btn btn-destructive sm">Start over…</button>')
            + "</div></div>")
    return dialog("data", "Your data", body, compact)


STATES = {
    "1-every-day": every_day,
    "2-microphone": mic_picker,
    "3-languages": languages,
    "4-shortcuts": shortcuts,
    "5-recorder-listening": lambda compact=False: shortcuts(compact, "listening"),
    "6-recorder-refused": lambda compact=False: shortcuts(compact, "refused"),
    "6b-button-listening": lambda compact=False: shortcuts(compact, "button-listening"),
    "6c-button-recorded": lambda compact=False: shortcuts(compact, "button-recorded"),
    "6d-button-refused": lambda compact=False: shortcuts(compact, "button-refused"),
    "6e-headset-recorded": lambda compact=False: shortcuts(compact, "headset"),
    "7-speech": speech,
    "8-speech-downloading": lambda compact=False: speech(compact, True),
    "9-agent-projects": agent,
    "10-project-picker": lambda compact=False: agent(compact, True),
    "11-this-mac": this_mac,
    "12-your-data": your_data,
    "13-update-ready": lambda compact=False: this_mac(compact, True),
}

if __name__ == "__main__":
    for name, fn in STATES.items():
        (OUT / f"{name}.html").write_text(fn(), encoding="utf-8")
    (OUT / "1-every-day-1024.html").write_text(every_day(True), encoding="utf-8")
    print(len(STATES) + 1, "files")
