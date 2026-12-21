import json
import unittest
from pathlib import Path

from flow.home.server import HomeServer
from flow.home.window import find_browser
from test_home import Pumped

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


ROOT = Path(__file__).resolve().parent.parent
BROWSER = find_browser()


@unittest.skipUnless(sync_playwright is not None and BROWSER, "Playwright and installed browser")
class TestHistoryNotesAskVisualDom(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.server = HomeServer(self.h.home.api.handle)
        self.server.start()
        self.addCleanup(self.server.stop)
        self.playwright = sync_playwright().start()
        self.addCleanup(self.playwright.stop)
        self.browser = self.playwright.chromium.launch(executable_path=BROWSER[1], headless=True)
        self.addCleanup(self.browser.close)
        self.page = self.browser.new_page(viewport={"width": 1440, "height": 900})
        self.page.set_default_timeout(4000)

    def load_history(self):
        state = {
            "health": "ready", "capturing": False, "level_db": -42,
            "mic": {"name": "MacBook Pro Microphone", "level": 0.36},
            "agent": {"name": "claude", "state": "ready"},
            "model": {"build": "v2-int8", "state": "ready"}, "engine": "parakeet",
            "badges": {"notes": 4, "ask": 11}, "failures": [], "version": "test",
        }
        history = {
            "choice": "keep", "profile": True, "days": 30, "kind": "all", "query": "",
            "total_count": 1, "match_count": 1,
            "counts": {"all": 1, "dictated": 0, "refined": 1, "asked": 0, "set_aside": 0},
            "entries": [{"id": "one", "kind": "refined", "outcome": "refined", "style": "Prompt",
                         "text": "A kept sentence.", "time": "16:42", "app": "Terminal"}],
            "groups": [{"day": "Today", "count": 1, "entries": [
                {"id": "one", "kind": "refined", "outcome": "refined", "style": "Prompt",
                 "text": "A kept sentence.", "time": "16:42", "app": "Terminal"}]}],
            "today": {"words": 1, "pastes": 1},
        }
        self.page.route("**/api/state", lambda route: route.fulfill(json=state))
        self.page.route("**/api/history/list", lambda route: route.fulfill(json=history))
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=history")
        self.page.wait_for_selector(".history-item")

    def test_shared_header_keeps_mode_and_sidebar_across_pages(self):
        self.load_history()
        p = self.page
        p.locator("#sidebar-toggle").click()
        self.assertTrue(p.locator("#sidebar").is_hidden())
        for route in ("history", "notes", "ask", "dictate", "refine", "home", "settings/mac"):
            p.evaluate("route => location.hash = '#/' + route", route)
            p.wait_for_selector("#settings-title" if route.startswith("settings")
                                else f'[data-route="{route}"][aria-current="page"]', state="attached")
            self.assertTrue(p.locator("#sidebar").is_hidden())
            self.assertEqual(p.locator("#app-header").count(), 1)
            was = p.locator("html").get_attribute("data-theme")
            with p.expect_response("**/api/settings/theme") as response:
                p.locator("#appearance").click()
            self.assertTrue(response.value.ok)
            self.assertNotEqual(p.locator("html").get_attribute("data-theme"), was)
            self.assertEqual(p.locator("#app-header details[open]").count(), 0)
            self.assertEqual(self.h.profile.theme, "light" if was == "dark" else "dark")
        p.keyboard.press("Escape")
        p.wait_for_selector(".today-page")
        p.locator("#sidebar-toggle").click()
        self.assertTrue(p.locator("#sidebar").is_visible())

    def test_notifications_follow_active_problems_and_offer_recovery(self):
        self.load_history()
        p = self.page
        p.evaluate("window.flowCoreStopped()")
        p.locator("#alerts-button").click()
        self.assertIn("Dictation has stopped", p.locator("#alerts-list").inner_text())
        self.assertTrue(p.locator('#alerts-list [data-action="restart_dictation"]').is_visible())
        p.keyboard.press("Escape")
        self.assertTrue(p.locator("#alerts-list").is_hidden())

    def test_microphone_deep_link_tests_only_while_open(self):
        actions = []
        def listen(route):
            actions.append(route.request.post_data_json["action"])
            route.fulfill(json={})
        self.page.route("**/api/start/listen", listen)
        self.load_history()
        self.page.evaluate('location.hash = "#/settings/microphone"')
        self.page.wait_for_selector(".listening-mic-page")
        with self.page.expect_request("**/api/start/listen"):
            self.page.keyboard.press("Escape")
        self.page.wait_for_selector(".today-page")
        self.assertEqual(actions, ["start", "stop"])

    def test_home_search_opens_all_history_ready_to_type(self):
        self.load_history()
        data = json.loads((ROOT / "tests/fixtures/today.json").read_text())["populated"]
        self.page.route("**/api/home", lambda route: route.fulfill(json=data))
        self.page.locator('[data-route="home"]').click()
        self.page.locator('[data-act="search-history"]').click()
        self.page.wait_for_selector("#history-q:focus")
        self.page.keyboard.type("export")
        self.assertEqual(self.page.locator("#history-q").input_value(), "export")

    def test_dictionary_correction_and_snippet(self):
        page = self.page
        page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=dictate")
        page.get_by_role("button", name="Add correction").click()
        page.get_by_label("When Flow writes").fill("pair a keet")
        page.get_by_label("Write instead").fill("Parakeet")
        page.get_by_role("button", name="Save correction").click()
        page.get_by_text("Parakeet", exact=True).first.wait_for()
        page.get_by_role("tab", name="Snippets").click()
        page.get_by_role("button", name="Add snippet").click()
        page.get_by_label("Spoken phrase").fill("my closing")
        page.get_by_label("Insert this text").fill("Thank you,\nAlex <&>")
        page.get_by_role("button", name="Save snippet").click()
        page.get_by_role("button", name="Edit my closing").click()
        self.assertEqual(page.get_by_label("Insert this text").input_value(), "Thank you,\nAlex <&>")
        page.get_by_label("Spoken phrase").fill("my sign off")
        page.get_by_role("button", name="Save snippet").click()
        page.get_by_role("button", name="Delete my sign off").click()
        page.get_by_role("button", name="Confirm", exact=True).click()
        page.locator(".spell-example").wait_for()

    def test_dictionary_keyboard(self):
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=dictate")
        example = self.page.locator(".spell-example button")
        example.click()
        self.page.locator('[data-act="correction-add"]').press("Tab")
        self.assertTrue(self.page.locator(".dictate-dialog :focus").count())
        self.page.keyboard.press("Escape")
        self.assertTrue(example.evaluate("el => el === document.activeElement"))
        example.click()
        self.page.keyboard.press("Enter")
        self.page.wait_for_selector(".spelling-table tbody tr")
        self.page.get_by_role("button", name="Undo").click()
        self.page.wait_for_selector(".spelling-table tbody tr", state="detached")

    def test_history_consent_and_pause(self):
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=history")
        choice = self.page.locator(".history-choice")
        self.assertIn("30 days", choice.inner_text())
        choice.locator('[data-act="history-decline"]').click()
        self.page.wait_for_selector(".history-choice", state="visible")
        self.page.get_by_text("History is off", exact=True).first.wait_for()
        self.assertIn("30 days", choice.inner_text())
        choice.locator('[data-act="history-keep"]').click()
        self.page.locator('[data-act="history-pause"]').click()
        self.page.wait_for_selector(".history-paused")
        self.assertNotIn("Dictate something", self.page.locator(".history-empty").inner_text())
        self.page.locator(".history-head-actions button").click()
        self.page.wait_for_selector('[data-act="history-pause"]')

    def test_dictionary_example_can_be_edited_and_saved(self):
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=dictate")
        self.page.locator(".spell-example button").click()
        save = self.page.locator('[data-act="correction-add"]')
        replacement = self.page.locator("#dictate-fix-right")
        self.assertEqual(replacement.input_value(), "OpenAI")
        replacement.fill("")
        self.assertTrue(save.is_disabled())
        replacement.fill("Open AI")
        self.assertTrue(save.is_enabled())
        save.click()
        row = self.page.locator(".spelling-table tbody tr").first
        self.assertIn("Open AI", row.inner_text())

    def test_compact_rail_uses_real_mic_agent_and_drawn_density(self):
        self.load_history()
        status = self.page.locator("#status")
        self.assertEqual(status.locator(".line").count(), 2)
        self.assertIn("MacBook Pro Microphone", status.inner_text())
        self.assertIn("Claude Code, ready", status.inner_text())
        self.assertNotIn("for your words", status.inner_text())
        self.assertEqual(status.locator(".meter i").evaluate_all(
            "bars => bars.map(bar => bar.offsetHeight)"), [4, 7, 10, 6, 9, 5, 4, 4, 4])
        speech = status.get_by_role("link", name="Parakeet")
        self.assertEqual(speech.get_attribute("href"), "#/settings/speech")
        self.assertLess(status.bounding_box()["height"], 100)
        self.assertEqual(status.locator(".line").first.evaluate(
            "(el) => getComputedStyle(el).paddingTop"), "0px")
        self.assertEqual(status.locator(".line").first.evaluate(
            "(el) => getComputedStyle(el).borderTopWidth"), "0px")
        selected = self.page.locator('[data-route="history"] .nav-text')
        self.assertEqual(selected.inner_text(), "History")
        self.assertEqual(selected.evaluate("(el) => getComputedStyle(el).textTransform"), "none")
        self.assertNotIn("Mono", selected.evaluate("(el) => getComputedStyle(el).fontFamily"))

    def test_narrow_history_wraps_every_filter_at_double_text_size(self):
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.page.add_init_script("localStorage.setItem('flow-text-size', '200')")
        self.load_history()
        filters = self.page.locator(".history-filters")
        self.assertTrue(filters.evaluate("(el) => el.scrollWidth <= el.clientWidth"))
        self.assertLessEqual(filters.locator("button").last.evaluate(
            "(el) => el.getBoundingClientRect().right"), 1024)

    def load_module(self, name, data):
        self.page.set_content('<!doctype html><html><head></head><body><main id="page" class="page"></main></body></html>')
        for asset in ("tokens.css", "app.css", f"{name}.css"):
            self.page.add_style_tag(path=str(ROOT / "flow/home/static" / asset))
        self.page.add_script_tag(path=str(ROOT / "flow/home/static/runtime.js"))
        self.page.add_script_tag(path=str(ROOT / "flow/home/static" / f"{name}.js"))
        self.page.evaluate("""
        ({name, data}) => {
          const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
          window.context = {esc, icon: () => '<svg class="icon"></svg>', C: {}, HERE: 'this Mac'};
          document.getElementById('page').innerHTML = FlowPages.render(name, data, context);
        }
        """, {"name": name, "data": data})

    def test_notes_refresh_finds_new_items_without_clearing_search(self):
        from flow.flow_notes import NoteStore
        store = self.h.home.note_store = NoteStore(self.h.folder / "notes")
        store.create("Earlier draft")
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=notes")
        self.page.get_by_role("searchbox", name="Search notes").fill("agenda")
        self.page.locator(".no-notes").wait_for()
        store.create("Team agenda")
        self.page.get_by_role("button", name="Refresh notes").click()
        self.page.get_by_role("button", name="Open Team agenda").wait_for()
        self.assertEqual(self.page.locator(".notecard:visible").count(), 1)
        self.assertEqual(self.page.locator("#notes-search").input_value(), "agenda")

    def test_notes_columns_reflow_with_window_width_and_zoom(self):
        notes = json.loads((ROOT / "tests/fixtures/notes_index.json").read_text(encoding="utf-8"))
        self.load_module("notes", notes)
        self.page.evaluate("""() => {
          const app = document.createElement('div');
          app.className = 'app';
          document.body.append(app);
          app.append(document.querySelector('main'));
        }""")
        for width, zoom, columns in [(1440, 1, 1), (900, 1, 1), (1024, 2, 1), (560, 1, 1)]:
            with self.subTest(width=width, zoom=zoom):
                self.page.set_viewport_size({"width": width, "height": 800})
                self.page.evaluate("(zoom) => document.body.style.zoom = zoom", zoom)
                self.assertEqual(self.page.locator(".notesgrid").evaluate(
                    "(el) => getComputedStyle(el).gridTemplateColumns.split(' ').length"), columns)
                self.assertTrue(self.page.locator("#page").evaluate(
                    "(el) => el.scrollWidth <= el.clientWidth + 1"))

    def test_notes_drawn_titles_borders_density_and_empty_shortcut_line(self):
        notes = json.loads((ROOT / "tests/fixtures/notes_index.json").read_text(encoding="utf-8"))
        self.load_module("notes", notes)
        self.page.evaluate("document.documentElement.style.fontSize = '200%'")
        self.assertEqual(self.page.locator('.notes-head h1').evaluate(
            '(el) => getComputedStyle(el).fontSize'), '28px')
        card = self.page.locator('.notecard').first
        self.assertEqual(card.evaluate('(el) => getComputedStyle(el).borderBottomWidth'), '1px')
        self.assertEqual(card.evaluate('(el) => getComputedStyle(el).minHeight'), '77px')
        self.assertEqual(card.locator('strong').evaluate('(el) => getComputedStyle(el).fontSize'), '14px')
        self.assertEqual(card.locator('p').evaluate('(el) => getComputedStyle(el).lineHeight'), '20px')
        self.assertEqual(card.locator('.m').evaluate('(el) => getComputedStyle(el).fontSize'), '12px')
        hero = self.page.locator('.notes-hero').bounding_box()
        new_box = self.page.locator('[data-act="note-new"]').bounding_box()
        self.assertGreaterEqual(new_box['height'], 40)
        self.assertLessEqual(new_box['y'] + new_box['height'], hero['y'] + hero['height'])
        heights = [card.evaluate('(el) => el.getBoundingClientRect().height')
                   for card in self.page.locator('.notecard').all()]
        self.assertEqual(len(set(heights[:3])), 1)
        self.assertTrue(all(77 <= height <= 84 for height in heights))
        empty = json.loads((ROOT / "tests/fixtures/notes_empty.json").read_text(encoding="utf-8"))
        self.load_module("notes", empty)
        self.page.evaluate("document.documentElement.style.fontSize = '200%'")
        keys = self.page.locator('.notes-head .keys')
        self.assertEqual(keys.locator('.kbd').count(), 3)
        self.assertEqual(self.page.locator('[data-act="note-new"]').count(), 1)
        self.assertLess(keys.bounding_box()['y'], self.page.locator('.notes-hero').bounding_box()['y'])

    def test_ask_drawn_title_separate_keycaps_borders_and_spacing(self):
        data = {
            "shortcuts": {"ask": "ctrl+opt+cmd"}, "cli": "claude",
            "project": {"current": "/work/billing", "recent": ["/work/billing"]},
            "conversations": {"count": 1, "current": {
                "conv": "retry", "title": "Retry: worker or scheduler?", "when": "14:20",
                "turns": 4, "ws_leaf": "billing", "perspective": "Architecture"}, "past": []},
            "history": {"choice": "keep", "keeping": True},
            "perspectives": {"selected": "architecture", "perspectives": [
                {"key": "architecture", "label": "Architecture", "summary": "How it fits together."},
                {"key": "business", "label": "Business", "summary": "Weigh customer value, cost, timing and risk."},
                {"key": "none", "label": "No perspective", "summary": "Answer without an added viewpoint."}]},
        }
        self.load_module("ask", data)
        self.page.evaluate("document.documentElement.style.fontSize = '200%'")
        self.assertEqual(self.page.locator('.ask-head h1').evaluate(
            '(el) => getComputedStyle(el).fontSize'), '28px')
        keys = self.page.locator('.ask-head .kbd')
        self.assertEqual(keys.count(), 3)
        self.assertEqual(keys.all_inner_texts(), ['⌃', '⌥', '⌘'])
        self.assertEqual(self.page.locator('.ask-conversations').evaluate(
            '(el) => getComputedStyle(el).borderTopWidth'), '1px')
        self.assertEqual(self.page.locator('.ask-perspective').first.evaluate(
            '(el) => getComputedStyle(el).borderTopWidth'), '1px')
        self.assertEqual(self.page.locator('.ask-home').evaluate(
            '(el) => getComputedStyle(el).rowGap'), '24px')


if __name__ == "__main__":
    unittest.main()
