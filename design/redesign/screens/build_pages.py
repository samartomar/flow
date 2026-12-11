"""The pages behind the sidebar (Samar's rail): History, Notes, Dictate (Corrections + Voice),
Refine (Styles), Ask (Conversations + Lenses). Writes screens/pages/*.html."""
from pathlib import Path

import build_home as H

HERE = Path(__file__).resolve().parent
OUT = HERE / "pages"
OUT.mkdir(exist_ok=True)
I, keys = H.I, H.keys

CSS = """
mark { background: var(--pressed); color: var(--ink); font-weight: 600; border-radius: 3px; padding: 0 2px; }
.toolbar { display: flex; gap: 10px; align-items: center; }
.searchbox { display: flex; gap: 8px; align-items: center; height: 34px; padding: 0 12px; border-radius: 8px; box-shadow: 0 0 0 1px var(--control-edge); color: var(--ink-3); min-width: 280px; background: var(--sheet); }
.searchbox.on { box-shadow: 0 0 0 1px var(--focus), 0 0 0 4px color-mix(in oklab, var(--focus) 18%, transparent); color: var(--ink); }
.tabsline { display: flex; gap: 4px; border-bottom: 1px solid var(--line); }
.tabsline a { padding: 8px 12px; color: var(--ink-2); text-decoration: none; font: 500 14px/20px var(--font-ui); border-bottom: 2px solid transparent; margin-bottom: -1px; }
.tabsline a.on { color: var(--ink); border-color: var(--ink); }
.heard { border-radius: 10px; box-shadow: 0 0 0 1px var(--line); overflow: hidden; margin-top: 8px; }
.heard .layer span:last-child { max-width: 34em; }
.heard .layer { display: grid; grid-template-columns: 120px 1fr; gap: 12px; padding: 10px 14px; border-top: 1px solid var(--line); }
.heard .layer:first-child { border-top: 0; }
.heard .layer .k { color: var(--ink-3); font: var(--text-caption); padding-top: 2px; }
.unsure { text-decoration: underline dotted var(--needs-you-mark) 2px; text-underline-offset: 3px; }
.fix { background: var(--hearing-tint); border-radius: 3px; padding: 0 2px; }
.pairs .row .name { width: auto; flex: 1; }
.pair { display: grid; grid-template-columns: 1fr 24px 1fr 140px 110px; gap: 12px; align-items: center; padding: 12px 20px; }
.pair + .pair { border-top: 1px solid var(--line); }
.pair .from { color: var(--ink-3); } .pair .arrow { color: var(--ink-3); }
.pair .src, .pair .n { color: var(--ink-3); font: var(--text-caption); }
.pair-head { font: 500 12px/16px var(--font-ui); color: var(--ink-3); background: var(--sheet-sunken); }
.offer { display: flex; gap: 12px; align-items: center; padding: 12px 20px; border-top: 1px solid var(--line); }
.offer .what { flex: 1; }
.stylegrid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.stylecard { border-radius: 12px; background: var(--sheet); box-shadow: 0 0 0 1px var(--line); padding: 16px; display: grid; gap: 10px; align-content: start; cursor: pointer; }
.stylecard.on { box-shadow: 0 0 0 2px var(--ink); }
.stylecard .top { display: flex; align-items: center; gap: 8px; }
.stylecard .top b { font: 600 15px/22px var(--font-ui); flex: 1; }
.stylecard .out { white-space: pre-line; color: var(--ink-2); font: 14px/21px var(--font-ui); }
.stylecard .where { font: var(--text-caption); color: var(--ink-3); }
.said { max-width: 46em; padding: 12px 16px; border-radius: 10px; background: var(--sheet-sunken); box-shadow: 0 0 0 1px var(--line); color: var(--ink-2); }
.said .k { font: var(--text-caption); color: var(--ink-3); display: flex; gap: 6px; align-items: center; margin-bottom: 2px; }
.lenses { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.convlist .c { display: grid; grid-template-columns: 1fr auto; gap: 4px 12px; padding: 12px 20px; }
.convlist .c + .c { border-top: 1px solid var(--line); }
.convlist .c b { font-weight: 500; } .convlist .c .m { color: var(--ink-3); font: var(--text-caption); }
.notesgrid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.notecard { border-radius: 12px; background: var(--sheet); box-shadow: 0 0 0 1px var(--line); padding: 14px 16px; display: grid; gap: 6px; align-content: start; min-height: 132px; }
.notecard b { font-weight: 600; } .notecard p { margin: 0; color: var(--ink-2); font: 14px/20px var(--font-ui); display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.notecard .m { color: var(--ink-3); font: var(--text-caption); margin-top: auto; }
.cmds { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 24px; }
.cmd { display: flex; gap: 10px; padding: 10px 0; border-top: 1px solid var(--line); }
.cmd b { font-weight: 500; min-width: 190px; } .cmd span { color: var(--ink-2); }
.daybar { padding: 8px 20px; font: 500 12px/16px var(--font-ui); color: var(--ink-3); background: var(--sheet-sunken); border-top: 1px solid var(--line); }
.daybar:first-child { border-top: 0; }
"""


