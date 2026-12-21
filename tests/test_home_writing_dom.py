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
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page={page}")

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

    def test_sidebar_notes_opens_library_without_opening_editor(self):
        note = self.store.create("Trip plan")
        opened = []

        def record_open(route):
            opened.append(route.request.post_data_json)
            route.fulfill(json={"ok": True})

        self.page.route("**/api/flow-window/open", record_open)
        self.visit("home")
        notes = self.page.locator('#nav [data-route="notes"]')
        for _ in range(2):
            notes.click()
            expect(self.page.locator(".notes-hero [data-act=note-new]")).to_be_visible()
            expect(self.page.locator("#notes-search")).to_be_visible()
            expect(self.page.locator(".notecard strong")).to_have_text(["Trip plan"])
            self.assertEqual(opened, [])
        with self.page.expect_response("**/api/flow-window/open"):
            self.page.locator(".notecard").click()
        self.assertEqual(opened, [{"tab": "notes", "item": note.id, "inline": True}])

    def test_answer_style_and_perspective_stay_independent(self):
        self.visit("ask")
        p = self.page
        expect(p.locator(".ask-answer-style strong")).to_have_text(
            ["Default", "Concise", "Detailed", "Step-by-step", "Bullet points", "Conversational"])
        p.locator('.ask-answer-style[data-key="concise"]').click()
        expect(p.locator(".ask-answer-style.on strong")).to_have_text("Concise")
        p.locator('.ask-perspective[data-key="business"]').click()
        expect(p.locator(".ask-perspective.on strong")).to_have_text("Business")
        expect(p.locator(".ask-answer-style.on strong")).to_have_text("Concise")
        p.get_by_role("link", name="Manage answer styles").click()
        expect(p.get_by_role("heading", name="Answer styles", exact=True)).to_be_visible()
        p.locator('[data-act="ask-choice-open"][data-key="concise"]').click()
        p.locator("#ask-choice-text").fill("Keep it brief.")
        p.locator('[data-act="ask-choice-save"]').click()
        expect(p.get_by_text("Keep it brief.", exact=True)).to_be_visible()
        p.get_by_role("link", name="Back to Ask").click()
        expect(p.locator(".ask-perspective.on strong")).to_have_text("Business")
        expect(p.locator(".ask-answer-style.on")).to_contain_text("Keep it brief.")

    def test_perspective_creation_and_selection(self):
        self.visit("ask")
        p = self.page
        expect(p.get_by_role("heading", name="Perspectives")).to_be_visible()
        expect(p.locator(".ask-perspective strong")).to_have_text(["No perspective", "Architecture", "Business"])
        p.locator('[data-act="perspective-new-focus"]').click()
        expect(p.locator("#perspective-new-name")).to_be_focused()
        save = p.locator('[data-act="perspective-new"]')
        expect(save).to_be_disabled()
        p.locator("#perspective-new-name").fill("Reviewer")
        p.locator("#perspective-new-text").fill("Check assumptions.")
        p.locator('[data-act="perspective-new-focus"]').click()
        expect(p.locator("#perspective-new-name")).to_have_value("Reviewer")
        p.locator('.ask-perspective[data-key="business"]').click()
        expect(p.locator('.ask-perspective[data-key="business"]')).to_have_attribute("aria-pressed", "true")
        expect(p.locator("#perspective-new-text")).to_have_value("Check assumptions.")
        save.click()
        style = p.locator(".ask-perspective").filter(has_text="Reviewer")
        style.click()
        expect(style).to_have_attribute("aria-pressed", "true")

    def test_transform_workbench_palette_and_undo(self):
        from unittest.mock import patch
        self.visit("transforms")
        p = self.page
        expect(p.locator(".tx-card")).to_have_count(6)
        p.get_by_role("button", name="Edit Polish").click()
        p.locator("[data-name]").fill("Polished")
        p.locator("[data-save]").click()
        expect(p.locator(".tx-card h3").first).to_have_text("Polished")
        p.locator("#tx-input").fill("One original draft")
        p.keyboard.press("Control+Shift+k")
        search = p.get_by_role("searchbox")
        search.fill("concise")
        with patch("flow.refine.refine", return_value=("Short draft", "")):
            search.press("Enter")
            expect(p.locator("#tx-input")).to_have_value("Short draft")
        expect(p.locator("dialog[open]")).to_have_count(0)
        p.get_by_text("See changes", exact=True).click()
        p.locator("[data-undo]").click()
        expect(p.locator("#tx-input")).to_have_value("One original draft")

    def test_retry_returning_original_words_updates_the_current_selection(self):
        from unittest.mock import patch
        self.visit("transforms")
        p = self.page
        field = p.locator("#tx-input")
        field.fill("Keep rough text here")
        field.evaluate("el=>el.setSelectionRange(5,15)")
        with patch("flow.refine.refine", side_effect=[("polished", ""), ("rough text", "")]) as agent:
            p.get_by_role("button", name="Apply Polish", exact=True).click()
            expect(field).to_have_value("Keep polished here")
            p.get_by_text("See changes", exact=True).click()
            p.get_by_role("button", name="Retry", exact=True).click()
            expect(field).to_have_value("Keep rough text here")
            self.assertEqual([call.args[0] for call in agent.call_args_list], ["rough text"]*2)
            expect(field).to_be_focused()

    def test_retransform_uses_only_the_last_result_and_undo_restores_that_result(self):
        from unittest.mock import patch
        self.visit("transforms")
        p = self.page
        field = p.locator("#tx-input")
        field.fill("Keep rough text here")
        field.evaluate("el=>el.setSelectionRange(5,15)")
        with patch("flow.refine.refine", side_effect=[("polished words", ""), ("brief", "")]) as agent:
            p.get_by_role("button", name="Apply Polish", exact=True).click()
            expect(field).to_have_value("Keep polished words here")
            p.get_by_text("See changes", exact=True).click()
            p.get_by_label("Transform again").select_option("tx:concise")
            expect(field).to_have_value("Keep brief here")
            self.assertEqual([call.args[0] for call in agent.call_args_list], ["rough text", "polished words"])
        p.get_by_text("See changes", exact=True).click()
        p.get_by_role("button", name="Undo").click()
        expect(field).to_have_value("Keep polished words here")

    def test_delete_in_expanded_notes_confirms_and_refreshes(self):
        from unittest.mock import Mock
        from flow.flow_window import FlowWindow
        keep = self.store.create("Keep this note")
        note = self.store.create("Delete this test note")
        w = self.h.home.flow_window = FlowWindow(self.h.session, self.store)
        w.in_home = True
        w.view = Mock()
        w.open("notes", note.id)
        self.visit("notes&section=editor")
        p = self.page
        delete = p.get_by_role("button", name="Delete note", exact=True)
        delete.click()
        dialog = p.get_by_role("dialog")
        expect(dialog).to_contain_text("all its versions")
        dialog.get_by_text("Cancel").click()
        expect(p.locator(".flow-editor textarea")).to_have_value(note.text)
        delete.click()
        dialog.get_by_text("Delete", exact=True).click()
        expect(p.locator(".flow-editor textarea")).to_have_value(keep.text)
        self.assertEqual([row.id for row in self.store.list()], [keep.id])

    def test_notes_resize_keeps_editor_selection_and_tools(self):
        from unittest.mock import Mock
        from flow.flow_window import FlowWindow
        note = self.store.create("Original note")
        w = self.h.home.flow_window = FlowWindow(self.h.session, self.store)
        w.native_notes = w.in_home = True
        w.view = Mock()
        w.open("notes", note.id)
        p = self.page
        p.add_init_script("""window.sizes = [];
            window.webkit = {messageHandlers:{notesSize:{postMessage:v=>sizes.push(v)}}}""")
        self.visit("notes&section=editor")
        field = p.locator(".flow-editor textarea")
        expect(field).to_be_focused()
        p.locator('[data-cmd="format"]').click()
        field.fill("Unsaved words")
        field.evaluate("el => {window.original = el; el.setSelectionRange(2, 7)}")
        for label, width in [("Compact", 610), ("Expand", 1120)]:
            p.get_by_role("button", name=label, exact=True).click()
            p.set_viewport_size({"width": width, "height": 650})
            expect(field).to_be_visible()
            expect(field).to_be_focused()
            expect(field).to_have_value("Unsaved words")
            expect(p.locator(".note-format")).to_be_visible()
            self.assertEqual(field.evaluate("el=>[el===original,el.selectionStart,el.selectionEnd]"),
                             [True, 2, 7])
        self.assertEqual(p.evaluate("sizes"), [True, False])
        expect(p.locator(".flow-editor footer")).to_contain_text("Saved")
        self.assertEqual(self.store.get(note.id).text, "Unsaved words")

    def test_note_sidebar_save_before_switching_and_rewrite_inline(self):
        from unittest.mock import Mock, patch
        from flow.flow_window import FlowWindow
        note = self.store.create("Original note")
        w = self.h.home.flow_window = FlowWindow(self.h.session, self.store)
        w.in_home = True
        w.view = Mock()
        w.open("notes", note.id)
        self.visit("notes&section=editor")
        p = self.page
        field = p.locator(".flow-editor textarea")
        expect(field).to_be_focused()
        p.get_by_role("button", name="New note", exact=True).click()
        expect(field).to_have_value("")
        expect(field).to_be_focused()
        p.keyboard.type("Bring lunch")
        p.locator(".flow-editor .items").get_by_text("Original note").click()
        expect(field).to_have_value(note.text)
        p.locator(".flow-editor .items").get_by_text("Bring lunch").click()
        expect(field).to_have_value("Bring lunch")
        p.locator('[data-cmd="transforms"]').click()
        with patch("flow.refine.refine", return_value=("- Bring lunch", "")):
            p.locator(".suggestions").get_by_text("Make a list").click()
            expect(field).to_have_value("- Bring lunch")
        expect(field).to_be_focused()
        expect(p.locator("dialog[open]")).to_have_count(0)
        expect(p.locator(".flow-editor footer")).to_contain_text("Saved · 2 words")
        versions = p.locator("[data-choice=restore]")
        expect(versions).to_have_value("")
        versions.select_option(index=1)
        expect(field).to_have_value("Bring lunch")
        expect(field).to_be_focused()
        expect(p.locator(".note-tabs, [data-cmd=close-tab]")).to_have_count(0)
        p.locator(".flow-editor .items").get_by_text("Original note").click()
        expect(field).to_have_value(note.text)
        self.assertEqual(len(self.store.list()), 2)

    def test_transform_selected_note_preserves_surrounding_text_and_detects_change(self):
        from unittest.mock import Mock, patch
        from flow.flow_window import FlowWindow
        note = self.store.create("First original last")
        w = self.h.home.flow_window = FlowWindow(self.h.session, self.store)
        w.in_home = True
        w.view = Mock()
        w.open("notes", note.id)
        self.visit("notes&section=editor")
        p = self.page
        field = p.locator(".flow-editor textarea")
        expect(field).to_have_value("First original last")
        field.evaluate("el=>el.setSelectionRange(6,14)")
        p.keyboard.press("Meta+Shift+k")
        with patch("flow.refine.refine", return_value=("updated", "")) as agent:
            p.get_by_role("searchbox", name="Find a transform").press("Enter")
            expect(field).to_have_value("First updated last")
            self.assertEqual(agent.call_args.args[0], "original")
        expect(field).to_be_focused()
        p.wait_for_timeout(500)
        self.assertEqual(self.store.get(note.id).text, "First updated last")
        field.evaluate("el=>el.value='Newer draft'")
        p.get_by_text("See changes", exact=True).click()
        p.locator("[data-undo]").click()
        expect(p.locator("dialog [role=status]")).to_contain_text("draft changed")
        expect(field).to_have_value("Newer draft")

    def test_palette_in_ask_preserves_unsent_draft_and_undo(self):
        from unittest.mock import Mock, patch
        from flow.flow_window import FlowWindow
        w = self.h.home.flow_window = FlowWindow(self.h.session, self.store)
        w.in_home = True
        w.view = Mock()
        w.view.capture_input.return_value = ""
        w.view.set_capture_input.side_effect = lambda value: setattr(w.view.capture_input, "return_value", value)
        w.open("conversations")
        self.visit("ask&section=editor")
        p = self.page
        field = p.locator(".flow-editor textarea")
        field.fill("Try this question")
        p.keyboard.press("Meta+Shift+k")
        with patch("flow.refine.refine", return_value=("New question", "")):
            p.get_by_role("searchbox", name="Find a transform").press("Enter")
            expect(field).to_have_value("New question")
        expect(field).to_be_focused()
        p.wait_for_timeout(450)
        self.assertEqual(w.view.capture_input(), "New question")
        p.get_by_text("See changes", exact=True).click()
        p.locator("[data-undo]").click()
        expect(field).to_have_value("Try this question")
        self.assertFalse(self.h.session.exchanges)

    def test_native_shortcut_rewrites_once_without_opening_review(self):
        import time
        from unittest.mock import Mock, patch
        from flow.transforms import TransformRequest
        selection = Mock(text="A selected sentence.")
        self.h.home.transform_request = TransformRequest("id", "tx:concise", selection, time.monotonic())
        with patch("flow.refine.refine", return_value=("A sentence.", "")) as agent:
            self.visit("transforms")
            p = self.page
            expect(p.locator(".tx-notice")).to_contain_text("See changes")
            expect(p.locator("dialog[open]")).to_have_count(0)
            agent.assert_called_once()
            selection.replace.assert_called_once_with("A sentence.")

    def test_cleanup_preview_is_local_and_preserves_refine_drafts(self):
        self.visit("refine")
        p = self.page
        p.get_by_role("button", name="Edit Prompt").click()
        p.locator("#style-text").fill("Keep every date.")
        p.get_by_role("button", name="Auto cleanup", exact=True).click()
        expect(p.locator("#cleanup-light")).to_have_attribute("aria-pressed", "true")
        original = self.h.profile.refine_kind
        sample = "Um, we are meeting in order to plan the trip."
        p.get_by_label("Try a sentence").fill(sample)
        expect(p.locator("#cleanup-none .cleanup-result")).to_have_text(sample)
        expect(p.locator("#cleanup-light .cleanup-result")).to_have_text("We are meeting in order to plan the trip.")
        expect(p.locator("#cleanup-medium .cleanup-result")).to_have_text("We are meeting to plan the trip.")
        self.assertEqual(self.h.profile.cleanup_level, "light")
        p.locator("#cleanup-medium").click()
        expect(p.locator("#cleanup-medium")).to_have_attribute("aria-pressed", "true")
        self.assertEqual(self.h.profile.cleanup_level, "medium")
        self.assertEqual(self.h.profile.refine_kind, original)
        p.get_by_role("button", name="Styles", exact=True).click()
        expect(p.locator("#style-text")).to_have_value("Keep every date.")
        p.locator("#writing-cleanup").click()
        expect(p.locator("#cleanup-medium")).to_have_attribute("aria-pressed", "true")
        expect(p.locator("#cleanup-sample")).not_to_have_value(sample)

    def test_cleanup_failed_save_keeps_the_selected_level(self):
        self.page.route("**/api/dictate/cleanup", lambda route: route.fulfill(
            status=400, json={"error":"Could not save."}))
        self.visit("refine")
        self.page.locator("#writing-cleanup").click()
        self.page.locator("#cleanup-none").click()
        expect(self.page.locator("#cleanup-none")).to_be_enabled()
        expect(self.page.locator("#cleanup-light")).to_have_attribute("aria-pressed", "true")

    def test_switching_examples_keeps_the_style_and_uses_the_shown_text(self):
        from unittest.mock import patch
        self.visit("refine")
        p = self.page
        original = p.locator(".stylecard.on").get_attribute("data-style")
        previous = p.locator(".stylecard[data-style=message] .out").inner_text()
        personal = p.get_by_role("button", name="Personal", exact=True)
        personal.click()
        expect(personal).to_have_attribute("aria-pressed", "true")
        expect(personal).to_be_focused()
        expect(p.locator(".stylecard[data-style=message] .out")).to_contain_text("Saturday")
        self.assertEqual(p.locator(".stylecard.on").get_attribute("data-style"), original)
        p.get_by_role("button", name="Edit Prompt").click()
        p.locator("#style-text").fill("Keep the timing.")
        sample = p.locator(".style-comparison p").first.inner_text()
        self.assertIn("Saturday", sample)
        with patch("flow.refine.refine", return_value=("Saturday picnic", "")) as agent:
            p.get_by_role("button", name="Preview example").click()
            expect(p.locator(".style-comparison [aria-live]")).to_have_text("Saturday picnic")
            self.assertEqual(agent.call_args.args[0], sample)
            self.assertIn("Keep the timing.", agent.call_args.kwargs["instructions"])
        p.get_by_role("button", name="Work", exact=True).click()
        expect(p.locator("#style-text")).to_have_value("Keep the timing.")
        expect(p.locator(".stylecard[data-style=message] .out")).to_have_text(previous)
        expect(p.locator(".style-comparison")).not_to_contain_text("Saturday picnic")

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

    def test_new_ask_follows_focused_dictation_and_stops_at_search(self):
        from unittest.mock import Mock
        from flow.flow_window import FlowWindow
        w = self.h.home.flow_window = FlowWindow(self.h.session, self.store)
        w.in_home = True
        w.view = Mock()
        w.view.capture_input.return_value = ""
        w.view.set_capture_input.side_effect = lambda text: setattr(w.view.capture_input, "return_value", text)
        w.open("conversations")
        self.visit("ask&section=editor")
        p = self.page
        field = p.locator(".flow-editor textarea")
        p.get_by_label("Conversation options", exact=True).click()
        expect(p.get_by_role("combobox", name="Answer style", exact=True)).to_have_value("default")
        perspective = p.get_by_role("combobox", name="Perspective", exact=True)
        expect(perspective.locator("option:not([value=''])")).to_have_text(["No perspective", "Architecture", "Business"])
        answer = p.get_by_role("combobox", name="Answer style", exact=True)
        field.fill("Keep this draft")
        answer.select_option("concise")
        expect(answer.locator('option[value="concise"][selected]')).to_have_count(1)
        expect(p.locator(".tools")).to_contain_text("Answer style")
        perspective.select_option("business")
        expect(field).to_have_value("Keep this draft")
        expect(answer).to_have_value("concise")
        expect(perspective).to_have_value("business")
        p.locator('.flow-editor [data-cmd="new"]').first.click()
        expect(field).to_be_focused()
        field.fill("Already typed")
        p.wait_for_timeout(500)
        self.assertTrue(w.insert_home_ask("continued speech"))
        expect(field).to_have_value("Already typed continued speech")
        p.get_by_role("searchbox", name="Search library").focus()
        p.wait_for_timeout(350)
        self.assertFalse(w.insert_home_ask("not in search"))
        self.assertFalse(self.h.session.exchanges)

    def test_send_requires_text_and_an_explicit_click(self):
        state = dict(mode="ask", id="chat", rows=[], text="", messages=[], versions=[],
                     perspectives=[], canAsk=True, title="New conversation")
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
