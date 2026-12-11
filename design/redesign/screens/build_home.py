"""Flow Home, every state. Writes screens/home/<state>.html. Uses system/tokens.css and
system/components.css only. All content is invented."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "system"))
OUT = HERE / "home"
OUT.mkdir(exist_ok=True)
SPRITE = (HERE.parent / "system" / "icons.svg").read_text(encoding="utf-8")


def I(n, cls="icon"):
    return f'<svg class="{cls}" aria-hidden="true"><use href="#i-{n}"/></svg>'


def keys(*k):
    return '<span class="keys">' + "".join(f'<span class="kbd">{x}</span>' for x in k) + "</span>"


def meter(heights=None, live=True):
    hs = heights or [4, 7, 10, 6, 9, 5, 4, 4, 4]
    return f'<span class="meter {"live" if live else ""}">' + "".join(f'<i style="height:{h}px"></i>' for h in hs) + "</span>"


# ------------------------------------------------------------------ sidebar
def sidebar(active="home", status="ready", fresh=False):
    def nav(id_, icon, label, count=""):
        c = f'<span class="count">{count}</span>' if count else ""
        c = "" if fresh else c
        return f'<a class="nav {"on" if id_ == active else ""}" href="#">{I(icon)}{label}{c}</a>'
    st = {
        "ready": ('<div class="status"><div class="health">' + I("voice") + 'Ready</div>'
                  f'<div class="line">{I("mic")}<span>MacBook Pro Microphone</span>{meter()}</div>'
                  f'<div class="line">{I("terminal")}<span>Claude Code, ready</span></div></div>'),
        "needs-you": ('<div class="status needs-you"><div class="health">' + I("warning") + 'Needs you</div>'
                      f'<div class="line">{I("keyboard")}<span>Input Monitoring is off</span></div>'
                      f'<div class="line">{I("mic")}<span>MacBook Pro Microphone</span>{meter(live=False)}</div></div>'),
        "stopped": ('<div class="status stopped"><div class="health">' + I("stopped") + 'Stopped</div>'
                    f'<div class="line">{I("info")}<span>Flow quit at 16:58</span></div></div>'),
        "degraded": ('<div class="status"><div class="health">' + I("voice") + 'Ready for dictation</div>'
                     f'<div class="line">{I("mic")}<span>MacBook Pro Microphone</span>{meter()}</div>'
                     f'<div class="line">{I("terminal")}<span>No agent: Refine and Ask are off</span></div></div>'),
        "setup": ('<div class="status"><div class="health">' + I("working") + 'Setting up · 3 of 7</div>'
                  f'<div class="line">{I("download")}<span>Speech model 400 of 640 MB</span></div>'
                  f'<div class="line">{I("mic")}<span>MacBook Pro Microphone</span>{meter()}</div></div>'),
    }[status]
    return (
        '<aside class="side"><div class="lights"><i></i><i></i><i></i></div>'
        f'<div class="brand"><span class="mark">{I("voice")}</span>Flow</div>'
        + nav("home", "home", "Today")
        + nav("history", "history", "History")
        + nav("notes", "note", "Notes", "4")
        + '<div class="nav-gap"></div>'
        + nav("dictate", "mic", "Dictate")
        + nav("refine", "refine", "Refine")
        + nav("ask", "ask", "Ask", "11")
        + '<div class="grow"></div>'
        + st
        + f'<a class="nav {"on" if active == "settings" else ""}" href="#" title="Settings  ⌘,">{I("settings")}Settings</a>'
        + "</aside>")


# ------------------------------------------------------------------ rows
ROWS = [
    ("16:42", "Look at why the export job skips the final batch when the queue drains early, and add a test that drains it in one tick.",
     f'<span class="tag">{I("refine")} Refined as Prompt</span><span>Pasted in Terminal</span>', "", True),
    ("16:31", "Tomasz, the review moves to Thursday at two. Could you send the updated figures before then?",
     f'<span class="tag">{I("mic")} Dictated</span><span>Pasted in Slack</span>', "", True),
    ("16:20", "Should the retry live in the worker or in the scheduler?",
     f'<span class="tag">{I("ask")} Asked</span><span>About the billing project</span>',
     "In the scheduler. The worker can’t tell a slow batch from a lost one; the scheduler sees both and can back off per customer.", True),
    ("16:02", "and the cache key should still",
     f'<span class="tag needs-you">{I("warning")} Set aside</span><span>Too quiet to be sure it was you</span><div class="actions keep"><button class="btn btn-secondary sm">Paste it</button></div>', "", False),
    ("15:48", "Ask the build team whether the cache key includes the platform name.",
     f'<span class="tag wrong">{I("error")} Not pasted</span><span>Terminal was blocking typing</span><div class="actions keep"><button class="btn btn-secondary sm">Paste it</button></div>', "", False),
    ("15:30", "Danke, Ines. Die Rechnung kommt morgen früh, mit den neuen Zahlen.",
     f'<span class="tag">{I("mic")} Dictated in German</span><span>Pasted in Mail</span>', "", True),
    ("15:12", "Hi Kenji, thanks for the quick turnaround on the migration. I’ve left two small notes on the pull request; neither blocks the merge.",
     f'<span class="tag">{I("refine")} Refined as Email</span><span>Pasted in Mail</span>', "", True),
]


def item(t, words, meta, answer="", acts=True, cls=""):
    a = (f'<div class="actions"><button class="btn btn-quiet sm">{I("copy")} Copy</button>'
         f'<button class="btn btn-quiet sm">{I("paste")} Paste again</button>'
         f'<button class="icon-btn sm" title="More: fix a word, what Flow heard, delete" aria-label="More actions">{I("more")}</button></div>') if acts else ""
    ans = f'<div class="answer">{answer}</div>' if answer else ""
    long_ = len(words) > 260
    more = f'<button class="btn btn-quiet sm more-line">Show all {len(words.split())} words {I("chevron-down")}</button>' if long_ else ""
    return (f'<div class="item {cls}"><span class="time">{t}</span><div><div class="words {"clamp" if long_ else ""}">{words}</div>{more}{ans}'
            f'<div class="meta">{meta}{a}</div></div></div>')


def today_list(rows=ROWS, hover=1, focus=None, total=41):
    body = "".join(item(*r[:3], r[3], r[4], "is-hover" if i == hover else ("is-focus" if i == focus else ""))
                   for i, r in enumerate(rows))
    return (f'<div><div class="section-head"><h2>What you said</h2><span class="t-caption">{total} today</span>'
            f'<button class="btn btn-quiet sm more">All history {I("chevron-right")}</button></div>'
            f'<div class="today">{body}' + (f'<div class="list-foot"><span>{total - len(rows)} more today</span><button class="btn btn-quiet sm">Show all {I("chevron-down")}</button></div>' if total > len(rows) else "") + '</div></div>')


# ------------------------------------------------------------------ rail
SPARK = ('<svg class="spark" viewBox="0 0 260 44" preserveAspectRatio="none" aria-hidden="true">'
         '<path d="M0 30 L40 27 L80 22 L120 23 L160 15 L200 12 L260 8" fill="none" stroke="var(--hearing-mark)" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
         '<div class="spark-axis"><span>3 Nov</span><span>Today</span></div>')


def rail_summary(tip=False):
    t = ('<div class="rule"></div><div class="tipline"><span><b>Try this:</b> said Tuesday, meant Thursday? Hold the keys again and say '
         '<b>change Tuesday to Thursday</b>.</span><button class="icon-btn sm" aria-label="Dismiss" title="Dismiss">' + I("close") + '</button></div>') if tip else ""
    return (
        '<div class="rcard summary"><h3>' + I("chart") + 'How well Flow hears you</h3>'
        '<div class="fig"><span class="t-figure">94%</span><span class="what">of your words come out right the first time</span></div>'
        f'{SPARK}<div class="trend">{I("check")} Up from 91% on 3 Nov</div>'
        f'<button class="btn btn-secondary sm" style="justify-self:start" title="Read one paragraph aloud, under a minute">{I("retry")} Measure again</button>'
        '<div class="rule"></div><div class="split">'
        '<div class="fig"><span class="t-mid">1,284</span><span class="t-caption">words today</span></div>'
        '<div class="fig"><span class="t-mid">6</span><span class="t-caption">apps you dictated into</span></div></div>'
        '<div class="rule"></div>'
        f'<div class="privline">{I("shield")}<span>Your audio never left this Mac. 9 texts went to Claude Code.</span></div>'
        f'<button class="btn btn-quiet sm" style="justify-self:start;margin-left:-10px">See the 9 texts {I("chevron-right")}</button>'
        + t + '</div>')


# ------------------------------------------------------------------ pages
def page(title, sub, body, right=""):
    return (f'<main class="page"><div class="page-head"><div><h1>{title}</h1><div class="sub">{sub}</div></div>'
            f'<div class="right">{right}</div></div><div class="page-body">{body}</div></main>')


def doc(title, side, main, compact=False):
    return f"""<!doctype html><html lang="en" data-theme="light"><head><meta charset="utf-8">