def doc(title, active, main, compact=False, status="ready"):
    side = H.sidebar(active=active, status=status)
    return H.doc(title, side, main, compact).replace("</head>", f"<style>{CSS}</style></head>")


# ------------------------------------------------------------------ History
MORE = [
    ("14:55", "Send the staging link to Arjun once the deploy finishes.", f'<span class="tag">{I("mic")} Dictated</span><span>Pasted in Slack</span>', "", True),
    ("14:41", "Why does the nightly export take twice as long on Mondays?", f'<span class="tag">{I("ask")} Asked</span><span>About the billing project</span>', "", True),
    ("14:10", "Thanks Lea, that fixed it.", f'<span class="tag">{I("mic")} Dictated in German</span><span>Pasted in Mail</span>', "", True),
]


def history(state="default", compact=False):
    seg = H.I  # noqa
    filt = ('<div class="seg"><button class="on">All <span class="count">1,284</span></button><button>Dictated <span class="count">962</span></button>'
            '<button>Refined <span class="count">211</span></button><button>Asked <span class="count">96</span></button><button>Set aside <span class="count">15</span></button></div>')
    if state == "search":
        filt = ('<div class="seg"><button class="on">All <span class="count">2</span></button><button>Dictated <span class="count">1</span></button>'
                '<button>Refined <span class="count">0</span></button><button>Asked <span class="count">0</span></button><button>Set aside <span class="count">1</span></button></div>')
    search = (f'<div class="searchbox on">{I("search")} cache key<span class="caret" style="height:16px"></span></div>' if state == "search"
              else f'<div class="searchbox">{I("search")} Search what you said</div>')
    tools = f'<div class="toolbar">{search}{filt}</div>'
    if state == "empty-search":
        body = (f'<div class="toolbar"><div class="searchbox on">{I("search")} quarterly forecast</div>{filt}</div>'
                '<div class="empty"><b style="font-weight:600">Nothing you said matches “quarterly forecast”</b>'
                '<p class="ink-2" style="margin:0">Searched the last 30 days.</p>'
                '<button class="btn btn-secondary sm">Clear search</button></div>')
    elif state == "heard":
        r = H.ROWS[0]
        heard = ('<div class="heard">'
                 '<div class="layer"><span class="k">What Flow heard</span><span>look at why the export job <span class="unsure" title="Not sure: 61%">skips</span> the final batch when the <span class="unsure" title="Not sure: 58%">cue</span> drains early and add a test that drains it in one tick</span></div>'
                 '<div class="layer"><span class="k">Flow fixed</span><span>Capitals and full stops. No word changed.</span></div>'
                 '<div class="layer"><span class="k">Refine wrote</span><span>Look at why the export job skips the final batch when the queue drains early, and add a test that drains it in one tick.</span></div></div>'
                 f'<div class="acts" style="display:flex;gap:6px;margin-top:8px"><button class="btn btn-secondary sm">Always write “queue” for “cue”</button></div>')
        it = H.item(*r[:3], "", True, "is-focus").replace('<div class="meta">', heard + '<div class="meta">', 1)
        body = tools + f'<div class="today"><div class="daybar">Today · 41</div>{it}{"".join(H.item(*x[:3], x[3], x[4]) for x in H.ROWS[1:3])}</div>'
    elif state == "loading":
        sk = lambda w, h=14: f'<div class="skel" style="height:{h}px;width:{w}"></div>'
        rows = "".join(f'<div class="item"><span>{sk("36px",12)}</span><div style="display:grid;gap:8px;padding:3px 0">{sk("90%",15)}{sk("150px",22)}</div></div>' for _ in range(8))
        body = tools + f'<div class="today">{rows}</div>'
    else:
        if state == "search":
            hit = lambda r: (r[0], r[1].replace("cache key", "<mark>cache key</mark>"), r[2], r[3], r[4])
            rows_today = [hit(H.ROWS[3]), hit(H.ROWS[4])]
        else:
            rows_today = H.ROWS
        today = "".join(H.item(*x[:3], x[3], x[4], "is-hover" if (i == 1 and state == "default") else "") for i, x in enumerate(rows_today))
        yday = "".join(H.item(*x[:3], x[3], x[4]) for x in MORE) if state != "search" else ""
        foot = '<div class="list-foot"><span>Showing 10 of 1,284 · loads as you scroll</span></div>' if state == "default" else ""
        head = "Today · 2 matches" if state == "search" else "Today · 41"
        body = tools + (f'<div class="today"><div class="daybar">{head}</div>{today}' + (f'<div class="daybar">Yesterday · 63</div>{yday}' if yday else "") + foot + '</div>')
    right = '<div class="seg"><button class="on">Keep 30 days</button></div>' if False else f'<button class="btn btn-secondary">{I("pause")} Pause history</button>'
    return doc("Flow · History", "history", H.page("History", "1,284 things you said in the last 30 days, kept on this Mac", body, right), compact)


