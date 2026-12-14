"""Desktop writing workflows, using disposable notes and a local editor stand-in."""
import unittest

from flow.flow_notes import NoteStore
from flow.home.server import HomeServer
from flow.home.window import find_browser
from test_home import Pumped

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


BROWSER = find_browser()


@unittest.skipUnless(sync_playwright and BROWSER, "Playwright and installed browser")
class WritingPages(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.store = self.h.home.note_store = NoteStore(self.h.folder / "notes")
        self.server = HomeServer(self.h.home.api.handle)
        self.server.start()
        self.addCleanup(self.server.stop)
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        browser = pw.chromium.launch(executable_path=BROWSER[1], headless=True)
        self.addCleanup(browser.close)
        self.page = browser.new_page(viewport={"width": 1120, "height": 720})
        self.page.set_default_timeout(2000)

    def visit(self, page):
        self.page.goto(f"{self.server.origin}/#token={self.server.token}&page={page}")

    def test_windows_setup_uses_desktop_microphone_access_and_explicit_send(self):
        self.page.add_init_script("Object.defineProperty(navigator, 'platform', {value: 'Win32'})")
        self.visit("start")
        expect(self.page.locator(".modes")).to_contain_text("Click Send to ask")
        expect(self.page.locator(".frtop .lights")).to_have_count(0)
        self.page.locator('[data-act="fr-next"]').click()
        expect(self.page.locator(".frcard")).to_contain_text("Allow desktop apps")
        expect(self.page.get_by_role("button", name="Open microphone settings")).to_be_visible()

    def test_first_run_failure_uses_the_available_width(self):
        self.page.route("**/api/state", lambda route: route.fulfill(json={
            "health": "needs_you", "capturing": False, "failures": [{
                "level": 3, "code": "missing_model",
                "sentence": "The speech model is missing. Download it before your next hold.",
                "fix": {"action": "download", "label": "Download speech model"},
            }],
        }))
        self.visit("start")
        banner = self.page.locator(".failure-banner").first
        expect(banner).to_be_visible()
        self.assertLess(banner.bounding_box()["height"], 150)
        self.assertGreater(banner.locator(".note").bounding_box()["width"], 240)
        tools = self.page.locator("#app-header").bounding_box()
        self.assertGreaterEqual(banner.bounding_box()["y"], tools["y"] + tools["height"])

    def test_recent_notes_first(self):
        self.store.create()
        self.store.create("# Team lunch\n\nFriday")
        self.visit("notes")
        expect(self.page.locator(".notecard strong")).to_have_text(["Team lunch", "Untitled note"])

    def test_answer_style_creation_and_selection(self):
        self.visit("ask")
        p = self.page
        p.locator('[data-act="lens-new-focus"]').click()
        expect(p.locator("#lens-new-name")).to_be_focused()
        save = p.locator('[data-act="lens-new"]')
        expect(save).to_be_disabled()
        p.locator("#lens-new-name").fill("Reviewer")
        p.locator("#lens-new-text").fill("Check assumptions.")
        p.locator('[data-act="lens-new-focus"]').click()
        expect(p.locator("#lens-new-name")).to_have_value("Reviewer")
        p.locator('.ask-lens[data-key="business"]').click()
        expect(p.locator('.ask-lens[data-key="business"]')).to_have_attribute("aria-pressed", "true")
        expect(p.locator("#lens-new-text")).to_have_value("Check assumptions.")
        save.click()
        style = p.locator(".ask-lens").filter(has_text="Reviewer")
        style.click()
        expect(style).to_have_attribute("aria-pressed", "true")

    def test_style_drafts_survive_redraws(self):
        self.visit("refine")
        p = self.page
        p.get_by_role("button", name="Edit Prompt").click()
        p.locator("#style-text").fill("Keep all dates.")
        new_style = p.locator('[data-act="style-new-focus"]')
        new_style.click()
        expect(p.locator("#style-text")).to_have_value("Keep all dates.")
        p.locator("#style-new-name").fill("Checklist")
        new_style.click()
        expect(p.locator("#style-new-name")).to_have_value("Checklist")

    def test_style_shortcut_tab_and_escape(self):
        self.visit("refine")
        p = self.page
        opener = p.locator('[data-act="key-open"]').first
        opener.click()
        field = p.locator("[data-refine-key-recorder]")
        original = field.input_value()
        field.press("Control+9")
        field.press("Tab")
        expect(p.locator('[data-act="key-save"]')).to_be_focused()
        expect(field).to_have_value("ctrl+9")
        p.keyboard.press("Shift+Tab")
        expect(field).to_be_focused()
        p.keyboard.press("Escape")
        expect(opener).to_be_focused()
        expect(field).to_have_count(0)
        opener.click()
        expect(field).to_have_value(original)

    def test_cancel_style_edit(self):
        self.visit("refine")
        p = self.page
        edit = p.get_by_role("button", name="Edit Prompt")
        edit.click()
        original = p.locator("#style-text").input_value()
        p.locator("#style-text").fill("Discard this change.")
        p.locator('[data-act="style-close"]').click()
        expect(edit).to_be_focused()
        edit.click()
        expect(p.locator("#style-text")).to_have_value(original)

    def test_send_requires_text_and_an_explicit_click(self):
        state = dict(mode="ask", id="chat", rows=[], text="", messages=[], versions=[],
                     lenses=[], canAsk=True, title="New conversation")
        actions = []

        def editor(route):
            data = route.request.post_data_json
            actions.append(data["action"])
            if data["action"] == "edit":
                state["text"] = data["value"]
            route.fulfill(json=state)

        p = self.page
        p.route("**/api/flow-window/editor", editor)
        self.visit("ask&section=editor")
        send = p.locator('[data-cmd="ask"]')
        expect(send).to_be_disabled()
        field = p.locator(".flow-editor textarea")
        field.fill("What changed?")
        field.press("Enter")
        expect(send).to_be_enabled()
        expect(p.locator(".flow-editor footer")).to_contain_text("Click Send")
        self.assertNotIn("ask", actions)
        with p.expect_request(lambda req: req.url.endswith("/editor") and req.post_data_json["action"] == "ask"):
            send.click()
        self.assertEqual(state["text"], "What changed?\n")