<title>{title}</title><link rel="stylesheet" href="../../system/tokens.css"><link rel="stylesheet" href="../../system/components.css">
<link rel="stylesheet" href="../shell.css"></head><body>{SPRITE}
<div class="win {'compact' if compact else ''}">{side}{main}</div></body></html>"""


HEAD_RIGHT = f'<button class="btn btn-secondary" title="Open notes  ⌥⇧S">{I("note")} Open notes</button>'
SUB = "Friday 12 December"


def home_default(compact=False, hover=1, focus=None):
    rows = ROWS
    body = f'<div class="cols">{today_list(rows, hover=hover, focus=focus)}<div class="rail">{rail_summary(tip=True)}</div></div>'
    return doc("Flow · Today", sidebar(), page("Today", SUB, body, HEAD_RIGHT), compact)


EXAMPLE = item("09:14", "Remind the team the demo starts at ten.", f'<span class="tag">Example</span><span>Pasted in Slack</span>', "", False)


def home_day_one(compact=False):
    checks = [
        (True, "Microphone", "MacBook Pro Microphone heard you at 09:02", ""),
        (True, "Permissions", "Microphone, Input Monitoring and Accessibility are on", ""),
        (True, "Claude Code", "Found on this Mac, for rewriting and questions", ""),
        (False, "Languages you speak", "All 25 for now. Hindi and Hinglish aren’t supported.", '<button class="btn btn-primary sm">Choose languages</button>'),
        (False, "Speech model", "Downloading, 400 of 640 MB", '<div class="bar inline"><i style="width:62%"></i></div>'),
        (False, "A folder for Ask", "The project your questions are about", '<button class="btn btn-secondary sm">Choose folder</button>'),
        (False, "History", "Off. Keeping it lets you find and paste things again.", '<button class="btn btn-secondary sm">Keep 30 days</button>'),
    ]
    cl = "".join(f'<div class="check {"done" if d else ""}"><span class="tick">{I("check") if d else ""}</span>'
                 f'<div class="what"><b>{t}</b><span>{s}</span></div>{a}</div>' for d, t, s, a in checks)
    setup = (f'<div class="today"><div class="progress-head"><b style="font-weight:600">Finish setting up</b>'
             f'<div class="bar"><i style="width:50%"></i></div><span class="t-caption">3 of 7</span></div>'
             f'<div class="checklist">{cl}</div></div>')
    empty = (f'<div><div class="section-head"><h2>What you said</h2></div><div class="empty" style="padding:24px">'
             '<b style="font-weight:600">Nothing said yet</b>'
             f'<p class="ink-2 measure" style="margin:0">Click where you’d type in any app, hold {keys("⌃", "⌘")} and talk. Let go, and the words land there and show up here.</p>'
             + '<div class="example-row">' + EXAMPLE + '</div>'
             '</div></div>')
    first = ('<div class="rcard"><h3>' + I("refine") + 'Rewrite what you said</h3><p>After a rough line lands, hold the keys again and say <b style="color:var(--ink);font-weight:500">polish that</b>. '
             'Flow rewrites it in place and shows what changed.</p></div>')
    priv = ""
    body = f'<div class="cols"><div style="display:grid;gap:24px">{setup}{empty}</div><div class="rail">{first}{priv}</div></div>'
    return doc("Flow · Today, day one", sidebar(status="setup", fresh=True), page("Today", "Friday 12 December", body, ""), compact)


def home_loading(compact=False):
    sk = lambda w, h=14: f'<div class="skel" style="height:{h}px;width:{w}"></div>'
    def row(w2, two=True):
        lines = sk("94%", 15) + (sk(w2, 15) if two else "")
        return f'<div class="item"><span>{sk("36px",12)}</span><div style="display:grid;gap:8px;padding:3px 0">{lines}{sk("150px",22)}</div></div>'
    rows = "".join(row(w, two) for w, two in (("55%",1),("35%",1),("0",0),("0",0),("0",0),("0",0),("60%",1)))
    rail = (f'<div class="rcard summary">{sk("60%",20)}{sk("45%",44)}{sk("80%",14)}{sk("100%",44)}{sk("60%",14)}{sk("130px",28)}'
            f'{sk("100%",1)}{sk("80%",44)}{sk("100%",1)}{sk("90%",14)}{sk("120px",28)}</div>')
    body = (f'<div class="cols"><div><div class="section-head"><h2>What you said</h2><span class="t-caption">41 today</span>'
            f'<button class="btn btn-quiet sm more">All history {I("chevron-right")}</button></div>'
            f'<div class="today">{rows}</div></div><div class="rail">{rail}</div></div>')
    return doc("Flow · Today, loading", sidebar(), page("Today", SUB, body, HEAD_RIGHT), compact)


def home_needs_you(compact=False):
    banner = (f'<div class="banner needs-you">{I("warning","icon lead")}<div><b>Input Monitoring is off.</b> Your shortcut does nothing until it’s on.</div><button class="btn btn-primary sm">Open Input Monitoring</button></div>')
    body = banner + f'<div class="cols">{today_list(ROWS, hover=None)}<div class="rail">{rail_summary()}</div></div>'
    return doc("Flow · Today, needs you", sidebar(status="needs-you"), page("Today", SUB, body, HEAD_RIGHT), compact)


def home_degraded(compact=False):
    banner = (f'<div class="banner info">{I("terminal","icon lead")}<div><b>Refine and Ask are off.</b> No Claude Code or Codex on this Mac.</div>'
              '<button class="btn btn-secondary sm">Choose an agent</button></div>')
    rows = [r for r in ROWS if "Asked" not in r[2] and "Refined" not in r[2]] + [ROWS[1]]
    body = banner + f'<div class="cols">{today_list(rows[:7], hover=None, total=12)}<div class="rail">{rail_summary()}</div></div>'
    return doc("Flow · Today, no agent", sidebar(status="degraded"), page("Today", SUB, body, HEAD_RIGHT), compact)


def home_stopped(compact=False):
    banner = (f'<div class="banner wrong">{I("stopped","icon lead")}<div><b>Dictation has stopped.</b> Flow’s background part quit at 16:58.</div>'
              '<div style="display:flex;gap:8px"><button class="btn btn-secondary sm">Report the crash…</button><button class="btn btn-primary sm">Restart dictation</button></div></div>')
    rows = [(t, w, m.replace('<button class="btn btn-secondary sm">Paste it</button>', '<button class="btn btn-secondary sm is-disabled" disabled title="Start Flow to paste">Paste it</button>'), a, False)
            for t, w, m, a, _ in ROWS]
    body = banner + f'<div class="cols">{today_list(rows, hover=None)}<div class="rail">{rail_summary()}</div></div>'
    return doc("Flow · stopped", sidebar(status="stopped"), page("Today", SUB, body, HEAD_RIGHT), compact)


def home_long(compact=False):
    long_rows = [
        ("16:44", "Bitte prüf die Abrechnungsdienstleistungskonfigurationsdatei im Staging, bevor wir die Mandantenfähigkeitsprüfung freigeben.",
         f'<span class="tag">{I("mic")} Dictated in German</span><span>Pasted in Slack</span>', "", True),
        ("16:39", "Okay so the thing I keep coming back to is that the scheduler owns the retry budget per tenant, but the worker is the only place that knows whether the upstream actually accepted the batch, so either we pass an acknowledgement token back up or we accept that the scheduler will sometimes retry work that already landed, which is fine for idempotent exports but not for the invoice run, and I’d rather we decide that explicitly than find out in production.",
         f'<span class="tag">{I("refine")} Refined as Prompt</span><span>Pasted in Terminal</span>', "", True),
    ] + ROWS[1:6]
    body = f'<div class="cols">{today_list(long_rows, hover=None)}<div class="rail">{rail_summary()}</div></div>'
    return doc("Flow · Today, long text", sidebar(), page("Today", SUB, body, HEAD_RIGHT), compact)


STATES = {
    "default": home_default,
    "day-one": home_day_one,
    "loading": home_loading,
    "needs-you": home_needs_you,
    "no-agent": home_degraded,
    "not-running": home_stopped,
    "long-text": home_long,
    "focus": lambda compact=False: home_default(compact, hover=None, focus=2),
}

if __name__ == "__main__":
    for name, fn in STATES.items():
        (OUT / f"{name}.html").write_text(fn(), encoding="utf-8")
        (OUT / f"{name}-1024.html").write_text(fn(compact=True), encoding="utf-8")
    print(len(STATES) * 2, "files")
