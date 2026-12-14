"""Use the served Refine page against a disposable profile."""
import sys
import unittest

from flow.home.server import HomeServer
from flow.home.window import find_browser
from flow.profile import Profile
from test_home import Pumped

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


BROWSER = find_browser()


@unittest.skipUnless(sync_playwright and BROWSER, "Playwright and installed browser")
class RefineApps(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.server = HomeServer(self.h.home.api.handle)
        self.server.start()
        self.addCleanup(self.server.stop)
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        browser = pw.chromium.launch(executable_path=BROWSER[1], headless=True)
        self.addCleanup(browser.close)
        self.page = browser.new_page(viewport={"width": 1120, "height": 720})
        self.page.set_default_timeout(3000)
        self.page.goto(f"{self.server.origin}/#token={self.server.token}&page=refine")

    def add(self, name, kind):
        p = self.page
        p.locator('[data-act="app-add-focus"]').click()
        if sys.platform == "win32":
            name = name.removesuffix(".app") + ".exe"
        p.locator("#app-exe").fill(name)
        p.locator("#app-kind").select_option(kind)
        p.locator('[data-act="app-add"]').click()
        expect(p.locator("#app-exe")).to_have_count(0)

    def test_independent_changes_survive_reload(self):
        p = self.page
        self.add("Mail.app", "email")
        self.add("Messages", "message")
        self.add("TextEdit", "message")
        p.reload()
        p.locator(".row").filter(has_text="Messages").get_by_text("Change").click()
        row = p.locator(".row").filter(has_text="Messages")
        row.locator("select").select_option("tidy")
        row.get_by_text("Save").click()
        expect(row.get_by_text("Change")).to_be_visible()
        expect(row).to_contain_text("Tidy up")
        p.locator(".row").filter(has_text="Mail").get_by_text("Change").click()
        p.locator(".row").filter(has_text="Mail").get_by_text("Remove").click()
        expect(p.locator(".row").filter(has_text="Mail")).to_have_count(0)
        saved = Profile(self.h.folder / "profile.json")
        saved.load()
        expected = {"messages": "tidy", "textedit": "message"}
        if sys.platform == "win32":
            expected = {key + ".exe": style for key, style in expected.items()}
        self.assertEqual(saved.kinds, expected)

    @unittest.skipIf(sys.platform == "darwin", "Mac also offers a delivery destination")
    def test_default_style_changes_without_an_unsupported_delivery_control(self):
        p = self.page
        row = p.locator(".fallback-row")
        expect(row).to_contain_text("Everywhere else")
        row.get_by_text("Change").click()
        expect(row.locator("#refine-fallback")).to_have_count(0)
        row.locator("#refine-default").select_option("tidy")
        row.get_by_text("Save").click()
        expect(row.get_by_text("Change")).to_be_visible()
        p.reload()
        expect(row).to_contain_text("Tidy up")

    @unittest.skipUnless(sys.platform == "darwin", "Mac delivery destinations")
    def test_fallback_can_change_without_losing_style_or_app_rules(self):
        self.add("Mail", "email")
        p = self.page
        row = p.locator(".row").filter(has_text="When no app is configured")
        expect(row).to_contain_text("Open in Notes")
        for route, label in (("clipboard", "Copy to clipboard"), ("direct", "Insert directly"),
                             ("notes", "Open in Notes")):
            row.get_by_text("Change").click()
            p.locator("#refine-fallback").select_option(route)
            if route != "notes":
                p.locator("#refine-default").select_option("tidy")
            row.get_by_text("Save").click()
            expect(row.get_by_text("Change")).to_be_visible()
            p.reload()
            expect(row).to_contain_text(label)
            saved = Profile(self.h.folder / "profile.json")
            saved.load()
            self.assertEqual(saved.refine_fallback, route)
            self.assertEqual(saved.refine_kind, "tidy")
            self.assertEqual(saved.kinds, {"mail": "email"})
