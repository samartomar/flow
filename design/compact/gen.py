"""Generate the Flow, compact artboards. Pill/foot markup is shared so every frame agrees."""
from pathlib import Path

from theme import (
    ASK, BG, BAR_GAP, BAR_W, BARS, CHIP, CODE, DIM, DIMBAR, ERROR, HEARING, HEARING_HIT,
    METER_REST_H, METER_UNLIT, MUTED, PANEL_W, PILL_GAP, PILL_H, PILL_PAD_X,
    PILL_RADIUS, PRIMARY_PILL_W, PLACEHOLDER, PRIMARY_FILL, PRIMARY_TEXT, REFINE,
    RING, RING_OUTER, RING_TOP, SHELL, TEXT, DICTATE, WAITING, RECOVER, STRIP,
    STROKE, FONT_BODY, FONT_CAPTION, FONT_LEAD, FONT_SMALL, FONT_TAG,
    RADIUS_1, RADIUS_2, RADIUS_3, RADIUS_4, RADIUS_5, RADIUS_6, RADIUS_9,
    RADIUS_10, RADIUS_12, RADIUS_13, RADIUS_18,
)

OUT = Path(__file__).resolve().parent

HEAD = """<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <script src="./support.js"></script>
</head>
<body>
<x-dc>
<helmet>
  <style>
    @font-face { font-family: "IBM Plex Sans"; src: url(../../flow/assets/fonts/IBMPlexSans-Regular.ttf); font-weight: 400; }
    @font-face { font-family: "IBM Plex Sans"; src: url(../../flow/assets/fonts/IBMPlexSans-Medium.ttf); font-weight: 500; }
    @font-face { font-family: "IBM Plex Sans"; src: url(../../flow/assets/fonts/IBMPlexSans-SemiBold.ttf); font-weight: 600; }
    @font-face { font-family: "IBM Plex Mono"; src: url(../../flow/assets/fonts/IBMPlexMono-Regular.ttf); font-weight: 400; }
    body { margin: 0; background: %(BG)s; font-family: "IBM Plex Sans", system-ui, sans-serif; -webkit-font-smoothing: antialiased; }
    a { color: %(WAITING)s; } a:hover { color: %(WAITING)s; }
    .h { font-size: %(FONT_SMALL)spx; letter-spacing: 1.6px; text-transform: uppercase; color: %(DIM)s; font-family: "IBM Plex Mono", ui-monospace, monospace; margin: 0; }
    .cap { font-size: %(FONT_CAPTION)spx; line-height: 16px; color: %(MUTED)s; margin: 0; text-wrap: pretty; }
    .lead { font-size: %(FONT_LEAD)spx; line-height: 21px; color: %(TEXT)s; margin: 0; text-wrap: pretty; }
    .body { font-size: %(FONT_BODY)spx; line-height: 18px; color: %(TEXT)s; margin: 0; text-wrap: pretty; }
    .raw { font-size: %(FONT_BODY)spx; line-height: 18px; color: %(PLACEHOLDER)s; margin: 0; text-wrap: pretty; }
    .mono { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: %(FONT_CAPTION)spx; color: %(CODE)s; }
    .tag { font-size: %(FONT_TAG)spx; letter-spacing: 1.4px; text-transform: uppercase; color: %(DIM)s; font-family: "IBM Plex Mono", ui-monospace, monospace; }
    .kbd { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: %(FONT_TAG)spx; color: %(PLACEHOLDER)s; border: 1px solid %(RING)s; border-radius: %(RADIUS_4)spx; padding: 1px 5px; }
    .rule { height: 1px; background: %(RING)s; }
    .sw { width: 10px; height: 10px; border-radius: %(RADIUS_5)spx; flex-shrink: 0; }
    .chip { height: 26px; padding: 0 12px; border-radius: %(RADIUS_13)spx; background: %(CHIP)s; color: %(CODE)s; font-size: %(FONT_CAPTION)spx; display: flex; align-items: center; gap: 6px; }
    .send { height: 26px; padding: 0 14px; border-radius: %(RADIUS_13)spx; background: %(PRIMARY_FILL)s; color: %(PRIMARY_TEXT)s; font-size: %(FONT_CAPTION)spx; font-weight: 600; letter-spacing: .2px; display: flex; align-items: center; }
    /* Samar's 2026-12-13 primary control: three capsules, always mounted. */
    .pill { height: %(PILL_H)spx; width: %(PRIMARY_PILL_W)spx; display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
    .capsule { height: %(PILL_H)spx; box-sizing: border-box; border-radius: %(PILL_RADIUS)spx; background: %(SHELL)s; border: 1px solid %(RING_OUTER)s;
               box-shadow: inset 0 1px 0 %(RING_TOP)s; display: flex; align-items: center; padding: 3px; }
    .capsule[data-mode="dictate"] { width: 44px; justify-content: center; }
    .capsule[data-mode="refine"], .capsule[data-mode="ask"] { width: 68px; }
    .mode-mark { width: 38px; height: 26px; display: grid; place-items: center; flex-shrink: 0; }
    .chevron { width: 24px; height: 26px; display: grid; place-items: center; flex-shrink: 0; }
    .foot { align-self: center; }
    .shell { width: %(PANEL_W)spx; background: %(SHELL)s; border: 1px solid %(RING_OUTER)s; border-radius: %(RADIUS_18)spx %(RADIUS_18)spx 0 0; border-bottom: 1px solid %(RING)s; }
    .strip { display: flex; align-items: center; gap: 8px; padding: 10px 14px; border-bottom: 1px solid %(RING)s; background: %(STRIP)s; border-radius: %(PILL_RADIUS)spx %(PILL_RADIUS)spx 0 0; }
    .wsname { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: %(FONT_SMALL)spx; color: %(CODE)s; letter-spacing: .2px; }
    .wsnote { font-size: %(FONT_SMALL)spx; color: %(DIM)s; margin-left: auto; }
    .stack { width: %(PANEL_W)spx; display: flex; flex-direction: column; }
  </style>
</helmet>
""" % dict(BG=BG, SHELL=SHELL, TEXT=TEXT, MUTED=MUTED, DIM=DIM, CHIP=CHIP, RING=RING, RING_TOP=RING_TOP,
           RING_OUTER=RING_OUTER, CODE=CODE, PLACEHOLDER=PLACEHOLDER, WAITING=WAITING,
           PRIMARY_FILL=PRIMARY_FILL, PRIMARY_TEXT=PRIMARY_TEXT, PILL_H=PILL_H,
           PRIMARY_PILL_W=PRIMARY_PILL_W,
           PILL_RADIUS=PILL_RADIUS, PILL_PAD_X=PILL_PAD_X, PILL_GAP=PILL_GAP,
           BAR_GAP=BAR_GAP, BAR_W=BAR_W, METER_REST_H=METER_REST_H, PANEL_W=PANEL_W, STRIP=STRIP,
           FONT_BODY=FONT_BODY, FONT_CAPTION=FONT_CAPTION, FONT_LEAD=FONT_LEAD,
           FONT_SMALL=FONT_SMALL, FONT_TAG=FONT_TAG,
           RADIUS_1=RADIUS_1, RADIUS_2=RADIUS_2, RADIUS_3=RADIUS_3,
           RADIUS_4=RADIUS_4, RADIUS_5=RADIUS_5, RADIUS_6=RADIUS_6,
           RADIUS_9=RADIUS_9, RADIUS_10=RADIUS_10, RADIUS_12=RADIUS_12,
           RADIUS_13=RADIUS_13, RADIUS_18=RADIUS_18)

