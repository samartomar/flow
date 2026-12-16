"""Exercise the expanded Notes toolbar against a disposable text field."""
from pathlib import Path
import unittest

from flow.home.window import find_browser

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


BROWSER = find_browser()
STATIC = Path(__file__).resolve().parents[1] / "flow/home/static"


@unittest.skipUnless(sync_playwright and BROWSER, "Playwright and installed browser")
class NoteFormatting(unittest.TestCase):
    def setUp(self):
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        browser = pw.chromium.launch(executable_path=BROWSER[1], headless=True)
        self.addCleanup(browser.close)
        self.p = browser.new_page()
        self.p.set_default_timeout(1500)
        self.p.set_content("""<div class="flow-editor fold" style="width:350px;height:240px">
            <article><div id="tools"></div><div class="compose"><textarea></textarea></div></article></div>""")
        for sheet in ("tokens", "app", "editor", "note_format"):
            self.p.add_style_tag(path=str(STATIC / f"{sheet}.css"))
        self.p.add_script_tag(path=str(STATIC / "note_format.js"))
        self.field = self.p.locator("textarea")
        self.p.evaluate("""() => {
          const el = document.querySelector('textarea');
          window.edit = FlowNoteFormat.attach(el,document.querySelector('#tools'));
          el.oninput = () => { window.saved = el.value; edit.refresh(); };
        }""")

    def test_checklist_survives_wrap_scroll_and_toggle(self):
        draft = "A very long paragraph " * 24 + "\nred\nblue"
        self.field.fill(draft)
        self.field.evaluate("(el) => el.setSelectionRange(el.value.length-8, el.value.length)")
        self.p.get_by_role("button", name="Checklist", exact=True).click()
        expected = draft.replace("red\nblue", "- [ ] red\n- [ ] blue")
        expect(self.field).to_have_value(expected)
        self.field.evaluate("el => el.scrollTop=el.scrollHeight")
        check = self.p.get_by_role("checkbox", name="blue")
        check.click()
        self.assertEqual(self.p.evaluate("saved"), expected.replace("[ ] blue", "[x] blue"))
        expect(check).to_be_checked()
        expect(self.p.locator(".note-mirror s")).to_have_text("blue")
        check.click()
        expect(self.field).to_have_value(expected)
        self.p.evaluate("edit.destroy()")
        expect(self.p.get_by_role("checkbox")).to_have_count(0)

    def test_numbering_continues_and_empty_item_ends_list(self):
        self.field.fill("One")
        self.field.press("Control+Shift+7")
        self.field.press("Enter")
        self.p.keyboard.type("Two")
        self.field.press("Enter")
        self.field.press("Enter")
        expect(self.field).to_have_value("1. One\n2. Two\n")
        self.p.keyboard.type("Next")
        self.p.get_by_role("button", name="Heading", exact=True).click()
        expect(self.field).to_have_value("1. One\n2. Two\n# Next")
        self.p.get_by_role("button", name="Bulleted list", exact=True).click()
        expect(self.field).to_have_value("1. One\n2. Two\n- Next")

    def test_no_interference_in_ask_or_recording(self):
        for attr in ("el.classList.add('chat')", "el.classList.remove('chat');el.dataset.recording='true'"):
            self.p.locator(".flow-editor").evaluate(f"el => {{ {attr}; edit.refresh(); }}")
            self.field.fill("- [x] Leave me alone")
            self.field.press("Enter")
            expect(self.field).to_have_value("- [x] Leave me alone\n")
            expect(self.p.get_by_role("checkbox")).to_have_count(0)

    def test_inline_styles_preserve_selection_and_native_undo(self):
        self.field.fill("First second last")
        self.field.evaluate("el => el.setSelectionRange(6,12)")
        self.p.get_by_role("button", name="Bold", exact=True).click()
        expect(self.field).to_have_value("First **second** last")
        expect(self.p.locator(".note-mirror strong")).to_have_text("second")
        self.assertEqual(self.field.evaluate("el=>el.value.slice(el.selectionStart, el.selectionEnd)"), "second")
        self.field.press("Control+i")
        expect(self.field).to_have_value("First *second* last")
        expect(self.p.locator(".note-mirror em")).to_have_text("second")
        self.field.press("Control+u")
        expect(self.field).to_have_value("First <u>second</u> last")
        expect(self.p.locator(".note-mirror u")).to_have_text("second")
        self.p.get_by_role("button", name="Inline code", exact=True).click()
        expect(self.field).to_have_value("First `second` last")
        expect(self.p.locator(".note-mirror code")).to_have_text("second")
        self.p.get_by_role("button", name="Inline code", exact=True).click()
        expect(self.field).to_have_value("First second last")
        self.p.evaluate("document.execCommand('undo')")
        expect(self.field).to_have_value("First `second` last")

    def test_link_validation_and_rich_copy(self):
        self.field.fill("Use the guide now")
        self.field.evaluate("el => el.setSelectionRange(8,13)")
        self.field.press("Control+k")
        url = self.p.get_by_role("textbox", name="Link address")
        expect(url).to_be_focused()
        url.fill("javascript:alert(1)")
        url.press("Enter")
        expect(self.field).to_have_value("Use the guide now")
        url.fill("https://example.com/guide")
        url.press("Enter")
        expect(self.field).to_have_value("Use the [guide](https://example.com/guide) now")
        expect(self.p.locator(".note-mirror a")).to_have_text("guide")
        clipboard = self.field.evaluate("""el => {
          const clipboardData = new DataTransfer();
          el.dispatchEvent(new ClipboardEvent('copy',{clipboardData}));
          return [clipboardData.getData('text/plain'),clipboardData.getData('text/html')];
        }""")
        self.assertEqual(clipboard[0], "guide")
        self.assertIn('<a href="https://example.com/guide">guide</a>', clipboard[1])

    def test_pending_style_and_recording_guards(self):
        self.field.press("Control+b")
        self.p.keyboard.type("Launch")
        self.field.press("Control+b")
        self.p.keyboard.type(" today")
        expect(self.field).to_have_value("**Launch** today")
        self.p.locator(".flow-editor").evaluate("el=>{el.dataset.recording='true';edit.refresh()}")
        expect(self.p.locator(".note-mirror")).to_be_hidden()
        expect(self.field).not_to_have_class("note-painted")
        self.field.press("Control+i")
        expect(self.field).to_have_value("**Launch** today")

    def test_checked_task_hides_delimiters_until_editing_source(self):
        source = "Plan\n- [x] **Confirm** the room"
        self.field.fill(source)
        marker = self.p.locator(".note-delimiter").first
        expect(marker).to_be_hidden()
        expect(self.p.get_by_role("checkbox", name="Confirm the room")).to_be_checked()
        self.field.evaluate("(el) => el.setSelectionRange(12,12)")
        expect(marker).to_be_visible()
        self.field.evaluate("(el) => el.setSelectionRange(13,20)")
        expect(marker).to_be_hidden()
        expect(self.field).to_have_value(source)

    def test_markup_stays_literal_in_fences_and_cannot_inject_html(self):
        self.field.fill("```\n**plain**\n- [ ] literal\n```\n**<img src=x>**")
        expect(self.p.locator(".note-mirror img")).to_have_count(0)
        expect(self.p.locator(".note-mirror strong")).to_have_text("<img src=x>")
        expect(self.p.get_by_role("checkbox")).to_have_count(0)

    def test_whole_note_copy_keeps_links_and_code_without_interpreting_html(self):
        self.field.fill("**Report** [agenda](https://example.org) <img src=x>\n```\n**literal**\n```")
        contents = self.p.evaluate("""async () => {
          window.ClipboardItem = class {constructor(items) {this.items=items;}};
          Object.defineProperty(navigator, "clipboard", {value:{write:async ([item])=>({
            html:await item.items["text/html"].text(),plain:await item.items["text/plain"].text()
          })}});
          return await edit.copyNote();
        }""")
        self.assertIn("<strong>Report</strong>", contents["html"])
        self.assertIn("**literal**", contents["html"])
        self.assertNotIn("<img", contents["html"])
        self.assertIn("Report agenda (https://example.org)", contents["plain"])
