"""The pill, every state, card and menu, at real size over a desktop. Writes screens/pill/*.html.
Rest is gen.py exactly (C2). Words live on the strip and the cards; the ring keeps its five meanings."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "system"))
import tokens  # noqa: E402

OUT = HERE / "pill"
OUT.mkdir(exist_ok=True)
SPRITE = (HERE.parent / "system" / "icons.svg").read_text(encoding="utf-8")
P, X = tokens.PILL, tokens.PILL_EXTRA


def I(n, cls="icon"):
    return f'<svg class="{cls}" aria-hidden="true"><use href="#i-{n}"/></svg>'


def mic(color, slash=False):  # gen.py:62-67, unchanged
    s = '<path d="M1.6 1.8 12.4 16.2"></path>' if slash else ""
    return (f'<svg width="14" height="18" viewBox="0 0 14 18" fill="none" stroke="{color}" stroke-width="1.4" stroke-linecap="round">'
            f'<rect x="4.3" y="1.2" width="5.4" height="9.6" rx="2.7"></rect>'
            f'<path d="M1.8 8.4a5.2 5.2 0 0 0 10.4 0"></path><path d="M7 13.6V16.4"></path>{s}</svg>')


HEAR = [5, 9, 14, 8, 12, 6, 11, 14, 7, 10, 4, 8, 13, 6, 3]
QUIET = [3, 4, 3, 5, 3, 4, 3, 3, 4, 3, 3, 3, 3, 3, 3]
TAIL = [4, 3, 5, 3, 4, 3, 4, 3, 3, 4, 3, 3, 4, 3, 3]


def bars(color=None, heights=None, lit=None, dim=None, pulse=False):
    out = []
    for i in range(15):
        h = heights[i] if heights else 3
        c = P["DIM"]
        if lit is not None:
            c = color if i < lit else X["METER_UNLIT"]
        elif color:
            c = color
        if dim:
            c = dim
        cls = ' class="pulse"' if pulse else ""
        out.append(f'<i{cls} style="height:{h}px;background:{c}"></i>')
    return "".join(out)


def pill(mode="DICTATE", state="", heights=None, color=None, lit=None, slash=False, dim=None, mark="", pulse=False):
    ring = {"needs-you": P["RECOVER"], "wrong": P["ERROR"]}.get(state, P["ERROR"])
    glyph = mic(ring if slash else P[mode], slash)
    m = f'<span class="mark">{I(mark)}</span>' if mark else ""
    return f'<div class="pill {state}">{glyph}<div class="meter">{bars(color, heights, lit, dim, pulse)}</div>{m}</div>'


def strip(text, icon=None, tone=""):
    ic = f'<span class="sicon {tone}">{I(icon)}</span>' if icon else ""
    return f'<div class="strip">{ic}<span>{text}</span></div>'


def card(title, body="", acts=(), icon=None, tone="", extra="", primary=True):
    ic = f'<span class="cicon">{I(icon)}</span>' if icon else ""
    b = f'<p>{body}</p>' if body else ""
    a = "".join(f'<button class="pbtn {"primary" if primary and i == len(acts) - 1 else ""}">{x}</button>' for i, x in enumerate(acts))
    x = f'<button class="px" aria-label="Dismiss" title="Dismiss · Esc">{I("close")}</button>'
    return f'<div class="pcard"><b>{ic}<span class="ttl">{title}</span>{x}</b>{b}{extra}' + (f'<div class="acts">{a}</div>' if acts else "") + "</div>"


def split(hover=None, tip="", above=""):
    """The pill on hover: one capsule per mode, icon only, its own height and shell.
    A mode with lasting choices carries its chevron inside its capsule. The name, or
    the menu, appears above whichever part is pointed at."""
    def part(id_, inner, cls):
        h = " is-hover" if hover == id_ else ""
        pop = ""
        if hover == id_ and (tip or above):
            pop = f'<div class="trio-pop">{above or tooltip(tip)}</div>'
        return f'<div class="{cls}{h}">{inner}{pop}</div>'

    def cap(id_, color, menu):
        glyph = {"dictate": "mic", "refine": "refine", "ask": "ask"}[id_]
        inner = part(id_, f'<svg class="mglyph" style="color:{color}" aria-hidden="true"><use href="#i-{glyph}"/></svg>', "tseg")
        if menu:
            inner += part(id_ + "-menu", I("chevron-up"), "tchev")
        return f'<div class="cap">{inner}</div>'

    return ('<div class="trio">' + cap("dictate", P["DICTATE"], False)
            + cap("refine", P["REFINE"], True) + cap("ask", P["ASK"], True) + "</div>")


def pmenu(label, rows):
    out = [f'<div class="pmenu">' + (f'<div class="label">{label}</div>' if label else "")]
    for r in rows:
        if r == "-":
            out.append('<div class="sep"></div>')
            continue
        icon, text, hint, cls = (r + ("", "", ""))[:4] if isinstance(r, tuple) else (None, r, "", "")
        ic = f'<span class="mi-ic">{I(icon)}</span>' if icon else '<span class="mi-ic"></span>'
        out.append(f'<div class="mi {cls}">{ic}<span>{text}</span><span class="hint">{hint}</span></div>')
    return "".join(out) + "</div>"


def k(*ks):
    return '<span class="ink">' + "".join(ks) + "</span>"


def tooltip(text):
    return f'<div class="ptip">{text}</div>'


# ------------------------------------------------------------------ the desktop
DESK_CSS = """
body { overflow: hidden; background: #DCD6CE; }
.desk { position: relative; width: 100vw; height: 100vh; overflow: hidden;
        background: radial-gradient(120% 90% at 30% 10%, #E9E3DA, #CFC7BC); }
.appwin { position: absolute; left: 56px; top: 40px; right: 56px; bottom: 120px; border-radius: 12px; background: var(--sheet-sunken);
          box-shadow: 0 0 0 1px rgb(0 0 0 / .08), 0 20px 50px rgb(40 30 20 / .18); overflow: hidden; }
.appwin.dark { background: #1E1F22; }
.appbar { height: 38px; display: flex; align-items: center; gap: 8px; padding: 0 14px; border-bottom: 1px solid rgb(0 0 0 / .06);
          font: 500 12px/16px var(--font-ui); color: #7A746C; }
.appwin.dark .appbar { border-color: #2B2D31; color: #8A8E96; }
.appbar i { width: 11px; height: 11px; border-radius: 50%; background: #D9D4CD; } .appwin.dark .appbar i { background: #3A3C41; }
.appbar span { margin-left: 8px; }
.code { padding: 18px 22px; font: 13px/22px var(--font-code); color: #6F6A63; white-space: pre; }
.appwin.dark .code { color: #9DA2AA; }
.code .caret { display: inline-block; width: 1.5px; height: 16px; background: #2F6FEB; vertical-align: -3px; }
.grid { position: absolute; inset: 28px 28px 28px 28px; display: grid; gap: 16px; }
.cell { position: relative; border-radius: 12px; background: rgb(255 255 255 / .35); box-shadow: inset 0 0 0 1px rgb(0 0 0 / .05);
        display: flex; flex-direction: column; align-items: center; justify-content: flex-end; padding: 16px 12px 48px; gap: 8px; min-height: 0; min-width: 0; }
.cell.dark { background: #26272B; box-shadow: none; }
.cell .cap { position: absolute; left: 12px; bottom: 9px; right: 12px; font: 12px/16px var(--font-ui); color: #5E5850; }
.cell.dark .cap { color: #A5A9B2; }
.cell .stack { display: flex; flex-direction: column; align-items: center; gap: 8px; }
.row { display: flex; gap: 8px; align-items: flex-end; }
.pill .meter i.pulse { animation: none; opacity: .55; }
.pill .mark { flex: none; color: var(--pill-muted); margin-left: -4px; display: grid; place-items: center; }
.pill .mark .icon { width: 12px; height: 12px; }
.pill.pinned .mark { color: var(--pill-text); }
.strip .sicon { display: grid; place-items: center; color: var(--pill-muted); }
.strip .sicon .icon { width: 14px; height: 14px; }
.sicon.ok { color: var(--base-pill-hearing); } .sicon.warn, .cicon.warn { color: var(--base-pill-recover); }
.sicon.bad, .cicon.bad { color: var(--base-pill-error); } .sicon.ask, .cicon.ask { color: var(--base-pill-ask); } .cicon.refine { color: var(--base-pill-refine); }
.pcard > b { font-weight: 600; }
.pcard p b { display: inline; font-weight: 600; color: var(--pill-text); }
.cell .pcard { width: 300px; max-width: 100%; }
.pcard > b { display: flex; align-items: center; gap: 8px; }
.pcard .ttl { flex: 1; }
.cicon { color: var(--pill-text); }
.px { width: 22px; height: 22px; border: 0; border-radius: 6px; background: transparent; color: var(--pill-muted); display: grid; place-items: center; margin: -3px -6px -3px 0; cursor: pointer; }
.px .icon { width: 14px; height: 14px; }
.pcard .acts { justify-content: flex-end; }
.ink { font: 12px/16px var(--font-ui); color: var(--pill-muted); letter-spacing: .04em; margin-left: 6px; }
.ptip .ink { color: #A5A9B2; }
.strip .pbtn.sm { margin: -2px -6px -2px 4px; height: 22px; }
.pill .mark .icon { width: 16px; height: 16px; }
.pcard .diff del { color: #9A9FA9; text-decoration-color: #9A9FA9; }
.pcard .diff ins { color: #FFFFFF; font-weight: 600; border: 0; }
.pill-split .caret-btn { border-radius: 14px; width: 22px; }
.pill-split { padding: 3px 4px; }
.strip .pbtn { margin: -3px -7px -3px 6px; height: 24px; }
.p8 .pbtn { height: 26px; }
.pmenu { width: 252px; }
.legend { display: flex; gap: 14px; font: 11px/16px var(--font-ui); color: var(--pill-muted); }
.legend del { text-decoration: line-through; } .legend ins { text-decoration: none; border-bottom: 1.5px solid #E6E8ED; color: var(--pill-text); }
.pmenu .mi .hint { letter-spacing: .04em; }
/* the pill on hover: one capsule per mode */
.trio { display: flex; gap: 6px; align-items: center; }
.trio .cap { position: relative; height: 34px; border-radius: 17px; background: var(--pill-shell);
  border: 1px solid var(--pill-hairline-outer); box-shadow: inset 0 1px 0 var(--pill-hairline-top), 0 6px 16px rgb(0 0 0 / .22);
  display: flex; align-items: center; padding: 3px; gap: 0; }
.trio .tseg, .trio .tchev { position: relative; height: 26px; border-radius: 13px; display: grid; place-items: center; color: var(--pill-muted); }
.trio .tseg { width: 38px; } .trio .tchev { width: 24px; }
.trio .tchev .icon { width: 14px; height: 14px; }
.trio .mglyph { width: 18px; height: 18px; }
.trio .is-hover { background: var(--pill-chip); color: var(--pill-text); box-shadow: inset 0 0 0 1px #2F343E; }
.trio-pop { position: absolute; bottom: calc(100% + 11px); left: 50%; transform: translateX(-50%); z-index: 2; white-space: nowrap; }
.trio .tchev .trio-pop:has(.pmenu) { left: auto; right: -3px; transform: none; }
.cell .ptip { border-radius: 999px; padding: 7px 14px; font: 500 13px/18px var(--font-ui); }
.cicon { display: grid; place-items: center; } .cicon .icon { width: 16px; height: 16px; }
.pcard .kbd { background: transparent; color: var(--pill-text); border-color: #4A505C; height: 20px; min-width: 20px; font-size: 11px; }
.pmenu .mi-ic { width: 16px; display: grid; place-items: center; color: var(--pill-muted); }
.pmenu .mi.on .mi-ic { color: var(--pill-text); }
.pmenu .mi.dim { color: var(--pill-muted); }
.ptip { padding: 5px 9px; border-radius: 7px; background: #0E1013; color: #E6E8ED; font: 12px/16px var(--font-ui);
        box-shadow: 0 0 0 1px #2E323B, 0 6px 16px rgb(0 0 0 / .3); display: flex; gap: 8px; align-items: center; }
.ptip .kbd { background: transparent; color: inherit; border-color: #4A505C; height: 18px; min-width: 18px; font-size: 11px; padding: 0 4px; }
.diff { font: 13px/19px var(--font-ui); color: var(--pill-text); padding: 8px 10px; border-radius: 8px; background: #14161A; }
.diff del { color: #E8857C; text-decoration: line-through; text-decoration-color: #E8857C; }
.diff ins { color: #6FE0AE; text-decoration: none; border-bottom: 1px solid #3E8F6B; }
.p8 { display: grid; gap: 2px; margin-top: 2px; }
.p8 .l { display: flex; gap: 8px; align-items: center; padding: 5px 0; border-top: 1px solid var(--pill-line); }
.p8 .l:first-child { border-top: 0; }
.p8 .l .k { color: var(--pill-muted); width: 92px; flex: none; }
.p8 .l .v { flex: 1; }
.pbtn.sm { height: 22px; padding: 0 9px; font-size: 11px; }
.answer-line { color: var(--pill-muted); }
.cell .pcard { width: 300px; max-width: 100%; }
.cell .strip { max-width: min(330px, 100%); }
.strip .kbd { background: transparent; color: inherit; border-color: #4A505C; height: 18px; min-width: 18px; font-size: 11px; padding: 0 4px; border-bottom-width: 1px; }
.pcard .acts { flex-wrap: wrap; }
"""


def doc(title, body, cols=3, rows=2):
    return f"""<!doctype html><html lang="en" data-theme="light"><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="../../system/tokens.css"><link rel="stylesheet" href="../../system/components.css">
<style>{DESK_CSS} .grid {{ grid-template-columns: repeat({cols}, minmax(0, 1fr)); grid-template-rows: repeat({rows}, minmax(0, 1fr)); }}</style></head>
<body>{SPRITE}<div class="desk"><div class="grid">{body}</div></div></body></html>"""


def cell(cap, *stack, dark=False):
    return f'<div class="cell {"dark" if dark else ""}"><div class="stack">{"".join(stack)}</div><div class="cap">{cap}</div></div>'


# ------------------------------------------------------------------ boards
def board_rest():
    return doc("Pill · rest and split", "".join([
        cell("1 · Rest. gen.py, unchanged. Wordless.", pill()),
        cell("2 · Rest in an app that holds drafts.", tooltip("Terminal holds a draft until you send it"), pill(mark="draft")),
        cell("3 · Rest, pinned to Terminal.", tooltip("Pinned: everything lands in Terminal"), pill(mark="pin").replace('class="pill "', 'class="pill pinned"')),
        cell("4 · Pointing at it: one capsule per mode. Over Dictate.", split("dictate", f'Dictate {k("⌃⌘")}')),
        cell("5 · Over Refine. A click starts Refine once.", split("refine", f'Refine {k("⌥⇧X")}')),
        cell("6 · Over Refine’s menu button.", split("refine-menu", "How Refine writes")),
    ]), cols=3, rows=2)


def board_menus():
    refine_menu = pmenu("Refine writes as", [
        ("check", "Prompt", "⌥⇧1", "on"), (None, "Email", "⌥⇧2"), (None, "Chat message", ""), (None, "Tidy up", ""), "-",
        (None, "Hold drafts in Terminal", ""), ("open", "Edit styles…", "")])
    ask_menu = pmenu("Ask answers as", [
        ("check", "Architect", "⌥⇧4", "on"), (None, "Sceptic", ""), (None, "Plain", ""), "-",
        ("folder", "Project: billing", "›"), ("plus", "New conversation", ""), ("open", "Edit lenses…", "")])
    right_menu = pmenu("", [
        ("paste", "Paste last", "⌥⇧Z"), ("pin", "Pin to Terminal", ""), (None, "Hold drafts in Terminal", ""),
        ("app", "Flow in this app…", ""), "-", ("mic", "Microphone", "›"), ("pause", "Hide the pill for an hour", ""), "-", ("home", "Open Flow", ""), ("note", "Open notes", "⌥⇧S"), "-",
        ("close", "Hide the pill", ""), ("stopped", "Quit Flow", "⌃⌥Q")])
    return doc("Pill · menus", "".join([
        cell("7 · Refine’s menu opens from its chevron: styles and their keys (C3).", split("refine-menu", above=refine_menu)),
        cell("8 · Ask’s menu opens from its chevron: lens and project.", split("ask-menu", above=ask_menu)),
        cell("9 · Right-click: the pill’s one menu.", right_menu, pill()),
    ]), cols=3, rows=1)


def board_talk():
    G = P
    return doc("Pill · talking and waiting", "".join([
        cell("10 · Opening the mic: no ring yet, words say so.", strip("Opening the microphone…"), pill(heights=QUIET)),
        cell("11 · Hearing, Dictate. The target read back (P7).", strip("Into Terminal", "send"), pill(state="hearing", heights=HEAR, color=G["HEARING"])),
        cell("12 · Hearing, Refine.", strip("Into Terminal, as a prompt", "send"), pill("REFINE", "hearing", HEAR, G["HEARING"])),
        cell("13 · Hearing, Ask.", strip("A question about billing", "ask"), pill("ASK", "hearing", HEAR, G["HEARING"])),
        cell("14 · Hands-free, with a stop.", f'<div class="strip"><span>Hands-free</span><button class="pbtn">Stop</button></div>', pill(state="hearing", heights=HEAR, color=G["HEARING"])),
        cell("15 · Let go: the last words still arriving.", strip("Finishing what you said"), pill(state="hearing", heights=TAIL, color=G["HEARING"])),
        cell("16 · Silence during the hold: amber, said in time.", strip("Hearing nothing from AirPods Pro", "mic-off"), pill(state="needs-you", dim=X["DIMBAR_RECOVER"])),
        cell("17 · Waiting on Refine.", strip("Rewriting your words · 4 s"), pill("REFINE", "waiting", color=G["WAITING"], lit=6)),
        cell("18 · Waiting on Ask; the answer opens in the Flow window.", strip("Answering · 9 s"), pill("ASK", "waiting", color=G["WAITING"], lit=9)),
        cell("19 · Pressed while Flow is still starting.", strip("Starting up. Listening in a moment."), pill()),
        cell("20 · Esc: cancelled, with the way back.", f'<div class="strip"><span>Cancelled</span><button class="pbtn">Recover</button></div>', pill()),
        cell("21 · Landed (Dictate): quiet.", strip("Pasted in Slack", "check"), pill()),
        cell("21b · Held in an app Flow ignores.", strip("Flow doesn’t listen in 1Password", "info"), pill()),
    ]), cols=5, rows=3)


def board_refine():
    G = P
    return doc("Pill · Refine outcomes", "".join([
        cell("22 · Refine landed (P3). Leaves on its own after 8 s.",
             card("Rewritten as an email", "Three changes.", ["See changes", "Undo"], "refine", primary=False), pill("REFINE")),
        cell("23 · See changes, opened.",
             card("Rewritten as an email", "Removed words are struck through.", ["Undo", "Done"], "refine",
                  extra='<div class="diff">Hi Ines, <del>so basically</del> the invoice <del>is gonna</del> <ins>will</ins> go out tomorrow morning<del>, yeah</del>, with the new figures. <ins>Thanks for waiting.</ins></div>'
),
             pill("REFINE")),
        cell("24 · Nothing to change: said, not silent.", strip("Already reads well", "check"), pill("REFINE")),
        cell("25 · Refine failed: the words landed as said.",
             card("Pasted as you said it", "Refine didn’t finish in time.", ["Try again"], "warning"), pill("REFINE", "needs-you", dim=X["DIMBAR_RECOVER"])),
        cell("26 · One email over several holds.",
             card("Still writing this email", "Your next hold adds to it.", ["See it", "Start fresh"], "refine", primary=False), pill("REFINE")),
        cell("27 · How Flow works in this app (P8), from the menu.",
             card("How Flow works in Terminal", "", [], "app", extra=(
                 '<div class="p8">'
                 f'<div class="l"><span class="k">Refine writes</span><span class="v">A prompt</span><button class="pbtn">Change</button></div>'
                 '<div class="l"><span class="k">Hold a draft</span><span class="v">No, paste at once</span><button class="pbtn">Change</button></div>'
                 '<div class="l"><span class="k">Pinned</span><span class="v">No</span><button class="pbtn">Pin</button></div></div>')), pill()),
    ]), cols=3, rows=2)


def board_cards():
    G = P
    nd, ed = X["DIMBAR_RECOVER"], X["DIMBAR_ERROR"]
    return doc("Pill · cards that need you", "".join([
        cell("28 · Permission off.", card("Your shortcut can’t reach Flow", "Input Monitoring is off. Clicking the pill still works.", ["Open Input Monitoring"], "warning"), pill(state="needs-you", dim=nd)),
        cell("29 · Learning offer (optional, so no ring).", card("Always write “Kubernetes”?", "You fixed it twice today.", ["Don’t ask again", "Always"], "corrections"), pill()),
        cell("30 · Broken hold.", card("Your 14 words are kept", "Another key was pressed before you let go.", ["Discard", "Paste in Terminal"], "warning"), pill(state="needs-you", dim=nd)),
        cell("31 · Not pasted.", card("Not pasted", "Terminal blocked typing. Your words are on the clipboard.", ["Paste again"], "warning"), pill(state="needs-you", dim=nd)),
        cell("32 · Secure Keyboard Entry.", card("Terminal is blocking typing", "Secure Keyboard Entry is on there.", ["How to turn it off", "Paste again"], "warning"), pill(state="needs-you", dim=nd)),
        cell("33 · Ask job needs a go-ahead.", card("Change 3 files in billing?", "scheduler.py and two tests. Claude Code waits for you.", ["See the plan", "Go ahead"], "ask"), pill("ASK", "needs-you", dim=nd)),
        cell("34 · Busy session.", card("Still answering your last question", "Ask again when it’s done, or stop it now.", ["Stop it"], "ask", primary=False), pill("ASK", "waiting", color=G["WAITING"], lit=11)),
        cell("35 · Key helper stopped.", card("Your shortcut stopped working", "Restart to use it again.", ["Restart"], "error"), pill(state="wrong", dim=ed)),
        cell("36 · Mic unplugged mid-hold.", card("AirPods disconnected", "Your 12 words are kept.", ["Use MacBook mic", "Paste them"], "mic-off"), pill(state="needs-you", slash=True, dim=nd)),
        cell("37 · No mic at all.", card("No microphone", "Plug one in, or pick another.", ["Choose microphone"], "mic-off"), pill(state="wrong", slash=True, dim=ed)),
        cell("38 · Hold ceiling: the key-up never came.", card("Stopped after 2 minutes", "The keys seemed stuck. Your words are kept.", ["Discard", "Paste them"], "warning"), pill(state="needs-you", dim=nd)),
        cell("39 · Copied, not pasted (Lite).", strip(f'Copied. Press {k("⌘V")} to paste.', "copy"), pill()),
    ]), cols=4, rows=3)


BOARDS = {"1-rest-split": board_rest, "1b-menus": board_menus, "2-talking-waiting": board_talk, "3-refine": board_refine, "4-cards": board_cards}

if __name__ == "__main__":
    for name, fn in BOARDS.items():
        (OUT / f"{name}.html").write_text(fn(), encoding="utf-8")
    print(len(BOARDS), "boards")