TAIL = """</x-dc>
</body>
</html>
"""

HEAR = [5, 9, 14, 8, 12, 6, 11, 14, 7, 10, 4, 8, 13, 6, 3]


def mic(color, size=1.0, slash=False):
    w, h = round(14 * size, 1), round(18 * size, 1)
    s = '<path d="M1.6 1.8 12.4 16.2"></path>' if slash else ""
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 14 18" fill="none" stroke="{color}" stroke-width="{STROKE}" stroke-linecap="round">'
            f'<rect x="4.3" y="1.2" width="5.4" height="9.6" rx="2.7"></rect>'
            f'<path d="M1.8 8.4a5.2 5.2 0 0 0 10.4 0"></path><path d="M7 13.6V16.4"></path>{s}</svg>')


def bars(state=None, heights=None, n=BARS, lit=None):
    """`lit` = how many leading bars carry the state colour (the blue left-to-right run)."""
    out = []
    for i in range(n):
        h = heights[i % len(heights)] if heights else METER_REST_H
        if state is None:
            c = DIM
        elif lit is not None:
            c = state if i < lit else METER_UNLIT
        else:
            c = DIMBAR[state]
        out.append(f'<i style="height:{h}px; background:{c}"></i>')
    return "".join(out)


def mode_mark(mode, slash=False):
    if mode == DICTATE:
        return mic(mode, slash=slash)
    if mode == REFINE:
        path = '<path d="M10.6 2.6 13.4 5.4 6 12.8 2.6 13.4 3.2 10Z"></path><path d="M9.2 4 12 6.8"></path>'
    else:
        path = '<path d="M2.6 4.4a1.8 1.8 0 0 1 1.8-1.8h7.2a1.8 1.8 0 0 1 1.8 1.8v4.8a1.8 1.8 0 0 1-1.8 1.8H7.2L4.4 13.4V11h0a1.8 1.8 0 0 1-1.8-1.8Z"></path>'
    return (f'<svg width="18" height="18" viewBox="0 0 16 16" fill="none" stroke="{mode}" '
            f'stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">{path}</svg>')


