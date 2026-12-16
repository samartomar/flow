"""Flow's one icon set, drawn in the pill's glyph language (design/compact/gen.py mic()).

16 x 16 box, stroke 1.4 (Gate 1, C7), round caps and joins, no fills except a dot the
stroke's own size. Colour comes from the caller (currentColor). Flow's own drawing, so
it bundles with no licence question. Run `python3 icons.py` to write icons.svg (a sprite
of <symbol>s) and icons.md (the list, with where each is used).

The pill's mic keeps gen.py's 14 x 18 drawing exactly; `mic` here is the same shape
fitted to the 16 box for Home and menus.
"""
import importlib.util
from pathlib import Path

OUT = Path(__file__).resolve().parent
_SPEC = importlib.util.spec_from_file_location("flow_design_tokens_for_icons", OUT / "tokens.py")
tokens = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(tokens)
S = tokens.STROKE

ICONS = {
    # the three jobs
    "mic": ('<rect x="5.6" y="1.6" width="4.8" height="8.4" rx="2.4"/><path d="M3.2 7.6a4.8 4.8 0 0 0 9.6 0"/><path d="M8 12.4v2.2"/>', "Dictate; mic rows; first run"),
    "mic-off": ('<rect x="5.6" y="1.6" width="4.8" height="8.4" rx="2.4"/><path d="M3.2 7.6a4.8 4.8 0 0 0 9.6 0"/><path d="M8 12.4v2.2"/><path d="M2.4 2.2 13.6 14"/>', "mic blocked / unplugged"),
    "refine": ('<path d="M10.6 2.6 13.4 5.4 6 12.8 2.6 13.4 3.2 10Z"/><path d="M9.2 4 12 6.8"/>', "Refine, Styles"),
    "ask": ('<path d="M2.6 4.4a1.8 1.8 0 0 1 1.8-1.8h7.2a1.8 1.8 0 0 1 1.8 1.8v4.8a1.8 1.8 0 0 1-1.8 1.8H7.2L4.4 13.4V11h0a1.8 1.8 0 0 1-1.8-1.8Z"/>', "Ask, Conversations"),
    "perspective": ('<circle cx="7" cy="7" r="4.4"/><path d="M10.2 10.2 13.4 13.4"/><path d="M5 6.2a2.2 2.2 0 0 1 2-1.6"/>', "Perspectives"),
    "note": ('<path d="M3.6 2.6h6.2l2.6 2.6v8.2H3.6Z"/><path d="M9.8 2.6v2.6h2.6"/><path d="M5.8 8.2h4.4M5.8 10.6h3"/>', "Scratchpad notes, Flow window"),
    # navigation
    "home": ('<path d="M2.6 7.2 8 2.8l5.4 4.4"/><path d="M4 6.2v7.2h8V6.2"/><path d="M6.6 13.4V10h2.8v3.4"/>', "Home"),
    "history": ('<path d="M2.8 8a5.2 5.2 0 1 0 1.5-3.7"/><path d="M2.6 2.6v2.2h2.2"/><path d="M8 5.2V8l1.9 1.4"/>', "History"),
    "voice": ('<path d="M2.6 6.6v2.8M5.3 4.6v6.8M8 2.8v10.4M10.7 4.6v6.8M13.4 6.6v2.8"/>', "Voice; menu-bar Ready"),
    "corrections": ('<path d="M2.8 5.4h8.6"/><path d="M9.4 3.2l2.2 2.2-2.2 2.2"/><path d="M13.2 10.6H4.6"/><path d="M6.6 8.4 4.4 10.6l2.2 2.2"/>', "Corrections"),
    "models": ('<path d="M8 2.6 13.4 5.4 8 8.2 2.6 5.4Z"/><path d="M2.6 8.2 8 11l5.4-2.8"/><path d="M2.6 10.8 8 13.6l5.4-2.8"/>', "Models"),
    "settings": ('<path d="M2.6 4.6h5.2M11 4.6h2.4M2.6 11.4h2.4M8.2 11.4h5.2"/><circle cx="9.4" cy="4.6" r="1.6"/><circle cx="6.6" cy="11.4" r="1.6"/>', "Settings"),
    # actions
    "plus": ('<path d="M8 3.2v9.6M3.2 8h9.6"/>', "add"),
    "close": ('<path d="M4 4l8 8M12 4l-8 8"/>', "close, dismiss, ×"),
    "check": ('<path d="M3.2 8.4 6.6 11.8 12.8 4.6"/>', "done, chosen, passed"),
    "chevron-down": ('<path d="M4.4 6.4 8 10l3.6-3.6"/>', "select, ▾ menus"),
    "chevron-right": ('<path d="M6.4 4.4 10 8l-3.6 3.6"/>', "submenu, row go"),
    "chevron-up": ('<path d="M4.4 9.6 8 6l3.6 3.6"/>', "the split pill's style/perspective menus (▲)"),
    "search": ('<circle cx="7.2" cy="7.2" r="4.4"/><path d="M10.4 10.4 13.4 13.4"/>', "search"),
    "copy": ('<rect x="5.6" y="5.6" width="7.8" height="7.8" rx="1.6"/><path d="M10.4 5.6V4.2a1.6 1.6 0 0 0-1.6-1.6H4.2a1.6 1.6 0 0 0-1.6 1.6v4.6a1.6 1.6 0 0 0 1.6 1.6h1.4"/>', "Copy"),
    "paste": ('<rect x="3.4" y="3.4" width="9.2" height="10" rx="1.6"/><path d="M6 3.4V2.6h4v.8"/><path d="M6 8h4M6 10.4h2.6"/>', "Paste last, Paste it"),
    "undo": ('<path d="M5.4 5.4H10a3.4 3.4 0 0 1 0 6.8H6.2"/><path d="M7.4 3.2 5.2 5.4l2.2 2.2"/>', "My words back, Undo"),
    "edit": ('<path d="M10.6 2.6 13.4 5.4 6 12.8 2.6 13.4 3.2 10Z"/>', "Edit"),
    "trash": ('<path d="M3 4.6h10"/><path d="M6.2 4.6V3h3.6v1.6"/><path d="M4.4 4.6l.6 8.8h6l.6-8.8"/>', "delete (destructive)"),
    "send": ('<path d="M2.8 8h9"/><path d="M8.8 4.6 12.2 8l-3.4 3.4"/>', "Send to <app>, Use as prompt"),
    "stop": ('<rect x="4.2" y="4.2" width="7.6" height="7.6" rx="1.4"/>', "stop a hands-free dictation"),
    "retry": ('<path d="M13.2 8a5.2 5.2 0 1 1-1.5-3.7"/><path d="M13.4 2.6v2.2h-2.2"/>', "Try again, Check again"),
    "diff": ('<path d="M4.6 2.6v10.8M11.4 2.6v10.8"/><path d="M2.6 5.4h4M9.4 10.6h4M11.4 8.6v4"/>', "See changes (P3)"),
    "more": ('<circle cx="3.6" cy="8" r=".7"/><circle cx="8" cy="8" r=".7"/><circle cx="12.4" cy="8" r=".7"/>', "more actions"),
    "keep": ('<path d="M4.4 2.6h7.2v10.8L8 10.8l-3.6 2.6Z"/>', "Keep (an answer)"),
    "speaker": ('<path d="M2.6 6.2h2.2L8 3.4v9.2L4.8 9.8H2.6Z"/><path d="M10.4 5.8a3 3 0 0 1 0 4.4M12.2 4.2a5.4 5.4 0 0 1 0 7.6"/>', "Read aloud; menu-bar speaking"),
    "play": ('<path d="M5 3.4v9.2L12.4 8Z"/>', "play"),
    "pause": ('<path d="M5.6 3.6v8.8M10.4 3.6v8.8"/>', "Pause history"),
    "download": ('<path d="M8 2.6v7.6"/><path d="M4.8 7.2 8 10.4l3.2-3.2"/><path d="M2.8 13.4h10.4"/>', "model download"),
    "open": ('<path d="M9.2 2.6h4.2v4.2"/><path d="M13.4 2.6 7.6 8.4"/><path d="M11.4 9.6v3.8H2.6V4.6h3.8"/>', "open in Settings / system settings"),
    # objects
    "folder": ('<path d="M1.8 4.2A1.4 1.4 0 0 1 3.2 2.8h3l1.4 1.7h4.2a1.4 1.4 0 0 1 1.4 1.4v6.3a1.4 1.4 0 0 1-1.4 1.4H3.2a1.4 1.4 0 0 1-1.4-1.4z"/>', "workspace (gen.py's own folder)"),
    "terminal": ('<rect x="1.6" y="2.6" width="12.8" height="10.8" rx="2"/><path d="M4 5.6 6.8 8 4 10.4M8.6 10.8h3.4"/>', "agent, terminal app"),
    "app": ('<rect x="2.6" y="2.6" width="10.8" height="10.8" rx="2.4"/><path d="M2.6 5.8h10.8"/>', "an app (target window) when no app icon"),
    "keyboard": ('<rect x="1.6" y="4" width="12.8" height="8" rx="1.6"/><path d="M4 6.6h.01M6.4 6.6h.01M8.8 6.6h.01M11.2 6.6h.01M5.2 9.4h5.6"/>', "Shortcuts"),
    "pin": ('<path d="M6.2 2.6h3.6l-.6 4 2.4 2.4H4.4l2.4-2.4Z"/><path d="M8 9v4.4"/>', "Pin to <app> / pinned target"),
    "draft": ('<path d="M3.6 2.6h8.8v10.8H3.6Z"/><path d="M5.8 6h4.4M5.8 8.6h2.6"/>', "draft mark: this app holds drafts"),
    "globe": ('<circle cx="8" cy="8" r="5.6"/><path d="M2.4 8h11.2"/><path d="M8 2.4a8.6 8.6 0 0 1 0 11.2a8.6 8.6 0 0 1 0-11.2"/>', "Languages"),
    "shield": ('<path d="M8 2.2 12.8 4v4.2c0 2.8-2 4.8-4.8 5.6C5.2 13 3.2 11 3.2 8.2V4Z"/><path d="M5.8 8.2 7.4 9.8l2.8-3"/>', "privacy receipt (P5), stays on this Mac"),
    "chart": ('<path d="M2.6 13.4h10.8"/><path d="M4.6 11V7.6M8 11V4.4M11.4 11V8.8"/>', "accent numbers (P6)"),
    "chain": ('<path d="M6.8 9.2a2.6 2.6 0 0 0 3.7 0l2-2a2.6 2.6 0 0 0-3.7-3.7l-.6.6"/><path d="M9.2 6.8a2.6 2.6 0 0 0-3.7 0l-2 2a2.6 2.6 0 0 0 3.7 3.7l.6-.6"/>', "Test the whole chain (P4)"),
    "eye": ('<path d="M1.8 8S4 3.6 8 3.6 14.2 8 14.2 8 12 12.4 8 12.4 1.8 8 1.8 8Z"/><circle cx="8" cy="8" r="2"/>', "What Flow heard (P1); Ask's eye"),
    "bell": ('<path d="M4 11.2V7.4a4 4 0 0 1 8 0v3.8l1.2 1.2H2.8Z"/><path d="M6.6 13.6a1.6 1.6 0 0 0 2.8 0"/>', "Sounds"),
    "sun": ('<circle cx="8" cy="8" r="2.8"/><path d="M8 1.8v1.4M8 12.8v1.4M1.8 8h1.4M12.8 8h1.4M3.6 3.6l1 1M11.4 11.4l1 1M3.6 12.4l1-1M11.4 4.6l1-1"/>', "theme: light"),
    "moon": ('<path d="M12.8 9.6A5.4 5.4 0 0 1 6.4 3.2a5.4 5.4 0 1 0 6.4 6.4Z"/>', "theme: dark"),
    # status
    "info": ('<circle cx="8" cy="8" r="5.8"/><path d="M8 7.4v3.6M8 5.2h.01"/>', "info toast, no workspace"),
    "warning": ('<path d="M8 2.6 14 13H2Z"/><path d="M8 6.6v3M8 11.4h.01"/>', "needs you"),
    "error": ('<circle cx="8" cy="8" r="5.8"/><path d="M5.8 5.8l4.4 4.4M10.2 5.8l-4.4 4.4"/>', "wrong, failed"),
    "success": ('<circle cx="8" cy="8" r="5.8"/><path d="M5.4 8.2 7.2 10l3.4-3.8"/>', "passed check, success toast"),
    "working": ('<path d="M8 2.4a5.6 5.6 0 1 1-5.6 5.6"/>', "working (spinner arc; rotates unless reduced motion)"),
    "stopped": ('<circle cx="8" cy="8" r="5.8"/><path d="M5.6 8h4.8"/>', "menu-bar / notification-area Stopped"),
}

HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" style="display:none">\n'
        f'<!-- Flow icons. GENERATED by icons.py. 16 box, stroke {S}, round caps, currentColor. -->\n')


def render_sprite() -> str:
    syms = []
    for name, (body, _) in ICONS.items():
        syms.append(f'<symbol id="i-{name}" viewBox="0 0 16 16" fill="none" stroke="currentColor" '
                    f'stroke-width="{S}" stroke-linecap="round" stroke-linejoin="round">{body}</symbol>')
    return HEAD + "\n".join(syms) + "\n</svg>\n"


def render_markdown() -> str:
    md = ["# Flow icons (generated by icons.py)", "",
          f"{len(ICONS)} icons. 16 × 16, stroke {S}, round caps and joins, no fills except "
          "a stroke-sized dot, colour from the caller. Drawn for Flow, so they bundle with no "
          "third-party licence. The pill's mic is gen.py's 14 × 18 drawing and is not in this set.", "",
          "| icon | used for |", "|---|---|"]
    md += [f"| `{n}` | {use} |" for n, (_, use) in ICONS.items()]
    return "\n".join(md) + "\n"


def write() -> None:
    (OUT / "icons.svg").write_text(render_sprite(), encoding="utf-8")
    (OUT / "icons.md").write_text(render_markdown(), encoding="utf-8")
    print(len(ICONS), "icons")


if __name__ == "__main__":
    write()