# ------------------------------------------------------------------ Notes
def notes(compact=False, empty=False):
    if empty:
        body = ('<div class="empty"><b style="font-weight:600">No notes yet</b>'
                f'<p class="ink-2 measure" style="margin:0">Notes open in the Flow window beside your work. Start one with {keys("⌥", "⇧", "S")}, or keep an answer from Ask.</p>'
                f'<button class="btn btn-secondary sm">{I("plus")} New note</button></div>')
    else:
        cards = [("Audit logging prompt", "Add audit logging to every write path. Writes go through store.py and the two importers; the ingest loop must not slow down.", "Sent to Terminal · 09:40"),
                 ("Standup", "Done: retry moved into the scheduler. Next: the Monday export slowdown. Blocked: nothing.", "Sent to Slack · 09:15"),
                 ("Release note, 0.9", "Flow now hears 25 languages and tells you which ones it can’t. Corrections work as pairs.", "Not sent · edited yesterday"),
                 ("Kept: retry in the scheduler", "Put it in the scheduler. The worker can’t tell a slow batch from a lost one…", "From Ask · 11 Dec")]
        body = '<div class="notesgrid">' + "".join(
            f'<div class="notecard"><b>{t}</b><p>{p}</p><span class="m">{m}</span></div>' for t, p, m in cards) + "</div>"
    right = f'<button class="btn btn-primary" title="New note  ⌥⇧S">{I("plus")} New note</button>'
    page = H.page("Notes", "Yours until you delete them", body, right)
    if empty:
        side = H.sidebar(active="notes").replace('Notes<span class="count">4</span>', 'Notes')
        return H.doc("Flow · Notes", side, page, compact).replace("</head>", f"<style>{CSS}</style></head>")
    return doc("Flow · Notes", "notes", page, compact)


# ------------------------------------------------------------------ Dictate (Corrections + Voice)
def dictate(tab="corrections", compact=False):
    tabs = ('<div class="tabsline">' + "".join(f'<a class="{"on" if t == tab else ""}" href="#">{l}</a>' for t, l in
            (("corrections", "Corrections"), ("say", "Things you can say"), ("voice", "Your voice"))) + "</div>")
    if tab == "corrections":
        pairs = [("Cloud code", "Claude Code", "From your fixes", "22 times"), ("Kubernetis", "Kubernetes", "From your fixes", "14 times"),
                 ("session dot pie", "session.py", "From your fixes", "9 times"), ("codecs", "Codex", "From your fixes", "6 times"),
                 ("Tomas", "Tomasz", "You added it", "3 times"), ("a c p", "ACP", "You added it", "Not yet")]
        rows = ('<div class="pair pair-head"><span>When Flow writes</span><span></span><span>Write instead</span><span>From</span><span>Used</span></div>'
                + "".join(f'<div class="pair"><span class="from">{a}</span><span class="arrow">{I("send")}</span><span>{b}</span><span class="src">{c}</span><span class="n">{n}</span></div>' for a, b, c, n in pairs))
        offers = (f'<div class="offer">{I("info")}<div class="what"><b style="font-weight:500">Seen misheard in billing</b><div class="t-caption">Names from your project that Flow wrote wrong and you fixed. Each is offered once.</div></div></div>'
                  f'<div class="offer"><span class="from" style="color:var(--ink-3)">retry budget</span>{I("send")}<span style="flex:1">retry_budget</span><button class="btn btn-secondary sm">Not this one</button><button class="btn btn-secondary sm">Keep</button></div>')
        body = (tabs + '<div class="toolbar" style="justify-content:space-between"><span class="ink-2">6 of 64 pairs</span>'
                f'<button class="btn btn-primary sm">{I("plus")} Add a correction</button></div>'
                f'<div class="today">{rows}{offers}</div>')
    elif tab == "say":
        cmds = [("scratch that", "Removes what you just said"), ("change Tuesday to Thursday", "Fixes a word in what landed"),
                ("polish that", "Refines what just landed"), ("make it shorter", "Refines it shorter"),
                ("new line · new paragraph", "Breaks the line"), ("boom", "Sends a held draft"), ("enter boom", "Sends and presses Enter"),
                ("done", "Ends one piece of writing")]
        body = tabs + '<div class="card"><div class="cmds">' + "".join(f'<div class="cmd"><b>“{a}”</b><span>{b}</span></div>' for a, b in cmds) + "</div></div>"
    else:
        body = (tabs + '<div class="rows">'
                + '<div class="row"><span class="name">Accuracy</span><span class="value">94% of your words right the first time<span class="sub">Up from 91% on 3 Nov</span></span><button class="btn btn-secondary sm">Measure again</button></div>'
                + '<div class="row"><span class="name">Tuned to</span><span class="value">MacBook Pro Microphone, this room<span class="sub">45 s of your voice, on 3 Nov</span></span><button class="btn btn-secondary sm">Tune again</button></div>'
                + '<div class="row"><span class="name">Languages</span><span class="value">English, Español<span class="sub">Hindi and Hinglish speech isn’t supported. English with an Indian accent is.</span></span><button class="btn btn-secondary sm">Change</button></div>'
                + "</div>")
    right = f'<span class="t-caption">Hold {keys("⌃", "⌘")} to dictate</span>'
    return doc("Flow · Dictate", "dictate", H.page("Dictate", "What Flow writes when you talk, and how well it hears you", body, right), compact)