def chevron():
    return (f'<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="{MUTED}" '
            f'stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">'
            '<path d="M4.4 9.6 8 6l3.6 3.6"></path></svg>')


def pill(mode=DICTATE, state=None, heights=None, foot=False, n=BARS, lit=None, slash=False, extra=""):
    capsules = []
    for item, name in ((DICTATE, "dictate"), (REFINE, "refine"), (ASK, "ask")):
        ring = f"box-shadow: inset 0 1px 0 {RING_TOP}, 0 0 0 1px {state};" if item == mode and state else ""
        menu = f'<span class="chevron">{chevron()}</span>' if item != DICTATE else ""
        capsules.append(
            f'<div class="capsule" data-mode="{name}" style="{ring}">'
            f'<span class="mode-mark">{mode_mark(item, slash=slash and item == mode)}</span>{menu}</div>'
        )
    cls = "pill foot" if foot else "pill"
    return f'<div class="{cls}" style="{extra}">' + "".join(capsules) + "</div>"


def strip(ws="~/dev/products/flow", note="on mic-view", color=HEARING, empty=False):
    if empty:
        icon = (f'<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="{DIM}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">'
                '<circle cx="8" cy="8" r="5.8"></circle><path d="M8 5.4v2.8M8 10.6h.01"></path></svg>')
        name = f'<span class="wsname" style="color: {PLACEHOLDER}">{ws}</span>'
    else:
        icon = (f'<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="{color}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">'
                '<path d="M1.8 4.2A1.4 1.4 0 0 1 3.2 2.8h3l1.4 1.7h4.2a1.4 1.4 0 0 1 1.4 1.4v6.3a1.4 1.4 0 0 1-1.4 1.4H3.2a1.4 1.4 0 0 1-1.4-1.4z"></path></svg>')
        name = f'<span class="wsname">{ws}</span>'
    close = (f'<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="{DIM}" stroke-width="{STROKE}" stroke-linecap="round">'
             '<path d="M4 4l8 8M12 4l-8 8"></path></svg>')
    return f'<div class="strip">{icon}{name}<span class="wsnote">{note}</span>{close}</div>'


COPY_ICON = (f'<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="{MUTED}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">'
             '<rect x="5.5" y="5.5" width="8.2" height="8.2" rx="1.8"></rect>'
             '<path d="M10.5 5.5V4a1.6 1.6 0 0 0-1.6-1.6H3.9A1.6 1.6 0 0 0 2.3 4v5a1.6 1.6 0 0 0 1.6 1.6h1.6"></path></svg>')
FOLDER = lambda c: (f'<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="{c}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">'
                    '<path d="M1.8 4.2A1.4 1.4 0 0 1 3.2 2.8h3l1.4 1.7h4.2a1.4 1.4 0 0 1 1.4 1.4v6.3a1.4 1.4 0 0 1-1.4 1.4H3.2a1.4 1.4 0 0 1-1.4-1.4z"></path></svg>')


def row(left, text, gap=18):
    return (f'<div style="display: flex; align-items: center; gap: {gap}px">{left}'
            f'<div style="display: flex; align-items: center; gap: 9px; flex-grow: 1">{text}</div></div>')


def legend(color, text):
    return f'<div class="sw" style="background: {color}"></div><p class="cap" style="margin: 0">{text}</p>'


def section(title, *parts, gap=14):
    return (f'<div style="display: flex; flex-direction: column; gap: {gap}px"><p class="h">{title}</p>'
            + "".join(parts) + "</div>")


