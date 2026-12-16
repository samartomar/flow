"""Flow's local Notes and Ask flows, using a disposable Home and draft store."""
import unittest
from unittest.mock import Mock

from flow.flow_notes import NoteStore
from flow.flow_window import FlowWindow
from flow.home.server import HomeServer
from flow.home.window import find_browser
from test_home import Pumped

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None

BROWSER = find_browser()


@unittest.skipUnless(sync_playwright and BROWSER, "Playwright and installed browser")
class NotesInteraction(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.store = self.h.home.note_store = NoteStore(self.h.folder / "notes")
        self.w = self.h.home.flow_window = FlowWindow(self.h.session, self.store)
        self.w.view = Mock()
        self.w.in_home = True
        self.server = HomeServer(self.h.home.api.handle)
        self.server.start()
        self.addCleanup(self.server.stop)
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        browser = pw.chromium.launch(executable_path=BROWSER[1], headless=True)
        self.addCleanup(browser.close)
        self.p = browser.new_page(viewport={"width": 1120, "height": 720})
        self.p.set_default_timeout(2000)

    def visit(self, route):
        self.p.goto(f"{self.server.origin}/#token={self.server.token}&page={route}")

    def test_search_then_open_and_keep_typing(self):
        self.store.create("First note\nA useful checklist")
        self.store.create("Other note")
        self.visit("notes")
        search = self.p.get_by_role("searchbox", name="Search notes")
        expect(search).to_be_visible()
        self.p.keyboard.press("/")
        expect(search).to_be_focused(timeout=1000)
        search.fill("checklist")
        expect(self.p.locator(".notecard:visible")).to_have_count(1)
        self.p.keyboard.press("ArrowDown")
        expect(self.p.locator(".notecard:visible")).to_be_focused()
        self.p.keyboard.press("Enter")
        field = self.p.locator(".flow-editor textarea")
        expect(field).to_be_focused()
        expect(field).to_have_value("First note\nA useful checklist")
        self.p.keyboard.type("cjk/")
        expect(field).to_have_value("First note\nA useful checklistcjk/")
        self.assertEqual(len(self.store.list()), 2)

    def test_create_on_empty_library_focuses_editor(self):
        self.visit("notes")
        expect(self.p.locator(".notes-empty")).to_be_visible()
        self.p.keyboard.press("c")
        field = self.p.locator(".flow-editor textarea")
        expect(field).to_be_focused(timeout=2000)
        self.p.keyboard.type("My note")
        expect(field).to_have_value("My note")
        self.assertEqual(len(self.store.list()), 1)

    def test_delete_in_open_ask_requires_confirmation_and_opens_empty_chat(self):
        self.h.session.exchanges = [{"kind": "asked", "text": "My first question", "at": 1}]
        previous = self.h.session.conversation
        self.w.view.capture_input.return_value = ""
        self.w.open("conversations")
        self.visit("ask&section=editor")
        menu = self.p.get_by_label("Conversation options", exact=True)
        delete = self.p.get_by_role("button", name="Delete conversation")
        expect(delete).to_be_hidden()
        menu.click()
        delete.click()
        dialog = self.p.get_by_role("dialog", name="Delete conversation")
        expect(dialog).to_contain_text("all its messages")
        dialog.get_by_text("Cancel", exact=True).click()
        expect(self.p.locator(".messages")).to_contain_text("My first question")
        self.assertEqual(self.h.session.conversation, previous)
        menu.click()
        delete.click()
        dialog.get_by_text("Delete", exact=True).click()
        expect(self.p.locator(".messages")).to_contain_text("What would you like to ask?")
        self.assertNotEqual(self.h.session.conversation, previous)
        self.assertFalse(self.h.session.exchanges)

    def test_failed_workspace_question_has_a_single_row_header_and_recoverable_text(self):
        s = self.h.session
        s.workspace = str(self.h.folder)
        s.exchanges = [{"kind":"asked","text":"Describe this project","at":1},
                       {"kind":"answered","text":"","failed":"Antigravity returned no usable answer","at":2}]
        self.w.view.capture_input.return_value = ""
        self.w.view.set_capture_input.side_effect = lambda v: setattr(self.w.view.capture_input, "return_value", v)
        self.w.open("conversations")
        self.visit("ask&section=editor")
        p = self.p
        header = p.locator("article header")
        expect(header.locator(".chat-workspace")).to_be_visible()
        for width in (640, 390):
            p.locator(".flow-editor").evaluate("(el,n)=>{el.classList.add('fold');el.style.width=n+'px'}",width)
            self.assertTrue(header.evaluate("el=>el.offsetHeight<=58 && el.scrollWidth<=el.clientWidth"))
        expect(header.locator("select[data-choice]:visible")).to_have_count(0)
        p.get_by_label("Conversation options",exact=True).click()
        expect(p.get_by_label("Answer style",exact=True)).to_be_visible()
        expect(p.get_by_label("Perspective",exact=True)).to_be_visible()
        expect(header.locator('[data-cmd="copy"],[data-cmd="to-note"]')).to_have_count(0)
        p.keyboard.press("Escape")
        p.get_by_role("button",name="Edit question").click()
        expect(p.locator(".compose textarea")).to_have_value("Describe this project")

    def test_workspace_rejects_stale_missing_and_busy_switches(self):
        s = self.h.session
        self.w.view.capture_input.return_value = "Keep me"
        self.w.open("conversations")
        old = s.conversation
        body = dict(id=old, mode="ask", capture=self.w.capture_mode, action="workspace",
                    base="", value=str(self.h.folder))
        def rejected(**changes):
            status, _ = self.h.call("POST", "/api/flow-window/editor", {**body, **changes})
            self.assertEqual(status, 400)
            self.assertEqual(s.conversation, old)
            self.assertIsNone(s.workspace)
            self.assertEqual(self.w.view.capture_input(), "Keep me")
        rejected(id="outdated")
        rejected(base="another workspace")
        rejected(value=str(self.h.folder / "missing"))
        s.asking = True
        rejected()

    def test_agent_preferences_and_login_live_only_in_settings(self):
        from unittest.mock import patch
        from flow.agent_catalog import Catalog
        calls = []

        def fake(catalog, name, args, **kwargs):
            if kwargs.get("login"):
                calls.append((name, args))
            if name == "agy" and args == ["login", "--status"]:
                return (0 if calls else 1), ""
            if name == "agy" and args == ["models"]:
                return 0, "gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)\ngemini-example\tGemini Example"
            if name == "kiro-cli":
                return 0, '{"models":[{"model_name":"auto"}]}'
            return 1, ""

        with patch.object(Catalog, "run", fake), patch("flow.refine.resolve", return_value="/local/cli"):
            self.visit("settings&section=agent")
            p = self.p
            p.get_by_role("button", name="Sign in with Google").click(timeout=6000)
            expect(p.locator('[data-provider="agy"] .agent-status')).to_have_text("Connected")
            self.assertEqual(calls, [("agy", ["login"])])
            model = p.get_by_label("Antigravity model", exact=True)
            expect(model.locator("option")).to_have_count(3)
            expect(model.locator("option:checked")).to_have_text("CLI default")
            kiro = p.get_by_label("Kiro CLI model", exact=True)
            expect(kiro.locator("option:checked")).to_have_text("CLI default")
            expect(kiro.locator("option")).to_have_count(2)
            with p.expect_response("**/api/agents/preferences"):
                model.select_option(label="Gemini Example")
            p.get_by_role("button", name="Use Antigravity", exact=True).click()
            expect(p.locator(".agent-card.chosen")).to_have_attribute("data-provider", "agy")
            self.assertEqual(self.h.profile.agents["models"]["agy"], "gemini-example")
            self.w.view.capture_input.return_value = ""
            self.w.open("conversations")
            p.goto("about:blank")
            self.visit("ask&section=editor")
            expect(p.locator(".chat-provider")).to_have_text("Antigravity")
            expect(p.locator(".chat-workspace select")).to_have_count(1)

    def test_workspace_switch_is_explicit_and_moves_only_the_draft(self):
        from unittest.mock import patch
        s = self.h.session
        old = s.conversation
        s.workspace = str(self.h.folder)
        folder = self.h.folder / "Second"
        folder.mkdir()
        self.h.profile.workspaces = [str(folder)]
        s.exchanges = [{"kind":"asked", "text":"First project", "at":1}]
        s.reply = "Prior reply"
        self.w.view.capture_input.return_value = ""
        self.w.view.set_capture_input.side_effect = lambda v: setattr(self.w.view.capture_input, "return_value", v)
        self.w.open("conversations")
        self.visit("ask&section=editor")
        p = self.p
        picker = p.get_by_role("combobox", name="Workspace", exact=True)
        expect(picker).to_have_value(s.workspace)
        p.locator("article [data-cmd=sidebar]").click()
        expect(picker).to_be_visible()
        draft = p.locator(".compose textarea")
        draft.fill("Keep this draft")
        picker.select_option(str(folder))
        dialog = p.locator("dialog.switch-workspace")
        dialog.get_by_text("Cancel").click()
        self.assertEqual(s.conversation, old)
        expect(picker).to_have_value(str(self.h.folder))
        with patch("flow.home.api.pick_folder", return_value=str(folder)):
            picker.select_option(":browse")
            dialog.get_by_text("Switch and start new chat").click()
        expect(picker).to_have_value(str(folder))
        expect(draft).to_have_value("Keep this draft")
        expect(p.locator(".messages")).not_to_contain_text("First project")
        self.assertNotEqual(old, s.conversation)
        self.assertEqual(s.conversation, self.w.current.id)
        self.assertEqual(self.w.current_answer, "")
        self.assertFalse(s.exchanges)
        self.assertEqual(self.w.tabs[0].exchanges[0]["text"], "First project")
        picker.select_option("")
        dialog.get_by_text("Switch and start new chat").click()
        expect(picker).to_have_value("")
        self.assertIsNone(s.workspace)
        expect(draft).to_have_value("Keep this draft")

    def test_hands_free_in_expanded_ask_preserves_the_draft_on_stop(self):
        from flow.ask_live import AskLive
        from test_ask_live import Capture
        s = self.h.session
        s.busy = s.agent_busy = s.free_talk = s._holding = False
        s.opening_mic = s.capturing = False
        s.live = s.mic = s.asr = None
        s.diag = Mock()
        s.lend_mic = Mock(return_value="")
        s.return_mic = Mock()
        s.ask_live = AskLive(s, self.w, capture_factory=Mock(return_value=Capture()),
                            speech_factory=Mock(return_value=Mock(busy=False)))
        self.w.view.capture_input.return_value = ""
        self.w.view.set_capture_input.side_effect = lambda v: setattr(self.w.view.capture_input, "return_value", v)
        self.w.open("conversations")
        self.visit("ask&section=editor")
        self.p.set_viewport_size({"width": 650, "height": 600})
        field = self.p.locator(".flow-editor textarea")
        expect(field).to_be_editable()
        field.fill("Help me explore")
        self.p.get_by_role("button", name="Hands-free", exact=True).click()
        expect(self.p.locator(".voice-activity")).to_be_visible()
        s.ask_live.status = "Waiting for reply · 7s"
        expect(self.p.locator(".voice-activity")).to_contain_text("Waiting for reply · 7s")
        self.w.view.set_capture_input("Switch to development mode. Help me explore")
        s.ask_live._hearing = False
        self.assertTrue(s.ask_live.handoff())
        self.p.get_by_role("button", name="Confirm Develop").click()
        expect(self.p.locator(".chat-provider")).to_contain_text("Develop")
        expect(field).to_have_value("Help me explore")
        self.p.get_by_role("button", name="End hands-free").click()
        expect(self.p.locator(".voice-activity")).to_be_hidden()
        expect(field).to_have_value("Help me explore")
        expect(self.p.get_by_role("button", name="Mic", exact=True)).to_be_visible()
        self.assertFalse(s.ask_live.enabled)

    def test_send_keeps_primary_contrast_on_hover(self):
        self.w.view.capture_input.return_value = ""
        self.w.view.set_capture_input.side_effect = lambda v: setattr(self.w.view.capture_input, "return_value", v)
        self.w.open("conversations")
        self.visit("ask&section=editor")
        self.p.locator(".flow-editor textarea").fill("Ready")
        send = self.p.get_by_role("button", name="Send", exact=True)
        expect(send).to_be_enabled()
        for theme in ("light", "dark"):
            self.p.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
            send.hover()
            expected = send.evaluate("b => getComputedStyle(b).getPropertyValue('--primary-hover').trim()")
            expect(send).to_have_css("background-color", "rgb(%d, %d, %d)" % tuple(bytes.fromhex(expected[1:])))

    def test_ask_follows_new_turns_unless_reading_back(self):
        self.h.session.exchanges = [{"kind": "asked", "text": "Question " + str(i), "at": i}
                                    for i in range(45)]
        self.w.view.capture_input.return_value = ""
        self.w.open("conversations")
        self.visit("ask&section=editor")
        messages = self.p.locator(".flow-editor .messages")
        expect(messages.locator(".question").last).to_be_in_viewport()
        messages.evaluate("el => el.scrollTop = 0")
        jump = self.p.get_by_role("button", name="Jump to latest")
        expect(jump).to_be_visible()
        self.h.session.exchanges.append({"kind": "answered", "text": "Latest reply", "at": 50})
        self.w._keep_current_conversation()
        reply = messages.get_by_text("Latest reply")
        expect(reply).to_be_attached()
        expect(reply).not_to_be_in_viewport()
        jump.click()
        expect(reply).to_be_in_viewport()
        expect(jump).to_be_hidden()

    def test_workspace_document_is_created_only_after_review(self):
        self.h.session.workspace = str(self.h.folder)
        self.h.session.exchanges = [{"kind": "asked", "text": "What next?", "at": 1},
                                    {"kind": "answered", "text": "Pilot on Friday.", "at": 2}]
        self.w.view.capture_input.return_value = ""
        self.w.open("conversations")
        self.visit("ask&section=editor")
        p = self.p
        p.get_by_label("Conversation options", exact=True).click()
        access = p.get_by_label("Workspace access", exact=True)
        expect(access).to_have_value("Explore")
        expect(p.get_by_role("button", name="Save as Markdown…")).to_have_count(0)
        access.select_option("Develop")
        p.get_by_role("button", name="Run tests…").click()
        p.get_by_role("dialog", name="Review workspace change").get_by_role("button", name="Cancel").click()
        p.get_by_label("Conversation options", exact=True).click()
        access.select_option("Execute")
        expect(p.get_by_role("button", name="Save as Markdown…")).to_be_visible()
        p.get_by_label("Conversation options", exact=True).click()
        for decision in ("Cancel", "Create document"):
            p.get_by_label("Conversation options", exact=True).click()
            p.get_by_role("button", name="Save as Markdown…").click()
            preview = p.get_by_role("dialog", name="Review workspace change")
            expect(preview).to_contain_text("Pilot on Friday.")
            self.assertEqual(list(self.h.folder.glob("Ask-*.md")), [])
            preview.get_by_role("button", name=decision).click()
            expect(preview).to_be_hidden()
        expect(p.locator(".flow-editor footer")).to_contain_text("Saved Ask-")
        self.assertEqual(next(self.h.folder.glob("Ask-*.md")).read_text().strip(), "Pilot on Friday.")

    def test_ask_transforms_draft_and_answer_independently(self):
        from unittest.mock import patch
        self.h.session.exchanges = [{"kind": "asked", "text": "When?", "at": 1},
                                    {"kind": "answered", "text": "Friday at noon.", "at": 2}]
        self.w.view.capture_input.return_value = ""
        self.w.view.set_capture_input.side_effect = lambda v: setattr(self.w.view.capture_input, "return_value", v)
        self.w.open("conversations")
        self.visit("ask&section=editor")
        p = self.p
        field = p.locator(".flow-editor textarea")
        field.fill("Keep this rough draft")
        field.evaluate("el=>el.setSelectionRange(10,15)")
        expect(p.locator(".flow-editor article header")).not_to_contain_text("Transform")
        expect(p.locator(".flow-editor [data-cmd=new]")).to_have_count(1)
        p.get_by_role("button", name="Toggle sidebar", exact=True).last.click()
        expect(p.locator(".flow-editor aside [data-cmd=new]")).to_be_visible()
        p.locator(".send [data-cmd=transforms]").click()
        with patch("flow.refine.refine", side_effect=[("polished", ""), ("Noon Friday.", "")]) as agent:
            p.locator(".suggestions [data-key]").first.click()
            expect(field).to_have_value("Keep this polished draft")
            field.press("Escape")
            expect(p.locator(".note-transform")).to_be_hidden()
            p.get_by_role("button", name="Transform answer").click()
            p.get_by_role("searchbox", name="Find a transform").press("Enter")
            expect(p.locator(".answer-edit .answer")).to_have_text("Noon Friday.")
            self.assertEqual([call.args[0] for call in agent.call_args_list], ["rough", "Friday at noon."])
        expect(p.locator(".reply > .answer")).to_have_text("Friday at noon.")
        expect(field).to_have_value("Keep this polished draft")
        p.locator(".answer-edit [data-cmd=dismiss-edit]").click()
        expect(p.locator(".answer-edit")).to_have_count(0)
        self.assertEqual(len(self.h.session.exchanges), 2)

    def test_body_match_tab_caret_and_suggestion_rotation(self):
        body = "The plan is ready. " * 24 + "Pineapple deadline"
        self.store.create("Long note\n" + body)
        self.visit("notes")
        search = self.p.get_by_role("searchbox", name="Search notes")
        search.fill("pineapple")
        preview = self.p.locator(".notecard p")
        self.assertLess(preview.inner_text().index("Pineapple"), 30)
        self.p.locator(".notecard").click()
        field = self.p.locator(".flow-editor textarea")
        expect(field).to_have_value("Long note\n"+body)
        self.p.get_by_role("searchbox", name="Search library").fill("pineapple")
        expect(self.p.locator(".items mark")).to_have_text("Pineapple")
        field.evaluate("el=>el.setSelectionRange(3,6)")
        expect(self.p.locator(".flow-editor [data-cmd=new]")).to_have_count(1)
        self.p.get_by_role("button", name="New note", exact=True).click()
        expect(field).to_have_value("")
        self.p.locator(".note-tabs").get_by_text("Long note").click()
        expect(field).to_have_value("Long note\n"+body)
        self.assertEqual(field.evaluate("el=>[el.selectionStart,el.selectionEnd]"), [3,6])
        self.p.locator("[data-cmd=transforms]").click()
        choices = self.p.locator(".suggestions [data-key]")
        expect(choices.first).to_have_text("Polish")
        self.p.get_by_role("button", name="New suggestions").click()
        expect(choices.first).not_to_have_text("Polish")
        expect(field).to_be_focused()

    def test_suggestions_follow_selection_and_rewrite_without_submitting_a_note(self):
        from unittest.mock import patch
        note = self.store.create("Hi team, please check the plan.\n- Confirm room\n- Buy milk")
        self.w.open("notes", note.id)
        self.visit("notes&section=editor")
        field = self.p.locator(".flow-editor textarea")
        expect(field).to_have_value(note.text)
        with patch("flow.refine.refine", side_effect=[("Hello team,", ""), ("Hi folks,", "")]) as agent:
            self.p.locator('[data-cmd="transforms"]').click()
            options = self.p.locator(".suggestions [data-key]")
            expect(options.first).to_have_text("Professional")
            field.evaluate("el=>el.setSelectionRange(el.value.indexOf('- Confirm'),el.value.length)")
            expect(options.first).to_have_text("Checklist")
            self.p.get_by_role("button", name="New suggestions").click()
            expect(options.first).not_to_have_text("Checklist")
            field.evaluate("el=>el.setSelectionRange(0,8)")
            expect(options.first).to_have_text("Professional")
            agent.assert_not_called()
            options.first.click()
            expect(field).to_have_value(note.text.replace("Hi team,", "Hello team,"))
            expect(options.first).to_have_text("Friendlier")
            instructions = self.p.get_by_label("Rewrite instructions")
            instructions.fill("Use folks")
            instructions.press("Enter")
            expect(field).to_have_value(note.text.replace("Hi team,", "Hi folks,"))
            expect(instructions).to_have_value("")
            self.assertEqual([call.args[0] for call in agent.call_args_list], ["Hi team,", "Hello team,"])

    def test_contextual_action_preserves_pending_instruction_and_uses_only_selected_list(self):
        from unittest.mock import patch
        note = self.store.create("Reference\n- Buy stamps\n- Send letter")
        self.w.open("notes", note.id)
        self.visit("notes&section=editor")
        field = self.p.locator(".flow-editor textarea")
        expect(field).to_have_value(note.text)
        self.p.locator('[data-cmd="transforms"]').click()
        field.evaluate("el=>el.setSelectionRange(10,el.value.length)")
        instructions = self.p.get_by_label("Rewrite instructions")
        instructions.fill("Keep this unsent thought")
        with patch("flow.refine.refine", return_value=("- [ ] Buy stamps\n- [ ] Send letter", "")) as agent:
            self.p.locator(".suggestions").get_by_text("Checklist").click()
            expect(field).to_have_value("Reference\n- [ ] Buy stamps\n- [ ] Send letter")
            expect(instructions).to_have_value("Keep this unsent thought")
            expect(self.p.locator(".suggestions [data-key]").first).to_have_text("Organize")
            self.assertEqual(agent.call_args.args[0], "- Buy stamps\n- Send letter")
            self.assertIn("Markdown checklist", agent.call_args.kwargs["instructions"])
