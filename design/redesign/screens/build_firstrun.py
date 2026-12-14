"""The first run: every step ends in a yes you answer by doing. Mac keys on a Mac.
Steps: Welcome · Permissions · Keys · Microphone · Languages · Practice · History · You're set.
Writes screens/firstrun/*.html."""
from pathlib import Path

import build_home as H

HERE = Path(__file__).resolve().parent
OUT = HERE / "firstrun"
OUT.mkdir(exist_ok=True)
I, keys, meter = H.I, H.keys, H.meter

STEPS = ["Welcome", "Permissions", "Keys", "Microphone", "Languages", "Style", "Practice", "History"]

CSS = """
html, body { height: 100%; } body { overflow: hidden; background: var(--canvas); }
.fr { height: 100vh; display: grid; grid-template-rows: auto 1fr auto; }
.frtop { display: flex; align-items: center; gap: 16px; padding: 16px 28px; }
.lights { display: flex; gap: 8px; } .lights i { width: 12px; height: 12px; border-radius: 50%; background: #E5554B; }
.lights i:nth-child(2) { background: #F0B53C; } .lights i:nth-child(3) { background: #5DBE4C; }
.brand { display: flex; align-items: center; gap: 8px; font: 600 15px/22px var(--font-ui); }
.brand .mark { width: 22px; height: 22px; border-radius: 6px; background: var(--base-pill-shell); color: #E6E8ED; display: grid; place-items: center; }
.steps { display: flex; gap: 4px; margin-left: 24px; }
.steps span { display: flex; align-items: center; gap: 6px; height: 28px; padding: 0 10px; border-radius: 14px; font: 500 13px/18px var(--font-ui); color: var(--ink-3); }
.steps span.done { color: var(--ink-2); } .steps span.done .icon { color: var(--hearing-mark); }
.steps span.on { background: var(--sheet); color: var(--ink); box-shadow: var(--elev-1); }
.skip { margin-left: auto; }
.frmain { display: grid; justify-items: center; align-content: start; padding: 72px 28px 8px; min-height: 0; }
.frcard { width: 720px; max-width: 100%; background: var(--sheet); border-radius: 16px; box-shadow: var(--elev-1); padding: 36px 40px; display: grid; gap: 20px; }
.frcard h1 { margin: 0; font: var(--text-page); letter-spacing: -.01em; }
.frcard .lede { margin: 0; color: var(--ink-2); font: var(--text-lead); max-width: 34em; }
.frfoot { display: flex; justify-content: space-between; align-items: center; padding-top: 8px; border-top: 1px solid var(--line); margin-top: 4px; padding-top: 16px; }

.modes { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
.mode { border-radius: 12px; box-shadow: 0 0 0 1px var(--line); padding: 16px; display: grid; gap: 8px; align-content: start; }
.mode .g { width: 34px; height: 34px; border-radius: 17px; background: var(--base-pill-shell); display: grid; place-items: center; }
.mode b { font: 600 15px/22px var(--font-ui); } .mode p { margin: 0; color: var(--ink-2); }
.perm { display: grid; grid-template-columns: 28px 1fr auto; gap: 12px; align-items: center; padding: 14px 0; border-top: 1px solid var(--line); }
.perm:first-child { border-top: 0; }
.perm .tick { width: 24px; height: 24px; border-radius: 12px; display: grid; place-items: center; box-shadow: 0 0 0 1.4px var(--line); }
.perm.done .tick { background: var(--hearing-mark); color: #fff; box-shadow: none; }
.perm.wait .tick { color: var(--waiting-mark); }
.perm b { font-weight: 500; display: block; } .perm span.s { color: var(--ink-3); font: var(--text-caption); }
.bigkeys { display: flex; gap: 10px; justify-content: center; padding: 18px 0 6px; }
.bigkeys .kbd { height: 56px; min-width: 96px; font-size: 16px; border-radius: 12px; border-bottom-width: 3px; gap: 4px; }
.answer { display: flex; gap: 8px; justify-content: center; }
.mics .opt { display: grid; grid-template-columns: 22px 1fr auto; gap: 12px; align-items: center; padding: 12px 14px; border-radius: 10px; box-shadow: 0 0 0 1px var(--line); margin-bottom: 8px; }
.mics .opt.on { box-shadow: 0 0 0 2px var(--ink); }
.mics .opt .s { color: var(--ink-3); font: var(--text-caption); display: block; }
.bigmeter { display: flex; gap: 4px; align-items: center; height: 48px; justify-content: center; }
.bigmeter i { width: 4px; border-radius: 2px; background: var(--hearing-mark); }
.langs { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px 16px; }
.lang { display: flex; gap: 10px; align-items: center; height: 34px; }
.lang .box { width: 18px; height: 18px; border-radius: 5px; border: 1.4px solid var(--control-edge); display: grid; place-items: center; }
.lang.on .box { background: var(--primary); border-color: var(--primary); color: var(--on-primary); }
.practice { border-radius: 12px; background: #1E1F22; padding: 16px 18px; font: 13px/21px var(--font-code); color: #A8ADB5; min-height: 120px; }
.practice .p { color: #6FD3A0; } .practice .c { display: inline-block; width: 8px; height: 16px; background: #A8ADB5; vertical-align: -3px; }
.practice .landed { color: #E6E8ED; }
.hint { display: flex; gap: 10px; align-items: center; color: var(--ink-2); }
.hint .icon { color: var(--ink-3); }
.choice { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.choice .c { border-radius: 12px; box-shadow: 0 0 0 1px var(--line); padding: 16px; display: grid; gap: 6px; }
.choice .c.on { box-shadow: 0 0 0 2px var(--ink); }
.choice.four { grid-template-columns: 1fr 1fr; }
.said-fr { display: grid; gap: 2px; padding: 10px 14px; border-radius: 10px; background: var(--sheet-sunken); box-shadow: 0 0 0 1px var(--line); color: var(--ink-2); }
.choice .c b { font-weight: 600; } .choice .c p { margin: 0; color: var(--ink-2); }
.ok { display: flex; gap: 10px; align-items: center; color: var(--hearing-text); font-weight: 500; }
.bad { display: flex; gap: 10px; align-items: flex-start; }
"""