def page(*blocks, pad="36px 34px", gap=28):
    html = HEAD + f'<div style="padding: {pad}; display: flex; flex-direction: column; gap: {gap}px">' + \
        '<div class="rule"></div>'.join(blocks) + "</div>" + TAIL
    constants = {
        "FONT_BODY": FONT_BODY, "FONT_CAPTION": FONT_CAPTION, "FONT_LEAD": FONT_LEAD,
        "FONT_SMALL": FONT_SMALL, "FONT_TAG": FONT_TAG,
        "RADIUS_1": RADIUS_1, "RADIUS_2": RADIUS_2, "RADIUS_3": RADIUS_3,
        "RADIUS_4": RADIUS_4, "RADIUS_5": RADIUS_5, "RADIUS_6": RADIUS_6,
        "RADIUS_9": RADIUS_9, "RADIUS_10": RADIUS_10, "RADIUS_12": RADIUS_12,
        "RADIUS_13": RADIUS_13, "RADIUS_18": RADIUS_18,
    }
    for name, value in constants.items():
        html = html.replace("{" + name + "}px", f"{value}px")
    return html


# ---------------------------------------------------------------- Main
main = page(
    '<div style="display: flex; flex-direction: column; gap: 8px">'
    '<p class="h">1 &nbsp;&middot;&nbsp; Primary pill</p>'
    '<p class="lead">Choose a capsule. Speak. Let go.</p>'
    '<p class="cap">Samar decided on 2026-12-13: the three Dictate / Refine / Ask capsules are the primary control at rest and in every state. 192 &times; 34.</p>'
    '</div>',

    section("Which of the three &mdash; the capsules",
        '<div style="display: flex; flex-direction: column; gap: 16px">'
        + row(pill(DICTATE), legend(DICTATE, f"<b style=\"color:{TEXT}; font-weight:500\">Dictate</b>&nbsp; lands in the window you were in. No panel, no CLI."))
        + row(pill(REFINE), legend(REFINE, f"<b style=\"color:{TEXT}; font-weight:500\">Refine</b>&nbsp; comes back shaped for the repo, in a panel, for you to send."))
        + row(pill(ASK), legend(ASK, f"<b style=\"color:{TEXT}; font-weight:500\">Ask</b>&nbsp; comes back to you as an answer."))
        + '</div>',
        '<div style="display: flex; align-items: center; gap: 8px">'
        '<span class="kbd">click</span><p class="cap">starts one utterance in that capsule.</p>'
        '<span class="kbd" style="margin-left: 6px">chevron</span><p class="cap">opens that mode&rsquo;s own menu.</p>'
        '</div>'),

    section("What Flow is doing &mdash; the ring",
        '<div style="display: flex; flex-direction: column; gap: 16px">'
        + row(pill(REFINE, HEARING, HEAR), legend(HEARING, "Hearing you. The active Refine capsule carries the green ring."))
        + row(pill(REFINE, WAITING, lit=4), legend(WAITING, "The CLI has it. The same active capsule carries the blue ring."))
        + row(pill(REFINE, ERROR, slash=True), legend(ERROR, "Something is wrong. The panel says what."))
        + row(pill(REFINE), legend(DIM, "No ring &mdash; resting. Grey claims no state."))
        + '</div>'),

    section("Where the panel goes",
        '<div style="display: flex; align-items: flex-end; gap: 28px">'
        '<div style="display: flex; flex-direction: column; gap: 8px; align-items: flex-start">'
        + pill(REFINE)
        + '<p class="cap">Dictate mode, or any mode at rest: the three primary capsules alone.</p></div>'
        '<div style="display: flex; flex-direction: column; gap: 8px; align-items: flex-start; flex-grow: 1">'
        '<div style="width: 100%; display: flex; flex-direction: column">'
        f'<div style="background: {SHELL}; border: 1px solid {RING_OUTER}; border-bottom: 1px solid {RING}; border-radius: {RADIUS_18}px {RADIUS_18}px 0 0; height: 96px; display: flex; flex-direction: column; justify-content: flex-end; padding: 12px 14px; gap: 5px">'
        f'<div style="height: 6px; width: 78%; border-radius: {RADIUS_3}px; background: {RING}"></div>'
        f'<div style="height: 6px; width: 92%; border-radius: {RADIUS_3}px; background: {RING}"></div>'
        f'<div style="height: 6px; width: 55%; border-radius: {RADIUS_3}px; background: {RING}"></div>'
        '</div>'
        + pill(REFINE, foot=True, n=40)
        + '</div>'
        '<p class="cap">Refine or Ask: the panel rises above the same primary capsules &mdash; one window, one seam.</p></div>'
        '</div>',
        '<p class="cap">The capsules stay mounted below the panel. Click one again to say more or to reply. Send, Esc, or a click anywhere else closes the panel, leaving the 192 &times; 34 primary control. It never hides and never moves.</p>'),

    section("Actual size",
        '<div style="height: 76px; display: flex; align-items: center"><div style="transform: scale(2); transform-origin: left center">'
        + pill(REFINE, HEARING, [6, 11, 14, 7, 12, 5, 10, 14, 8, 9, 4, 7, 13, 6, 3])
        + '</div></div>',
        '<p class="cap">Drawn at 2&times; here. Drag it anywhere; it never takes focus.</p>'),
)

