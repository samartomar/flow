import copy
import json
import sys
import unittest
import time
from pathlib import Path

from flow.home.server import HomeServer
from flow.home.window import find_browser
from test_home import Pumped

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    expect = sync_playwright = None

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = json.loads((ROOT / "tests" / "fixtures" / "today.json").read_text(encoding="utf-8"))
BROWSER = find_browser()


@unittest.skipUnless(sync_playwright is not None and BROWSER, "Playwright and installed browser")
class TestTodayRealDom(unittest.TestCase):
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

    def load(self, fixture="populated", change=None):
        data = copy.deepcopy(FIXTURES[fixture])
        if change:
            change(data)
        self.page.route("**/api/home", lambda route: route.fulfill(json=data))
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=home")
        self.page.wait_for_selector("#page h1")

    def test_session_playback_decodes_only_new_recordings_and_clears_on_disable(self):
        self.h.profile.history = "keep"
        self.h.profile.welcomed = True
        history = self.h.session.history
        history.add("dictated", "Earlier")
        history.flush()
        page = self.page
        page.route("**/api/state", lambda route: route.fulfill(json={"health": "ready", "capturing": False, "failures": []}))
        page.add_init_script("""
            const start = AudioBufferSourceNode.prototype.start;
            AudioBufferSourceNode.prototype.start = function(...args) {
                document.body.dataset.started = this.buffer.duration;
                return start.apply(this, args);
            };
        """)
        page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=home")
        expect(page.locator(".today-page h1")).to_have_text("Welcome back!")
        expect(page.locator(".playback-choice")).to_have_count(0)
        self.assertIsNotNone(history.playback_epoch)
        history.add("dictated", "Latest", playback=(history.playback_epoch, bytes(32000 * 4)))
        history.flush()
        page.reload()
        play = page.locator('[data-act="play-clip"]')
        expect(play).to_have_count(1)
        play.hover()
        play.click()
        page.wait_for_selector("body[data-started]")
        self.assertAlmostEqual(float(page.locator("body").get_attribute("data-started")), 4, places=2)
        play.click()
        expect(play).to_have_attribute("aria-pressed", "false")
        page.evaluate("location.hash = '#/settings/data'")
        switch = page.get_by_role("switch", name="Playback")
        expect(switch).to_have_attribute("aria-checked", "true")
        switch.click()
        expect(switch).to_have_attribute("aria-checked", "false")
        self.assertIsNone(history.playback_epoch)

    def test_setup_name_and_settings_change_the_home_greeting(self):
        page = self.page
        page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=start")
        page.locator("#fr-name").fill("Samar")
        with page.expect_response("**/api/start/step") as saved:
            page.locator('[data-act="fr-next"]').click()
        self.assertEqual(saved.value.status, 200)
        page.evaluate("location.hash = '#/home'")
        expect(page.locator(".today-page h1")).to_have_text("Welcome back Samar!")
        page.evaluate("location.hash = '#/settings/data'")
        page.locator('[data-act="data-name"]').click()
        page.locator("#data-name").fill("Sam")
        with page.expect_response("**/api/settings/name") as saved:
            page.locator('[data-act="settings-modal-confirm"]').click()
        self.assertEqual(saved.value.status, 200)
        page.evaluate("location.hash = '#/home'")
        expect(page.locator(".today-page h1")).to_have_text("Welcome back Sam!")

    def test_home_uses_shortcut_and_stats_and_only_searches_saved_history(self):
        self.load(change=lambda data: data["stats"].update(saved_minutes=6))
        expect(self.page.locator(".today-page h1")).to_have_text("Welcome back!")
        expected = ["Ctrl", "Win"] if sys.platform == "win32" else ["⌃", "⌘"]
        expect(self.page.locator(".today-guide .kbd")).to_have_text(expected)
        expect(self.page.locator(".today-figures")).to_contain_text("6 min saved")
        expect(self.page.get_by_role("button", name="Search history")).to_be_visible()
        self.load(change=lambda data: data["history"].update(choice="off"))
        expect(self.page.get_by_role("button", name="Search history")).to_have_count(0)
        expect(self.page.locator(".section-head h2")).to_have_text("Recent activity")

    def test_profile_shows_google_identity_separately_from_first_sync(self):
        from flow.sync import Sync
        from test_google_sync import Account, Vault
        self.h.home.sync = sync = Sync(self.h.home, Account(), Vault())
        self.addCleanup(sync.close)
        sync.command({"action": "connect"})
        self.load()
        self.page.locator("#profile-button").click()
        menu = self.page.locator(".home-pop:visible")
        expect(menu).to_contain_text("Ada Lovelace")
        expect(menu).to_contain_text("A@example.org")
        expect(menu).to_contain_text("Connected to Google")
        expect(menu).to_contain_text("Not synced yet")
        expect(menu.locator("img")).to_have_count(0)
        menu.get_by_role("link", name="Account and sync").click()
        body = self.page.locator("[data-settings-body]")
        expect(body).to_contain_text("A@example.org")
        expect(body).to_contain_text("Not synced yet")
        self.page.locator('[data-act="data-sync"]').click()
        self.page.locator('[data-settings-modal] [data-act="data-sync-disconnect"]').click()
        expect(body).not_to_contain_text("A@example.org")
        self.page.keyboard.press("Escape")
        self.page.locator("#profile-button").click()
        expect(menu).not_to_contain_text("Ada Lovelace")
        expect(menu).to_contain_text("Not signed in")

    def open_sync_preview(self):
        from flow.sync import Sync
        from test_google_sync import Account, Vault
        self.google, self.vault = Account(), Vault()
        self.h.home.sync = sync = Sync(self.h.home, self.google, self.vault)
        self.addCleanup(sync.close)
        sync.command({"action": "connect"})
        self.load()
        self.page.locator("#profile-button").click()
        self.page.get_by_role("link", name="Account and sync").click()
        self.page.get_by_role("button", name="Manage sync").click()
        self.page.get_by_role("button", name="Sync Now").click()
        expect(self.page.get_by_role("button", name="Approve sync")).to_be_visible()
        self.disconnect = self.page.get_by_role("button", name="Disconnect", exact=True)

    def assert_disconnected(self, surface):
        expect(self.page.locator(surface).get_by_text("Not signed in", exact=True)).to_be_visible()
        expect(self.page.get_by_role("button", name="Approve sync")).to_have_count(0)
        expect(self.disconnect).to_have_count(0)
        self.assertFalse(self.h.home.sync.profile()["review"])
        self.assertFalse(self.vault)
        self.assertFalse(self.google.files)

    def test_profile_disconnect_with_pending_preview(self):
        self.open_sync_preview()
        self.page.goto("about:blank")
        self.load()
        self.page.locator("#profile-button").click()
        expect(self.page.locator(".profile-pop")).to_contain_text("Review changes")
        self.disconnect.click()
        self.page.locator("#profile-button").click()
        self.assert_disconnected(".profile-pop")

    def test_settings_disconnect_with_pending_preview(self):
        self.open_sync_preview()
        self.page.reload()
        expect(self.page.locator("[data-settings-body]")).to_contain_text("Review changes")
        self.disconnect.click()
        self.assert_disconnected("[data-settings-body]")

    def test_disconnect_in_preview(self):
        self.open_sync_preview()
        self.disconnect.click()
        self.assert_disconnected("[data-settings-body]")

    def test_failed_disconnect_dismisses_discarded_preview_and_allows_retry(self):
        from unittest.mock import patch
        self.open_sync_preview()
        with patch.object(self.vault, "delete", side_effect=OSError):
            self.disconnect.click()
            expect(self.page.locator("#toast")).to_contain_text("Cannot clear credentials")
            expect(self.page.get_by_role("button", name="Approve sync")).to_have_count(0)
        self.disconnect.click()
        self.assert_disconnected("[data-settings-body]")

    def test_background_sign_in_updates_account_without_reopening_dialog(self):
        from flow.sync import Sync
        from test_google_sync import Account, Vault
        import threading
        ready = threading.Event()
        class SlowAccount(Account):
            def connect(self, cancel):
                ready.wait(5)
                return super().connect(cancel)

        self.h.home.sync = sync = Sync(self.h.home, SlowAccount(), Vault())
        self.addCleanup(sync.close)
        self.addCleanup(ready.set)
        self.load()
        self.page.evaluate("location.hash = '#/settings/data'")
        self.page.locator('[data-act="data-sync"]').click()
        self.page.locator('[data-act="settings-modal-confirm"]').click()
        self.page.get_by_role("button", name="Run in background").click()
        ready.set()
        expect(self.page.locator(".settings-account")).to_contain_text("Connected to Google")
        expect(self.page.locator(".settings-modal")).to_have_count(0)

    def test_account_photo_in_toolbar_menu_and_settings(self):
        from flow.sync import Sync
        from test_google_sync import Account, Vault
        google = Account()
        google.photo = lambda *_: ("data:image/png;base64,"
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        self.h.home.sync = sync = Sync(self.h.home, google, Vault())
        self.addCleanup(sync.close)
        sync.command({"action": "connect"})
        self.load()
        expect(self.page.locator("#profile-button img")).to_be_visible()
        self.page.locator("#profile-button").click()
        expect(self.page.locator(".home-pop:visible img")).to_be_visible()
        self.page.get_by_role("link", name="Account and sync").click()
        expect(self.page.locator(".settings-account img")).to_be_visible()

    def test_header_tools_and_earlier_days(self):
        def earlier(data):
            data["earlier"] = [{"day": "Yesterday", "count": 1,
                                "entries": [dict(data["recent"][0], id="old", text="Earlier text")]}]
        self.load(change=earlier)
        expect(self.page.locator(".home-day h2")).to_contain_text("Yesterday")
        expect(self.page.locator(".home-day .today-text")).to_contain_text("Earlier text")
        self.page.locator('summary[aria-label="Notifications"]').click()
        expect(self.page.locator(".home-pop:visible")).to_contain_text("Notifications")
        self.page.keyboard.press("Escape")
        expect(self.page.locator(".home-tool[open]")).to_have_count(0)
        self.page.locator("#appearance").click()
        expect(self.page.locator(".home-tool[open]")).to_have_count(0)
        expect(self.page.locator("html")).to_have_attribute("data-theme", "dark")
        self.page.locator('summary[aria-label="Profile"]').click()
        self.page.locator('.home-pop a[href="#/settings/data"]').click()
        expect(self.page.locator("#settings-title")).to_have_text("Account & data")

    def test_paused_history_explains_why_new_words_are_missing(self):
        self.load(change=lambda data: data["history"].update(paused=True))
        expect(self.page.locator(".today-main")).to_contain_text("History is paused")
        expect(self.page.locator(".today-row")).to_have_count(7)

    def test_unclear_transcripts_can_be_reviewed_without_hiding_pasted_text(self):
        def change(data):
            for row in data["recent"][:2]:
                row.update(outcome="set_aside", recover=True, why="Speech was unclear")
        self.load(change=change)
        group = self.page.locator(".today-unclear").first
        expect(group.locator(":scope > summary")).to_contain_text("Review 3 unclear transcripts")
        expect(group.locator(".today-row").first).to_be_hidden()
        expect(self.page.locator(".today-list > .today-row").first).to_be_visible()
        expect(self.page.locator(".today-list > :first-child").first).to_have_attribute("data-act", "row-focus")
        group.locator(":scope > summary").click()
        expect(group.locator(".today-row")).to_have_count(3)
        expect(group.locator('[data-act="history-recover"]').first).to_be_visible()
        expect(group.locator(".today-outcome").first).to_have_text("Not pasted")

    def test_trailing_more_menu_reachable_by_keyboard_and_pointer(self):
        self.load()
        self.page.route("**/api/history/heard", lambda route: route.fulfill(json={
            "heard": "test", "corrected": "Test.", "landed": "Test.", "words": [],
        }))
        self.page.locator(".today-list-foot").scroll_into_view_if_needed()
        row = self.page.locator(".today-row:has(summary)").last
        summary = row.locator("summary")
        summary.press("Enter")
        self.page.keyboard.press("Tab")
        self.assertTrue(row.locator('[data-act="history-fix"]').evaluate("el => el === document.activeElement"))
        self.page.keyboard.press("Escape")
        self.assertTrue(summary.evaluate("el => el === document.activeElement && !el.parentElement.open"))
        with self.page.expect_response("**/api/home"):
            summary.click()
        summary.evaluate("el => el.blur()")
        self.page.keyboard.press("Escape")
        expect(row.locator("details[open]")).to_have_count(0)
        summary.click()
        row.locator('[data-act="history-delete"]').click(trial=True)
        row.locator('[data-act="history-heard"]').click()
        self.page.wait_for_selector(".heard-detail")

    def test_personal_home_heading_has_no_duplicate_notes_or_playback_controls(self):
        self.load(change=lambda data: data.update(display_name="Samar"))
        expect(self.page.locator(".today-page h1")).to_have_text("Welcome back Samar!")
        expect(self.page.locator(".today-date")).to_have_text("Friday 12 December")
        expect(self.page.locator("#app-header #appearance")).to_have_count(1)
        expect(self.page.locator(".page-head button, .page-head summary")).to_have_count(0)

    def test_populated_rows_counts_answer_and_recovery_use_real_actions(self):
        self.load()
        rows = self.page.locator(".today-row")
        self.assertEqual(rows.count(), 7)
        self.assertEqual(rows.nth(0).locator(".today-time").inner_text(), "4:42pm")
        expect(rows.nth(2).locator(".today-answer")).to_be_hidden()
        rows.nth(2).locator(".transcript-preview").click()
        self.assertEqual(rows.nth(2).locator(".today-answer").inner_text(), FIXTURES["populated"]["recent"][2]["answer"])
        self.assertEqual(self.page.locator(".today-count").inner_text(), "41 today")
        self.assertIn("34 more today", self.page.locator(".today-list-foot").inner_text())
        self.page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: {writeText: (text) => { window.copied = text; return Promise.resolve(); }}})")
        rows.nth(0).hover()
        rows.nth(0).locator("[data-act='history-copy']").click()
        self.assertEqual(self.page.evaluate("window.copied"), FIXTURES["populated"]["recent"][0]["text"])
        self.page.route("**/api/history/recover", lambda route: route.fulfill(json={"ok": True}))
        with self.page.expect_request("**/api/history/recover") as pasted:
            rows.nth(1).locator("[data-act='history-recover']").click()
        self.assertEqual(json.loads(pasted.value.post_data)["id"], "r2")
        with self.page.expect_request("**/api/history/recover") as recovered:
            rows.nth(3).locator("[data-act='history-recover']").click()
        self.assertEqual(json.loads(recovered.value.post_data)["id"], "r4")
        self.assertEqual(rows.nth(3).locator("[data-act='history-recover']").inner_text(), "Paste it")
        rows.nth(2).locator("summary").click()
        self.assertTrue(rows.nth(2).locator("[data-act='history-heard']").is_visible())
        time.sleep(2.2)
        self.assertTrue(rows.nth(2).locator("[data-act='history-heard']").is_visible())
        expect(rows.nth(2).locator(".today-actions")).to_have_css("opacity", "1")

    def test_heard_opens_from_today_and_closes(self):
        self.load()
        self.page.route("**/api/history/heard", lambda route: route.fulfill(json={
            "heard": "ship today", "corrected": "Ship today.", "landed": "Ship today.",
            "words": [{"word": "ship", "unsure": True, "score": .44}],
        }))
        row = self.page.locator("[data-row='r1']")
        row.locator("summary").click()
        row.locator("[data-act='history-heard']").click()
        expect(row.locator(".heard-detail")).to_contain_text("44%")
        row.get_by_role("button", name="Close What Flow heard").click()
        expect(row.locator(".heard-detail")).to_have_count(0)

    def test_saved_text_size_is_applied_before_opening_settings(self):
        self.page.add_init_script("localStorage.setItem('flow-text-size', '200')")
        self.load()
        self.assertEqual(self.page.evaluate("getComputedStyle(document.body).zoom"), "2")

    def test_narrow_zoom_keeps_actions_in_their_own_row(self):
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.load()
        self.page.evaluate("document.body.style.zoom = '200%'")
        rows = self.page.locator(".today-row")
        rows.first.hover()
        actions = rows.first.locator(".today-actions").bounding_box()
        self.assertLessEqual(actions["y"] + actions["height"], rows.nth(1).bounding_box()["y"])
        self.assertLessEqual(actions["x"] + actions["width"], 1024)

    def test_cancelled_and_kept_as_said_offer_their_real_recovery_actions(self):
        def change(data):
            data["recent"][0].update(outcome="cancelled", recover=True, note="Cancelled before anything was pasted")
            data["recent"][1].update(outcome="kept_as_said", recover=True, app="", note="Your words stayed as said")
        self.load(change=change)
        cancelled = self.page.locator("[data-row='r1']")
        self.assertIn("Cancelled", cancelled.locator(".today-outcome").inner_text())
        self.assertEqual(cancelled.locator("[data-act='history-recover']").inner_text(), "Recover")
        kept = self.page.locator("[data-row='r2']")
        self.assertIn("Kept as said", kept.locator(".today-outcome").inner_text())
        self.assertEqual(kept.locator("[data-act='history-recover']").get_attribute("aria-label"), "Paste again")

    def test_single_measurement_and_unavailable_totals_use_only_real_stats(self):
        def change(data):
            data["stats"].update(all_words=None, saved_minutes=0)
            data["accuracy"] = {"percent": 89}
            data["shortcuts"]["gesture"] = "toggle"
        self.load(change=change)
        expect(self.page.locator(".today-total")).to_have_count(0)
        expect(self.page.locator(".today-total-saved")).to_have_count(0)
        expect(self.page.locator(".today-figures")).to_contain_text("0 min saved today")
        expect(self.page.locator(".today-accuracy meter")).to_have_attribute("value", "89")
        expect(self.page.locator(".today-guide")).to_contain_text("Press again to paste.")

    def test_all_time_saved_formats_minutes_under_ninety(self):
        self.load(change=lambda data: data["stats"].update(
            all_words=2400, all_saved_minutes=45, saved_minutes=9))
        expect(self.page.locator(".today-total-saved")).to_have_text("45")
        expect(self.page.locator(".today-figures")).to_contain_text("45 min saved total")
        expect(self.page.locator(".today-figures")).to_contain_text("9 min saved today")

    def test_complete_rail_uses_real_measurements_receipt_and_dismissal(self):
        self.load(change=lambda data: data["stats"].update(
            all_words=52782, all_saved_minutes=192, saved_minutes=9))
        self.assertEqual(self.page.locator(".accuracy-number").inner_text(), "94%")
        previous = time.localtime(FIXTURES["populated"]["accuracy"]["previous_at"])
        self.assertEqual(self.page.locator(".today-trend").inner_text().strip(), f"Up from 91% on {previous.tm_mday} Nov")
        self.assertEqual(self.page.locator(".today-spark path").get_attribute("d").count("L"), 6)
        self.assertEqual(self.page.locator(".today-words").inner_text(), "1,284")
        expect(self.page.locator(".today-total")).to_have_text("52,782")
        expect(self.page.locator(".today-total-saved")).to_have_text("3.2")
        expect(self.page.locator(".today-figures")).to_contain_text("3.2 hrs saved total")
        expect(self.page.locator(".today-figures")).to_contain_text("9 min saved today")
        expect(self.page.locator(".today-rail .summary-card")).to_have_count(1)
        expect(self.page.locator(".today-privacy")).to_be_hidden()
        self.page.locator(".home-privacy summary").click()
        expect(self.page.locator(".today-privacy")).to_be_visible()
        self.assertIn("Your audio never left this Mac", self.page.locator(".today-privacy").inner_text())
        self.page.route("**/api/home/receipt", lambda route: route.fulfill(json={"items": [{"agent": "Claude Code", "kind": "refine", "text": "Real receipt text"}]}))
        self.page.locator("[data-act='receipt-open']").click()
        self.assertIn("Real receipt text", self.page.locator(".receipt-detail").inner_text())
        expect(self.page.locator(".receipt-detail")).to_be_visible()
        self.page.locator("[data-act='receipt-close']").click()
        expect(self.page.locator(".receipt-detail")).to_have_count(0)
        self.page.locator("[data-act='tip-dismiss']").click()
        self.assertEqual(self.page.locator(".today-tip").count(), 0)
        self.assertEqual(self.page.evaluate("localStorage.getItem('flow-tip-dismissed')"), "dictation-guide")

    def test_setup_reflects_history_choice_and_opens_permissions_setup(self):
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=home")
        keep = self.page.locator('[data-act="today-history-keep"]')
        keep.click()
        expect(keep).to_have_count(0, timeout=1500)
        expect(self.page.locator(".setup-checklist .check").last).to_contain_text("30 days")
        self.page.locator(".setup-checklist .check").nth(1).locator("a").click()
        expect(self.page).to_have_url(self.server.origin + "/#/start")
        expect(self.page.locator("body")).to_contain_text("Permissions")

    def test_setup_shortcuts(self):
        def change(data):
            data["setup"][0]["done"] = False
            data["history"]["days"] = 7
        self.load("day_one", change)
        self.assertEqual(self.page.locator(".setup-checklist a").first.get_attribute("href"),
                         "#/settings/microphone")
        self.assertIn("7 days", self.page.locator('[data-act="today-history-keep"]').inner_text())
        expect(self.page.locator(".day-one-tip [data-tab='notes']")).to_have_count(0)
        expect(self.page.locator('a[href="#/notes"]').first).to_be_visible()

    def test_day_one_has_three_of_six_download_and_real_choices(self):
        self.load("day_one")
        self.assertEqual(self.page.locator(".setup-count").inner_text(), "3 of 6")
        self.assertEqual(self.page.locator(".setup-today .check").count(), 6)
        self.assertIn("400 of 640 MB", self.page.locator(".setup-download").inner_text())
        self.assertEqual(self.page.locator(".page-head [data-tab='notes']").count(), 0)
        self.assertIn("Nothing said yet", self.page.locator(".today-empty").inner_text())
        self.assertEqual(self.page.locator(".today-row").count(), 0)
        self.page.route("**/api/settings/workspace/add", lambda route: route.fulfill(json={"ok": True}))
        with self.page.expect_request("**/api/settings/workspace/add"):
            self.page.locator("[data-act='today-workspace']").click()
        self.page.route("**/api/history/choice", lambda route: route.fulfill(json={"ok": True}))
        with self.page.expect_request("**/api/history/choice") as kept:
            self.page.locator("[data-act='today-history-keep']").click()
        self.assertEqual(json.loads(kept.value.post_data), {"choice": "keep"})
        self.assertEqual(self.page.locator("[data-act='today-languages']").count(), 0)

    def test_no_agent_keeps_dictation_ready_and_opens_agent_settings(self):
        self.load(change=lambda data: data.update(agent_available=False))
        banner = self.page.locator(".today-banner.info")
        self.assertIn("Agent writing styles and Ask are off.", banner.inner_text())
        self.assertIn("Ready for dictation", self.page.locator("#status").inner_text())
        self.assertIn("No agent: agent writing styles and Ask are off", self.page.locator("#status").inner_text())
        banner.locator("a").click()
        expect(self.page.locator(".settings-agent-current")).to_be_visible()

    def test_needs_you_banner_and_health_use_the_real_permission_fix(self):
        failure = {"code": "permission_off", "level": 3, "sentence": "Input Monitoring is off",
                   "fix": {"label": "Open Input Monitoring", "action": "open_permissions"}}
        self.load(change=lambda data: data.update(health="needs_you", failures=[failure]))
        banner = self.page.locator(".today-banner.needs-you")
        self.assertIn("Input Monitoring is off.", banner.inner_text())
        self.assertIn("Your shortcut does nothing until it’s on.", banner.inner_text())
        self.assertIn("Needs you", self.page.locator("#status").inner_text())
        self.page.route("**/api/failure/fix", lambda route: route.fulfill(json={"ok": True}))
        with self.page.expect_request("**/api/failure/fix") as fixed:
            banner.locator("[data-action='open_permissions']").click()
        self.assertEqual(json.loads(fixed.value.post_data), {"action": "open_permissions"})

    def test_stopped_preserves_recent_words_and_disables_every_paste(self):
        failure = {"code": "core_crashed", "level": 4, "sentence": "Flow quit at 16:58",
                   "fix": {"label": "Restart dictation", "action": "restart_dictation"}}
        self.load(change=lambda data: data.update(health="stopped", running=False, failures=[failure]))
        self.assertEqual(self.page.locator(".today-row").count(), 7)
        self.assertIn("Dictation has stopped.", self.page.locator(".today-banner.wrong").inner_text())
        self.assertIn("Stopped", self.page.locator("#status").inner_text())
        self.assertEqual(self.page.locator("[data-act='history-recover']:disabled").count(), 7)
        self.page.route("**/api/failure/fix", lambda route: route.fulfill(json={"ok": True}))
        with self.page.expect_request("**/api/failure/fix") as restarted:
            self.page.locator(".today-banner [data-action='restart_dictation']").click()
        self.assertEqual(json.loads(restarted.value.post_data), {"action": "restart_dictation"})
        self.assertEqual(self.page.locator("[data-action='report_crash']").inner_text(), "Report the crash…")

    def test_home_transcripts_keep_one_row_until_explicitly_expanded(self):
        self.page.set_viewport_size({"width": 1152, "height": 850})
        self.load()
        rows = self.page.locator(".today-row")
        preview = rows.nth(1).locator(".transcript-preview")
        for index in range(3):
            self.assertEqual(rows.nth(index).bounding_box()["height"], 53)
        preview.click()
        expect(preview).to_have_attribute("aria-expanded", "true")
        expect(preview).to_be_focused()
        self.assertGreater(rows.nth(1).bounding_box()["height"], 53)
        self.page.keyboard.press("Enter")
        expect(preview).to_have_attribute("aria-expanded", "false")
        self.assertEqual(rows.nth(1).bounding_box()["height"], 53)

    def test_long_text_clamps_and_expands_without_hyphenation(self):
        self.load("long_text")
        self.assertEqual(self.page.locator(".today-row").count(), 7)
        self.assertIn("34 more today", self.page.locator(".today-list-foot").inner_text())
        long_row = self.page.locator("[data-row='long']")
        text = long_row.locator(".today-text")
        self.assertEqual(text.evaluate("(el) => getComputedStyle(el).webkitLineClamp"), "1")
        self.assertNotEqual(text.evaluate("(el) => getComputedStyle(el).hyphens"), "auto")
        long_row.locator("[data-act='row-expand']").click()
        self.assertNotIn("clamped", text.get_attribute("class"))
        long_row.locator("[data-act='row-expand']").click()
        self.assertIn("clamped", text.get_attribute("class"))
        german = self.page.locator("[data-row='german'] .today-text")
        self.assertNotEqual(german.evaluate("(el) => getComputedStyle(el).hyphens"), "auto")
        self.assertLessEqual(german.evaluate("(el) => el.scrollWidth"), german.evaluate("(el) => el.clientWidth"))
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.page.evaluate("document.body.style.zoom = '200%'")
        self.assertEqual(self.page.locator(".today-row").count(), 7)
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 1024)
        self.assertLessEqual(german.evaluate("(el) => el.scrollWidth"), german.evaluate("(el) => el.clientWidth"))

    def test_rows_and_summary_use_the_drawn_type_geometry(self):
        self.load()
        expectations = {
            ".today-text": ("15px", "22px"),
            ".today-answer": ("15px", "22px"),
            ".today-main > .section-head h2": ("12px", "18px"),
            ".summary-card h2": ("15px", "22px"),
            ".today-figures strong": ("26px", "32px"),
        }
        for selector, (font_size, line_height) in expectations.items():
            with self.subTest(selector=selector):
                style = self.page.locator(selector).first.evaluate("(el) => ({font: getComputedStyle(el).fontSize, line: getComputedStyle(el).lineHeight})")
                self.assertEqual(style, {"font": font_size, "line": line_height})
        self.assertEqual(self.page.locator(".today-spark").evaluate("(el) => getComputedStyle(el).height"), "44px")

    def test_keyboard_focus_rings_the_row_and_reveals_actions(self):
        self.load()
        row = self.page.locator("[data-row='r3']")
        focused = row.locator(".transcript-preview")
        focused.focus()
        self.page.keyboard.press("Tab")
        self.page.keyboard.press("Shift+Tab")
        self.assertEqual(row.evaluate("(el) => getComputedStyle(el).outlineStyle"), "solid")
        time.sleep(1.2)
        self.assertEqual(self.page.evaluate("document.activeElement.closest('[data-row]').dataset.row"), "r3")
        expect(row.locator(".today-actions")).to_have_css("opacity", "1")

    def test_1024_at_200_percent_focused_third_row_stays_visible(self):
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.load()
        self.page.evaluate("document.body.style.zoom = '200%'")
        row = self.page.locator("[data-row='r3']")
        focused = row.locator(".transcript-preview")
        focused.focus()
        box = row.bounding_box()
        self.assertGreaterEqual(box["y"], 0)
        geometry = self.page.evaluate("""() => ({
          sectionMin: getComputedStyle(document.querySelector('.today-main > .section-head')).minHeight,
          sectionMargin: getComputedStyle(document.querySelector('.today-main > .section-head')).marginBottom,
          pageGap: getComputedStyle(document.querySelector('.today-page')).gap,
          scrollY: window.scrollY, pageScroll: document.querySelector('#page').scrollTop,
          pageHeight: document.querySelector('#page').clientHeight,
        })""")
        self.assertLessEqual(box["y"] + box["height"], 768, str((box, geometry)))
        self.assertEqual(row.evaluate("(el) => getComputedStyle(el).outlineStyle"), "solid")

    def test_loading_after_300ms_preserves_header_and_seven_rows(self):
        data = copy.deepcopy(FIXTURES["populated"])
        def delayed(route):
            time.sleep(0.65)
            route.fulfill(json=data)
        self.page.route("**/api/home", delayed)
        self.page.add_init_script("""
          window.todayLoadingProof = null;
          new MutationObserver(() => {
            const loading = document.querySelector('.today-loading');
            if (loading && !window.todayLoadingProof) window.todayLoadingProof = {
              at: performance.now(), rows: loading.querySelectorAll('.today-row').length,
              visible: [...loading.querySelectorAll('.today-skel')].every(el => el.getBoundingClientRect().height > 0),
              date: !!loading.querySelector('.today-date'),
              notes: loading.querySelectorAll('[data-tab="notes"]').length,
              count: loading.querySelector('.today-count')?.textContent,
              allHistory: loading.querySelectorAll('a[href="#/history"]').length,
              rail: loading.querySelectorAll('.summary-card').length,
            };
          }).observe(document, {childList: true, subtree: true});
        """)
        self.page.add_init_script(f"window.flowTodayFixture = {json.dumps(data)};")
        self.page.goto(f"{self.server.origin}/#code={self.server.issue_auth_code()}&page=home", wait_until="commit")
        self.page.wait_for_selector(".today-page:not(.today-loading)")
        proof = self.page.evaluate("window.todayLoadingProof")
        self.assertGreaterEqual(proof.pop("at"), 250)
        self.assertEqual(proof, {"rows": 7, "visible": True, "date": True, "notes": 0, "count": None, "allHistory": 0, "rail": 0})

    def test_laptop_places_statistics_to_right_of_dictations(self):
        self.load()
        for width in (1081, 1147, 1200, 1440):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": 680})
                listing = self.page.locator(".today-list").bounding_box()
                summary = self.page.locator(".home-stats").bounding_box()
                self.assertLess(summary["y"], listing["y"])
                self.assertGreater(summary["x"], listing["x"] + listing["width"])
                self.assertLessEqual(summary["x"] + summary["width"], width)
                self.assertLessEqual(self.page.locator("#page").evaluate(
                    "el => el.scrollWidth - el.clientWidth"), 1)

    def test_1024_reflows_rail_below_list_without_horizontal_overflow(self):
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.load()
        self.assertEqual(self.page.locator(".today-layout").evaluate("(el) => getComputedStyle(el).gridTemplateColumns.split(' ').length"), 1)
        self.assertEqual(self.page.locator(".today-rail").evaluate("(el) => getComputedStyle(el).gridTemplateColumns.split(' ').length"), 2)
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 1024)
        self.page.locator(".today-rail").scroll_into_view_if_needed()
        self.assertTrue(self.page.locator(".summary-card:has(.today-accuracy)").is_visible())

    def test_200_percent_text_keeps_header_and_list_from_overlapping(self):
        self.load()
        self.page.evaluate("document.body.style.zoom = '200%'")
        section = self.page.locator(".today-main > .section-head").bounding_box()
        heading = self.page.locator(".today-main > .section-head h2").bounding_box()
        count = self.page.locator(".today-count").bounding_box()
        listing = self.page.locator(".today-list").bounding_box()
        self.assertGreaterEqual(listing["y"], section["y"] + section["height"] - 1)
        overlaps = heading["x"] < count["x"] + count["width"] and count["x"] < heading["x"] + heading["width"] and heading["y"] < count["y"] + count["height"] and count["y"] < heading["y"] + heading["height"]
        self.assertFalse(overlaps)

    def test_200_percent_text_reflows_rail_below_the_complete_main_column(self):
        self.load()
        self.page.evaluate("document.body.style.zoom = '200%'")
        main = self.page.locator(".today-main").bounding_box()
        rail = self.page.locator(".today-rail").bounding_box()
        self.assertGreaterEqual(rail["y"], main["y"] + main["height"] - 1)
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 1440)

    def test_1024_at_200_percent_keeps_section_and_setup_progress_on_one_line(self):
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.load()
        self.page.evaluate("document.body.style.zoom = '200%'")
        section_parts = [self.page.locator(".today-main > .section-head h2").bounding_box(),
                         self.page.locator(".today-count").bounding_box(),
                         self.page.locator(".today-main [data-act=search-history]").bounding_box()]
        section_heading = self.page.locator(".today-main > .section-head h2")
        self.assertLessEqual(section_heading.evaluate("(el) => el.scrollWidth"), section_heading.evaluate("(el) => el.clientWidth"))
        section = self.page.locator(".today-main > .section-head").bounding_box()
        self.assertLessEqual(section["height"], 72)
        self.assertTrue(all(part["y"] >= section["y"] and part["y"] + part["height"] <= section["y"] + section["height"] + 1 for part in section_parts))
        for index, left in enumerate(section_parts):
            for right in section_parts[index + 1:]:
                self.assertFalse(left["x"] < right["x"] + right["width"] and right["x"] < left["x"] + left["width"],
                                 str((left, right)))
        self.load("day_one")
        self.page.evaluate("document.body.style.zoom = '200%'")
        count = self.page.locator(".setup-count").bounding_box()
        heading = self.page.locator(".setup-progress h2").bounding_box()
        self.assertLessEqual(count["height"], 40)
        self.assertLessEqual(count["x"] + count["width"], 1024)
        self.assertGreaterEqual(count["x"], heading["x"] + heading["width"])
        self.assertLessEqual(self.page.locator(".setup-count").evaluate("(el) => el.scrollWidth"), self.page.locator(".setup-count").evaluate("(el) => el.clientWidth"))
        self.assertLessEqual(self.page.locator(".setup-progress").evaluate("(el) => el.scrollWidth"), self.page.locator(".setup-progress").evaluate("(el) => el.clientWidth"))
        self.assertEqual(self.page.locator(".setup-count").inner_text(), "3 of 6")

    def test_1024_at_200_percent_keeps_stopped_actions_visible_and_outside_message(self):
        failure = {"code": "core_crashed", "level": 4, "sentence": "Flow quit at 16:58",
                   "fix": {"label": "Restart dictation", "action": "restart_dictation"}}
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.load(change=lambda data: data.update(health="stopped", running=False, failures=[failure]))
        self.page.evaluate("document.body.style.zoom = '200%'")
        message = self.page.locator(".today-banner > div").first.bounding_box()
        controls = [self.page.locator("[data-action='report_crash']").bounding_box(),
                    self.page.locator(".today-banner [data-action='restart_dictation']").bounding_box()]
        for control in controls:
            self.assertGreaterEqual(control["x"], 0)
            self.assertLessEqual(control["x"] + control["width"], 1024)
            self.assertGreaterEqual(control["width"], 1)
        for control in controls:
            overlaps = (message["x"] < control["x"] + control["width"] and
                        control["x"] < message["x"] + message["width"] and
                        message["y"] < control["y"] + control["height"] and
                        control["y"] < message["y"] + message["height"])
            self.assertFalse(overlaps)

    def test_1024_at_200_percent_permission_and_agent_actions_do_not_cover_messages(self):
        self.page.set_viewport_size({"width": 1024, "height": 768})
        failure = {"code": "permission_off", "level": 3, "sentence": "Input Monitoring is off",
                   "fix": {"label": "Open Input Monitoring", "action": "open_permissions"}}
        changes = (lambda data: data.update(health="needs_you", failures=[failure]),
                   lambda data: data.update(agent_available=False))
        for change in changes:
            self.load(change=change)
            self.page.evaluate("document.body.style.zoom = '200%'")
            message = self.page.locator(".today-banner > div").first.bounding_box()
            action = self.page.locator(".today-banner > :last-child").bounding_box()
            self.assertGreaterEqual(action["x"], 0)
            self.assertLessEqual(action["x"] + action["width"], 1024)
            overlaps = (message["x"] < action["x"] + action["width"] and
                        action["x"] < message["x"] + message["width"] and
                        message["y"] < action["y"] + action["height"] and
                        action["y"] < message["y"] + message["height"])
            self.assertFalse(overlaps)

    def test_light_dark_and_system_dark_remap_real_tokens(self):
        colours = {}
        for theme, system in (("light", "light"), ("dark", "dark"), ("system", "dark")):
            self.page = self.browser.new_page(viewport={"width": 1440, "height": 900})
            self.page.set_default_timeout(4000)
            self.page.emulate_media(color_scheme=system)
            self.page.route("**/api/state", lambda route: route.fulfill(json={"theme": theme, "health": "ready", "failures": []}))
            self.page.add_init_script(f"localStorage.setItem('flow-theme', '{theme}')")
            self.load()
            expected = theme
            self.assertEqual(self.page.locator("html").get_attribute("data-theme"), expected)
            colours[theme] = self.page.locator(".summary-card:has(.today-accuracy)").evaluate("(el) => getComputedStyle(el).backgroundColor")
            self.assertEqual(self.page.locator("#app-header #appearance").count(), 1)
        self.assertNotEqual(colours["light"], colours["dark"])
        self.assertEqual(colours["dark"], colours["system"])


if __name__ == "__main__":
    unittest.main()