def pillglyph(color, name):
    return f'<span class="g"><svg class="icon" style="color:{color};width:18px;height:18px"><use href="#i-{name}"/></svg></span>'


def frame(step, title, lede, body, primary="Continue", secondary=None, compact=False):
    css = CSS
    if step == 0:
        css = CSS.replace(".hint {", ".fr-name { display:grid; gap:6px; text-align:left; }\n"
                          ".fr-name .input { width:100%; }\n.hint {")
    st = ""
    for i, s in enumerate(STEPS):  # step == len(STEPS) means all done
        cls = "done" if i < step else ("on" if i == step else "")
        st += f'<span class="{cls}">{I("check") if i < step else ""}{s}</span>'
    sec = f'<button class="btn btn-secondary">{secondary}</button>' if secondary else "<span></span>"
    pri = f'<button class="btn btn-primary">{primary}</button>' if primary else ""
    return f"""<!doctype html><html lang="en" data-theme="light"><head><meta charset="utf-8"><title>Flow · first run · {STEPS[step] if step < len(STEPS) else "done"}</title>
<link rel="stylesheet" href="../../system/tokens.css"><link rel="stylesheet" href="../../system/components.css"><style>{css}</style></head>
<body>{H.SPRITE}<div class="fr"><div class="frtop"><div class="lights"><i></i><i></i><i></i></div>
<div class="brand"><span class="mark">{I("voice")}</span>Flow</div><div class="steps">{st}</div>
{'<button class="btn btn-secondary sm skip">Skip setup</button>' if step < len(STEPS) else ''}</div>
<div class="frmain"><div class="frcard"><div><h1>{title}</h1>{f'<p class="lede" style="margin-top:8px">{lede}</p>' if lede else ''}</div>{body}
<div class="frfoot">{sec}{pri}</div></div></div><div></div></div></body></html>"""


def welcome():
    import tokens
    P = tokens.PILL
    body = (f'<div class="modes"><div class="mode">{pillglyph(P["DICTATE"], "mic")}<b>Dictate</b><p>Talk, and your words land where you were typing.</p></div>'
            f'<div class="mode">{pillglyph(P["REFINE"], "refine")}<b>Refine</b><p>Say “polish that”, and Flow rewrites what just landed.</p></div>'
            f'<div class="mode">{pillglyph(P["ASK"], "ask")}<b>Ask</b><p>Ask Claude Code about your project, by voice.</p></div></div>'
            '<label class="fr-name">What should Flow call you?<input class="input" maxlength="60" placeholder="First name (optional)"></label>'
            f'<div class="hint">{I("shield")}<span>Your voice is turned into text on this Mac. No account.</span></div>')
    return frame(0, "Talk, and Flow writes it", "", body, "Set it up · 2 minutes")