# ---------------------------------------------------------------- Refine
bullet = lambda t: (f'<div style="display: flex; gap: 8px; align-items: baseline"><span style="width: 3px; height: 3px; border-radius: {RADIUS_2}px; background: {DIM}; flex-shrink: 0; transform: translateY(-3px)"></span>'
                    f'<p class="body">{t}</p></div>')

refine = page(
    '<div style="display: flex; flex-direction: column; gap: 8px">'
    '<p class="h">2 &nbsp;&middot;&nbsp; Refine, against your repo</p>'
    '<p class="lead">The prompt comes back knowing where it is going.</p>'
    '<p class="cap">Flow already holds a workspace. The CLI is handed that repo as its system role, so this is not generic tidying &mdash; it names your files, your commands, your vocabulary.</p>'
    '</div>',

    '<div class="stack">'
    '<div class="shell">'
    + strip()
    + f'<div style="padding: 14px 16px 12px; display: flex; flex-direction: column; gap: 6px; border-bottom: 1px solid {RING}">'
    '<span class="tag">heard</span>'
    '<p class="raw">keep dictate refine and ask as three primary capsules and when i let go it should paste in the window i was in before and also update the doc</p>'
    '</div>'
    '<div style="padding: 14px 16px 12px; display: flex; flex-direction: column; gap: 10px">'
    f'<span class="tag" style="color: {REFINE}">refined for this repo</span>'
    '<p class="body">Keep the three primary Dictate / Refine / Ask capsules in <span class="mono">flow/ui_compact.py</span> mounted in every state.</p>'
    '<div style="display: flex; flex-direction: column; gap: 6px">'
    + bullet('On release, inject the draft into the window that held focus before the pill (<span class="mono">flow/inject.py</span>), not the clipboard.')
    + bullet('Keep the 192 &times; 34 primary geometry and the <span class="mono">PILL_HOLD_SEC</span> threshold as they are.')
    + bullet('Update <span class="mono">docs/product.md</span> to match.')
    + '</div></div>'
    '<div style="padding: 0 16px 14px; display: flex; align-items: center; gap: 8px">'
    f'<div class="chip">{COPY_ICON}Copy</div>'
    '<p class="cap" style="font-size: {FONT_SMALL}px">hold the mic to say more</p>'
    '<div style="margin-left: auto"><div class="send">Send</div></div>'
    '</div></div>'
    + pill(REFINE, foot=True, n=40)
    + '</div>'
    '<p class="cap" style="width: 400px">Send pastes it into the window you were in and closes the panel. Copy leaves the panel up.</p>',

    section("Spoken punctuation, resolved",
        '<p class="cap">You say the key; the text carries the shape. This part is local, so Dictate mode gets it too, with no CLI.</p>'
        '<div style="display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px">'
        f'<div style="background: {SHELL}; border: 1px solid {RING}; border-radius: {RADIUS_10}px; padding: 10px 12px; display: flex; flex-direction: column; gap: 5px">'
        '<span class="tag">said</span><p class="raw" style="font-size: {FONT_CAPTION}px">&hellip; press enter press enter then tab dash fix the tests</p></div>'
        f'<div style="background: {SHELL}; border: 1px solid {RING}; border-radius: {RADIUS_10}px; padding: 10px 12px; display: flex; flex-direction: column; gap: 5px">'
        f'<span class="tag" style="color: {REFINE}">pasted</span><p class="mono" style="margin: 0; line-height: 17px; white-space: pre-line">&hellip;\n\n    - fix the tests</p></div>'
        '</div>'),
)

# ---------------------------------------------------------------- Ask
card = lambda inner, color=ASK: f'<div style="border-left: 2px solid {color}; padding-left: 12px; display: flex; flex-direction: column; gap: 6px">{inner}</div>'