# ------------------------------------------------------------------ Refine (Styles)
STYLES = [("prompt", "Prompt", "Terminal, Cursor · ⌥⇧1", "Tell the team the release moves to Thursday: the decode bug isn’t fixed yet.\nAsk who can pair on it tomorrow."),
          ("email", "Email", "Mail · ⌥⇧2", "Hi team,\n\nThe release is moving to Thursday, because the decode bug isn’t fixed yet. Could someone pair with me on it tomorrow?\n\nThanks"),
          ("chat", "Chat message", "Slack, Messages · no key", "heads up: release slips to Thursday, decode bug isn’t fixed yet. anyone free to pair tomorrow?"),
          ("tidy", "Tidy up", "Everywhere else · no key", "The release is slipping to Thursday because the decode bug isn’t fixed yet. Can you tell the team and ask who can pair on it tomorrow?")]


def refine(compact=False, editing=False):
    said = ('<div class="said"><div class="k">' + I("mic") + 'You said, once</div>so the release is slipping to thursday because uh the decode bug isn’t fixed yet, can you let the team know and ask if anyone can pair on it tomorrow</div>')
    cards = "".join(f'<div class="stylecard {"on" if i == 0 else ""}"><div class="top">{I("refine")}<b>{n}</b>' + (f'<span class="tag">{I("check")} Default</span>' if i == 0 else "")
                    + f'</div><div class="out">{o}</div><div class="where">{w.split(" · ")[1]}</div></div>' for i, (_, n, w, o) in enumerate(STYLES))
    tune = ('<div class="card"><h3 style="font:600 15px/22px var(--font-ui)">Tune Prompt</h3><div style="display:grid;gap:10px">'
            + "".join(f'<label class="switch-row"><span class="switch {"on" if on else ""}"></span><span>{t}</span></label>' for t, on in
                      (("Keep my wording where it already works", True), ("Shorter", False), ("Put each ask on its own line", True), ("Write like me", False)))
            + '</div></div>') if editing else ""
    where = ('<div><div class="section-head"><h2>Style for each app</h2><button class="btn btn-secondary sm more">' + I("plus") + ' Add an app</button></div><div class="rows">'
             + "".join(f'<div class="row"><span class="name">{a}</span><span class="value">{st}</span><button class="btn btn-secondary sm">Change</button></div>' for a, st in
                       (("Terminal, Cursor", "Prompt"), ("Mail", "Email"), ("Slack, Messages", "Chat message"), ("Everywhere else", "Tidy up")))
             + '</div></div>') if not editing else ""
    edit = ('<div class="card"><h3 style="font:600 15px/22px var(--font-ui)">Prompt instructions</h3><div class="field"><label>Instructions</label>'
            '<div class="input" style="height:auto;padding:10px 12px;line-height:20px">Write a clear prompt for a coding agent. Keep every fact. Put each request on its own line. Don’t add anything that wasn’t said.</div></div>'
            '<div style="display:flex;gap:8px;justify-content:space-between;margin-top:12px"><button class="btn btn-quiet sm">Back to the original</button>'
            '<span style="display:flex;gap:8px"><button class="btn btn-secondary sm">Try it on what you said</button><button class="btn btn-primary sm">Save</button></span></div></div>') if editing else ""
    body = said + f'<div class="stylegrid">{cards}</div>' + tune + edit + where
    right = f'<button class="btn btn-secondary">{I("plus")} New style</button>'
    return doc("Flow · Refine", "refine", H.page("Refine", "One thing you said, four ways it can land. Click the one you want.", body, right), compact)