def permissions(state="asking"):
    rows = [("Microphone", "To hear you", "done"),
            ("Input Monitoring", "To notice when you hold the keys", "done" if state != "asking" else "wait"),
            ("Accessibility", "To paste where you were typing", "done" if state == "done" else ("wait" if state == "asking" else "missing"))]
    def r(n, s, st):
        tick = {"done": I("check"), "wait": I("working"), "missing": ""}[st]
        act = {"done": '<span class="ok">' + I("check") + 'On</span>', "wait": '<span class="t-caption">Waiting for you in System Settings…</span>',
               "missing": '<span class="t-caption">Off</span>'}[st]
        return f'<div class="perm {st}"><span class="tick">{tick}</span><div><b>{n}</b><span class="s">{s}</span></div>{act}</div>'
    body = '<div>' + "".join(r(*x) for x in rows) + "</div>"
    if state == "missing":
        body += (f'<div class="banner info" style="grid-template-columns:20px 1fr">{I("info","icon lead")}<div><b>Flow isn’t in the list?</b> '
                 'Click + under the list and choose Flow in Applications. Then quit and reopen Flow. <div style="margin-top:8px"><button class="btn btn-secondary sm">Reopen Flow</button></div></div></div>')
    pri = {"asking": "Open Input Monitoring", "missing": "Open Accessibility", "done": "Continue"}[state]
    return frame(1, "Three switches on this Mac", "Each one ticks as you turn it on.", body, pri, "Back")


def keys_step(state="wait"):
    lit = state in ("lit", "done")
    k = f'<div class="bigkeys"><span class="kbd {"lit" if lit else ""}">⌃ control</span><span class="kbd {"lit" if lit else ""}">⌘ command</span></div>'
    msg = {"wait": '<p class="lede" style="text-align:center;margin:0 auto">Hold both keys now.</p>',
           "lit": f'<div class="ok" style="justify-content:center">{I("check")} That’s your talk hold. It works in any app.</div>',
           "done": ""}[state]
    ans = '<div class="answer"><button class="btn btn-secondary sm">Use other keys</button></div>'
    return frame(2, "Your talk keys", "", k + msg + ans, "Continue" if lit else None, "Back")


def mic_step(state="ok"):
    opts = [("MacBook Pro Microphone", "Built in", True), ("AirPods Pro", "In use by Zoom" if state == "busy" else "Not connected", False)]
    o = "".join(f'<div class="opt {"on" if on else ""}"><span>{I("check") if on else ""}</span><span>{n}<span class="s">{s}</span></span>'
                + (meter([4, 8, 12, 7, 10, 5, 4, 4, 4] if state != "silent" else [3]*9, live=state != "silent") if on else ("" if state != "busy" else f'<span class="tag needs-you">{I("warning")} Busy</span>')) + "</div>" for n, s, on in opts)
    big = ('<div class="bigmeter">' + "".join(f'<i style="height:{h}px"></i>' for h in [8, 14, 22, 30, 18, 26, 34, 20, 12, 28, 16, 10, 6, 6, 6]) + "</div>") if state == "ok" else ""
    res = {"ok": f'<div class="ok" style="justify-content:center">{I("check")} Flow can hear you.</div>',
           "busy": f'<div class="bad">{I("warning")}<div><b style="font-weight:500">AirPods are busy.</b> Zoom has them. Close the call, or keep the built-in mic.</div></div>',
           "silent": f'<div class="bad">{I("mic-off")}<div><b style="font-weight:500">Nothing heard from this mic.</b> Is it muted? Try speaking closer, or pick another one.</div></div>'}[state]
    body = f'<div class="mics">{o}</div>{big}{res}'
    return frame(3, "Say something", "Speak as you normally would. The bars show what Flow hears.", body,
                 {"ok": "Continue", "busy": "Continue with the built-in mic", "silent": "Try again"}[state], "Back")


def lang_step():
    names = [("English", True), ("Español", True), ("Deutsch", False), ("Français", False), ("Italiano", False), ("Português", False),
             ("Polski", False), ("Русский", False), ("Українська", False)]
    l = "".join(f'<div class="lang {"on" if on else ""}"><span class="box">{I("check") if on else ""}</span>{n}</div>' for n, on in names)
    body = (f'<div class="langs">{l}</div><button class="btn btn-secondary sm" style="justify-self:start">Show all 25 {I("chevron-down")}</button>'
            f'<div class="hint">{I("info")}<span>Your answer is saved, but it doesn’t narrow detection yet. Hindi and Hinglish speech isn’t supported. English with an Indian accent is.</span></div>')
    return frame(4, "Which languages do you speak?", "Flow writes the language you spoke. It doesn’t translate.", body, "Use these 2", "Back")