ask = page(
    '<div style="display: flex; flex-direction: column; gap: 8px">'
    '<p class="h">3 &nbsp;&middot;&nbsp; Ask</p>'
    '<p class="lead">Speak a question. It answers about this repo &mdash; or, with no workspace, about anything.</p>'
    '<p class="cap">Same pill, same hold. The only difference is that the answer comes back to you instead of into the window you were typing in.</p>'
    '</div>',

    '<div class="stack">'
    '<div class="shell">'
    + strip(note="grounded")
    + '<div style="padding: 14px 16px 12px; display: flex; flex-direction: column; gap: 12px">'
    '<p class="body">Where does the pill decide it was a hold and not a tap?</p>'
    + card('<p class="body"><span class="mono">PILL_HOLD_SEC</span> in <span class="mono">flow/ui.py</span> &mdash; 0.30&nbsp;s, with a 4&nbsp;px drag slop beside it so a nudge while holding is not read as a move.</p>'
           '<p class="body">A click starts one utterance in the chosen capsule; pointer travel still drags the control.</p>')
    + '</div>'
    '<div style="padding: 0 16px 14px; display: flex; align-items: center; gap: 8px">'
    f'<div class="chip">{COPY_ICON}Copy</div>'
    '<p class="cap" style="font-size: {FONT_SMALL}px">hold the mic to reply</p>'
    '</div></div>'
    + pill(ASK, foot=True, n=40)
    + '</div>'
    '<p class="cap" style="width: 400px">The thread lives in the panel. Esc, or a click anywhere else, closes it; the next hold starts fresh.</p>',

    section("No workspace set",
        '<div class="stack"><div class="shell">'
        + strip(ws="no workspace", note="plain talk with your CLI", empty=True)
        + '<div style="padding: 14px 16px; display: flex; flex-direction: column; gap: 12px">'
        '<p class="body">What is the difference between a mora-timed and a syllable-timed accent?</p>'
        + card('<p class="body">Mora-timed speech gives every mora roughly equal duration &mdash; Japanese counts a long vowel as two. Syllable-timed speech, like Spanish, spends that time per syllable instead&hellip;</p>', RING)
        + '</div></div>'
        + pill(ASK, foot=True, n=40)
        + '</div>',
        '<p class="cap">Nothing is broken without a repo. It is just a conversation, and the strip says so rather than hiding it.</p>'),
)

# ---------------------------------------------------------------- Workspace (right-click)
check = (f'<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="{HEARING}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">'
         '<path d="M3 8.4 6.6 12 13 4.8"></path></svg>')
blank = '<span style="width: 12px; height: 12px; display: block"></span>'


def mrow(icon, label, right="", bg=""):
    style = f' style="background: {bg}"' if bg else ""
    return (f'<div class="mrow"{style}>{icon}<span class="mtxt">{label}</span>'
            f'<span style="margin-left: auto" class="mhint">{right}</span></div>')


menu = (
    '<div class="menu">'
    + mrow(check, "Dictate", "", CHIP)
    + mrow(blank, "Refine")
    + mrow(blank, "Ask")
    + '<div class="msub">click a capsule for one utterance</div>'
    '<div class="sep"></div>'
    + mrow(FOLDER(HEARING), "Switch workspace")
    + '<div class="msub">~/dev/products/flow</div>'
    '<div class="sep"></div>'
    + mrow((f'<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="{MUTED}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">'
            '<path d="M2.6 11.8 8 6.4l1.6 1.6 3.8-3.8"></path><path d="M2.6 13.6h10.8"></path></svg>'), "Workbench setup")
    + '<div class="msub">mic, CLI, where it pastes</div>'
    '</div>'
)

