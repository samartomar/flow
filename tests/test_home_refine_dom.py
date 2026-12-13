"""Use the served Refine page against a disposable profile."""
import sys
import unittest

from flow.home.server import HomeServer
from flow.profile import Profile
from test_home import Pumped

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sys.platform == "darwin" and sync_playwright, "Mac browser verification")
class RefineApps(unittest.TestCase):
    def setUp(self):
        self.h = Pumped(self)
        self.server = HomeServer(self.h.home.api.handle)
        self.server.start()
        self.addCleanup(self.server.stop)
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        self.addCleanup(browser.close)
        self.page = browser.new_page(viewport={"width": 1120, "height": 720})
        self.page.set_default_timeout(3000)
        self.page.goto(f"{self.server.origin}/#token={self.server.token}&page=refine")

    def add(self, name, kind):
        p = self.page
        p.locator('[data-act="app-add-focus"]').click()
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
        expect(p.locator(".row").filter(has_text="Messages")).to_contain_text("Tidy up")
        p.locator(".row").filter(has_text="Mail").get_by_text("Change").click()
        p.locator(".row").filter(has_text="Mail").get_by_text("Remove").click()
        expect(p.locator(".row").filter(has_text="Mail")).to_have_count(0)
        saved = Profile(self.h.folder / "profile.json")
        saved.load()
        self.assertEqual(saved.kinds, {"messages": "tidy", "textedit": "message"})