def practice(state="landed"):
    text = {"empty": '<span class="c"></span>',
            "landed": '<span class="landed">can you add a test for the hold that breaks when a third key comes in</span><span class="c"></span>',
            "refined": '<span class="landed">Add a test for the hold that breaks when a third key is pressed.</span><span class="c"></span>'}[state]
    box = (f'<div class="practice"><span class="p">~/practice</span> $ claude\n\n&gt; {text}</div>').replace("\n", "<br>")
    step = {"empty": f'<div class="hint">{I("mic")}<span>Click the box, hold {keys("⌃", "⌘")}, say what you’d ask your agent, and let go.</span></div>',
            "landed": f'<div class="ok">{I("check")} It landed.</div><div class="hint">{I("refine")}<span>Now hold the keys again and say <b>polish that</b>.</span></div>',
            "refined": f'<div class="ok">{I("check")} Rewritten as a prompt, where it landed.</div>'}[state]
    return frame(6, "Try it on an agent", "", box + step, "Continue" if state == "refined" else "Skip practice", "Back")


def style_step():
    said = ('<div class="said-fr"><span class="t-caption">You said, once</span>'
            'so the release is slipping to thursday because uh the decode bug isn’t fixed yet, can you let the team know</div>')
    opts = [("Prompt", "Tell the team the release moves to Thursday: the decode bug isn’t fixed yet.", True),
            ("Email", "Hi team, the release is moving to Thursday because the decode bug isn’t fixed yet.", False),
            ("Chat message", "heads up: release slips to Thursday, decode bug isn’t fixed yet", False),
            ("Tidy up", "The release is slipping to Thursday because the decode bug isn’t fixed yet.", False)]
    cards = "".join(f'<div class="c {"on" if on else ""}"><b>{n}</b><p>{t}</p></div>' for n, t, on in opts)
    body = (said + '<div class="t-caption" style="margin-bottom:-8px">How should Refine write in Terminal, where you work most?</div>'
            f'<div class="choice four">{cards}</div>'
            f'<div class="hint">{I("refine")}<span>Mail, Slack and other apps get their own style. Change any of them on the Refine page.</span></div>')
    return frame(5, "How should Refine write?", "", body, "Use Prompt in Terminal", "Back")


def history_step():
    body = ('<div class="choice"><div class="c"><b>Keep 30 days</b><p>Find and paste text again. Playback keeps up to 10 minutes of audio in memory until you quit. Change it in Settings.</p></div>'
            '<div class="c"><b>Don’t keep</b><p>Nothing is written down. Paste last still works until you quit.</p></div></div>'
            f'<div class="hint">{I("shield")}<span>Either way, your voice never leaves this Mac.</span></div>')
    return frame(7, "Keep what you say?", "", body, None, "Back")


def done():
    body = (f'<div class="hint">{I("terminal")}<span>Open your terminal or editor and click where you’d type.</span></div>'
            f'<div class="hint">{I("mic")}<span>Hold {keys("⌃", "⌘")} and talk. Let go, and the words land.</span></div>'
            f'<div class="hint">{I("voice")}<span>The pill sits at the bottom of your screen. Point at it to choose Dictate, Refine or Ask.</span></div>'
            f'<div class="hint">{I("warning")}<span>If something stops working, the menu-bar icon changes and its first row says how to fix it.</span></div>')
    return frame(8, "You’re set", "", body, "Start using Flow", None)


STATES = {
    "1-welcome": welcome, "2-permissions-asking": permissions, "3-permissions-not-in-list": lambda: permissions("missing"),
    "4-permissions-done": lambda: permissions("done"), "5-keys-waiting": keys_step, "6-keys-lit": lambda: keys_step("lit"),
    "7-mic-heard": mic_step, "8-mic-busy": lambda: mic_step("busy"), "9-mic-silent": lambda: mic_step("silent"),
    "10-languages": lang_step, "10b-style": style_step, "11-practice-empty": lambda: practice("empty"), "12-practice-landed": practice,
    "13-practice-refined": lambda: practice("refined"), "14-history": history_step, "15-done": done,
}

if __name__ == "__main__":
    for name, fn in STATES.items():
        (OUT / f"{name}.html").write_text(fn(), encoding="utf-8")
    print(len(STATES), "states")