MENU_CSS = f"""<style>
    .menu {{ width: 216px; background: {SHELL}; border: 1px solid {RING_OUTER}; border-radius: {RADIUS_10}px; box-shadow: inset 0 1px 0 {RING_TOP}; padding: 5px 0; }}
    .mrow {{ display: flex; align-items: center; gap: 9px; padding: 7px 12px; }}
    .mtxt {{ font-size: {FONT_CAPTION}px; color: {TEXT}; }}
    .mhint {{ font-size: {FONT_TAG}px; color: {DIM}; }}
    .msub {{ font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: {FONT_SMALL}px; color: {DIM}; padding: 2px 12px 7px 33px; }}
    .sep {{ height: 1px; background: {RING}; margin: 4px 0; }}
    .box {{ width: 360px; background: {SHELL}; border: 1px solid {RING_OUTER}; border-radius: {RADIUS_18}px; overflow: hidden; }}
    .field {{ display: flex; align-items: center; gap: 9px; padding: 12px 14px; border-bottom: 1px solid {RING}; }}
    .typed {{ font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: {FONT_BODY}px; color: {TEXT}; }}
    .caret {{ width: 1px; height: 14px; background: {HEARING}; }}
    .row {{ display: flex; align-items: center; gap: 10px; padding: 9px 14px; }}
    .name {{ font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: {FONT_CAPTION}px; color: {CODE}; }}
    .hit {{ color: {TEXT}; background: {HEARING_HIT}; border-radius: {RADIUS_3}px; }}
    .when {{ font-size: {FONT_SMALL}px; color: {DIM}; margin-left: auto; }}
  </style>"""


def wsrow(name_html, when, color=DIM, bg="", empty=False):
    style = f' style="background: {bg}"' if bg else ""
    if empty:
        icon = (f'<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="{DIM}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round">'
                '<circle cx="8" cy="8" r="5.8"></circle><path d="M8 5.4v2.8M8 10.6h.01"></path></svg>')
    else:
        icon = FOLDER(color).replace('width="14" height="14"', 'width="13" height="13"')
    w = f'<span class="when">{when}</span>' if when else ""
    return f'<div class="row"{style}>{icon}<span class="name">{name_html}</span>{w}</div>'


search_icon = (f'<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="{DIM}" stroke-width="{STROKE}" stroke-linecap="round">'
               '<circle cx="7.2" cy="7.2" r="4.6"></circle><path d="M10.6 10.6 13.6 13.6"></path></svg>')

workspace = page(
    MENU_CSS +
    '<div style="display: flex; flex-direction: column; gap: 8px">'
    '<p class="h">Right-click the pill</p>'
    '<p class="lead">One menu. Mode, workspace, setup.</p>'
    '<p class="cap">There is no preferences window and no tray menu. The pill is the only thing you can right-click, and this is everything it offers.</p>'
    '</div>'
    '<div style="display: flex; align-items: flex-start; gap: 16px; margin-top: 14px">' + pill(DICTATE) + menu + '</div>',

    section("Switch workspace",
        '<div class="box">'
        f'<div class="field">{search_icon}<span class="typed">flo</span><span class="caret"></span></div>'
        '<div style="padding: 6px 0 8px; display: flex; flex-direction: column">'
        + wsrow('~/dev/products/<span class="hit">flo</span>w', "today", HEARING, CHIP)
        + wsrow('~/dev/products/<span class="hit">flo</span>w-lite-notes', "Tue")
        + wsrow('~/work/river<span class="hit">flo</span>w', "Aug 21")
        + wsrow(f'<span style="color: {PLACEHOLDER}">No workspace &mdash; just talk</span>', "", empty=True)
        + '</div>'
        f'<div style="display: flex; align-items: center; gap: 8px; padding: 9px 14px; border-top: 1px solid {RING}">'
        '<span class="kbd">&crarr;</span><span class="cap" style="font-size: {FONT_SMALL}px">set</span>'
        '<span class="kbd" style="margin-left: 6px">esc</span><span class="cap" style="font-size: {FONT_SMALL}px">leave it</span>'
        '</div></div>',
        '<p class="cap">Dictate a few letters, take the top hit. Closed by choosing. Any folder you have ever pointed Flow at is in the list; a new one is typed as a path.</p>'),

    section("Workbench setup",
        '<div class="box">'
        f'<div class="row" style="border-bottom: 1px solid {RING}; padding: 12px 14px">'
        f'<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="{HEARING}" stroke-width="{STROKE}" stroke-linecap="round"><rect x="5" y="1.6" width="6" height="9" rx="3"></rect><path d="M2.4 8.2a5.6 5.6 0 0 0 11.2 0"></path></svg>'
        f'<span class="mtxt">Microphone</span><span class="when" style="color: {MUTED}">Yeti Nano</span></div>'
        f'<div class="row" style="border-bottom: 1px solid {RING}; padding: 12px 14px">'
        f'<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="{HEARING}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5.6 6.8 8 4 10.4M8.6 10.8h3.4"></path><rect x="1.6" y="2.6" width="12.8" height="10.8" rx="2"></rect></svg>'
        f'<span class="mtxt">Agent CLI</span><span class="when" style="color: {MUTED}">claude</span></div>'
        '<div class="row" style="padding: 12px 14px">'
        f'<svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="{MUTED}" stroke-width="{STROKE}" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2.6v8M4.6 7.2 8 10.6l3.4-3.4"></path><path d="M2.6 13.4h10.8"></path></svg>'
        f'<span class="mtxt">On release</span><span class="when" style="color: {MUTED}">paste into last window</span></div>'
        '</div>',
        '<p class="cap">Three lines, each already answered by what Flow found on the machine. Open it when something is wrong; otherwise never.</p>'),
)