# ------------------------------------------------------------------ Ask (Conversations + Lenses)
def add_correction(compact=False):
    base = dictate("corrections", compact)
    d = ('<div style="position:fixed;inset:0;background:rgb(36 33 28 / .32);display:grid;place-items:center"><div class="dialog" style="width:520px">'
         f'<header><h2>Add a correction</h2><button class="icon-btn" aria-label="Close">{I("close")}</button></header>'
         '<div class="body"><div class="field"><label>When Flow writes</label><input class="input is-focus" value="Kubernetis"></div>'
         '<div class="field"><label>Write instead</label><input class="input" placeholder="Kubernetes"></div>'
         f'<span class="help" style="display:flex;gap:6px;align-items:center">{I("mic")} Not sure what Flow writes? Hold the keys and say the word.</span></div>'
         '<footer><button class="btn btn-secondary">Cancel</button><button class="btn btn-primary">Add</button></footer></div></div>')
    return base.replace("</body>", d + "</body>")


def ask(compact=False):
    convs = [("Retry: worker or scheduler?", "About billing · Architect", "14:20 · 4 turns"), ("Cache key and platform", "About billing · Plain", "Yesterday · 2 turns"),
             ("Move retry into the scheduler", "A job in billing · done", "11 Dec · changed 3 files"), ("What is a mora-timed accent?", "No project · Plain", "9 Dec · 1 turn")]
    cl = "".join(f'<div class="c"><b>{t}</b><span class="m">{w}</span><span class="m">{m}</span></div>' for t, m, w in convs)
    lens = [("Architect", "How it fits together, and what it touches.", True), ("Sceptic", "What could go wrong, and what was assumed.", False), ("Plain", "Short and direct.", False)]
    lc = "".join(f'<div class="stylecard {"on" if on else ""}"><div class="top">{I("lens")}<b>{n}</b>' + (f'<span class="tag">{I("check")} Default</span>' if on else "") + f'</div><div class="out">{d}</div></div>' for n, d, on in lens)
    body = (f'<div class="rows"><div class="row"><span class="name">Ask is about</span><span class="value">billing</span><button class="btn btn-secondary sm">Change</button></div></div>'
            '<div><div class="section-head"><h2>Conversations</h2><span class="t-caption">11, kept while History is on</span></div>'
            f'<div class="today convlist">{cl}</div></div>'
            f'<div><div class="section-head"><h2>Lenses</h2><button class="btn btn-secondary sm more">{I("plus")} New lens</button></div><div class="lenses">{lc}</div></div>')
    right = ""
    return doc("Flow · Ask", "ask", H.page("Ask", f"Hold {keys('⌃', '⌥', '⌘')} and ask Claude Code. Answers open in the Flow window.", body, right), compact)


STATES = {
    "history": history, "history-search": lambda c=False: history("search", c), "history-no-results": lambda c=False: history("empty-search", c),
    "history-what-flow-heard": lambda c=False: history("heard", c), "history-loading": lambda c=False: history("loading", c),
    "notes": notes, "notes-empty": lambda c=False: notes(c, empty=True),
    "dictate-corrections": dictate, "dictate-say": lambda c=False: dictate("say", c), "dictate-voice": lambda c=False: dictate("voice", c),
    "refine": refine, "refine-edit": lambda c=False: refine(c, editing=True),
    "ask": ask, "dictate-add-correction": add_correction,
}

if __name__ == "__main__":
    for name, fn in STATES.items():
        (OUT / f"{name}.html").write_text(fn(), encoding="utf-8")
    for name, html in (("history-1024", history("default", True)), ("dictate-corrections-1024", dictate(compact=True)),
                       ("refine-1024", refine(True)), ("ask-1024", ask(True))):
        (OUT / f"{name}.html").write_text(html, encoding="utf-8")
    print("ok")