# ---------------------------------------------------------------- States
CASE_CSS = f"""<style>
    .case {{ display: flex; flex-direction: column; gap: 9px; padding: 14px 16px; background: {SHELL}; border: 1px solid {RING}; border-radius: {RADIUS_12}px; }}
    .when {{ font-size: {FONT_SMALL}px; letter-spacing: 1.4px; text-transform: uppercase; color: {DIM}; font-family: "IBM Plex Mono", ui-monospace, monospace; }}
    .said {{ font-size: {FONT_BODY}px; line-height: 18px; color: {TEXT}; margin: 0; text-wrap: pretty; }}
    .does {{ font-size: {FONT_CAPTION}px; line-height: 17px; color: {MUTED}; margin: 0; text-wrap: pretty; }}
    .act {{ height: 24px; padding: 0 11px; border-radius: {RADIUS_12}px; background: {CHIP}; color: {CODE}; font-size: {FONT_SMALL}px; display: flex; align-items: center; flex-shrink: 0; }}
  </style>"""


def case(when, p, said, does, act=""):
    a = f'<div class="act">{act}</div>' if act else ""
    return (f'<div class="case"><span class="when">{when}</span>'
            f'<div style="display: flex; align-items: center; gap: 12px">{p}<p class="said" style="flex-grow: 1">{said}</p></div>'
            f'<div style="display: flex; align-items: center; gap: 8px"><p class="does" style="flex-grow: 1">{does}</p>{a}</div></div>')


states = page(
    CASE_CSS +
    '<div style="display: flex; flex-direction: column; gap: 8px">'
    '<p class="h">When it cannot do the thing</p>'
    '<p class="lead">Every fallback keeps the words you already said.</p>'
    '<p class="cap">The rule under all of these: Dictate never depends on the CLI, and nothing you spoke is thrown away because a later step failed. The ring goes red; the panel says the one sentence that explains it and offers the one thing left to do.</p>'
    '</div>'
    '<div style="display: grid; grid-template-columns: repeat(1, minmax(0, 1fr)); gap: 12px; margin-top: 18px">'
    + case("No agent CLI on PATH", pill(DICTATE),
           "Dictate still works. Refine and Ask are simply not offered &mdash; their capsules are unavailable.",
           f'Grey, not red: a smaller Flow, not a broken one. Workbench setup shows <span class="mono">Agent CLI &mdash; none found</span> and takes a path.')
    + case("Microphone blocked or unplugged", pill(DICTATE, ERROR, slash=True),
           "No input device. Holding does nothing but say so.",
           "The one case where the pill refuses the gesture outright, because pretending to listen is worse.", "Open sound settings")
    + case("Held, but nothing was said", pill(DICTATE),
           "Straight back to grey. No panel, no toast, no apology.",
           "Silence is a normal thing to do with a push-to-talk button.")
    + case("Refine failed or took too long", pill(REFINE, ERROR, slash=True),
           "The panel opens holding the raw dictation, exactly as heard.",
           "The CLI's own last line is the message, not a generic failure. Send is still there: unrefined text beats no text.", "Try again")
    + case("Workspace moved or deleted", pill(DICTATE, RECOVER),
           'Needs-you orange once, at launch: <span class="mono">~/work/riverflow</span> is gone.',
           "It falls back to no workspace rather than refining against a path that no longer exists.", "Pick another")
    + case("Cannot type into the window (Lite, macOS and Linux)", pill(DICTATE, HEARING, [8, 12, 6, 10, 4, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3]),
           'The text lands on the clipboard and a line under the pill says <span class="mono">copied &mdash; press Ctrl+V</span>.',
           "Not an error state. It is the last inch of the same flow, done by you instead of by Flow.")
    + '</div>',
)

for name, html in [("Main", main), ("Refine", refine), ("Ask", ask), ("Workspace", workspace), ("States", states)]:
    (OUT / f"{name}.dc.html").write_text(html, encoding="utf-8")
    print(name, len(html))
