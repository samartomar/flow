import unittest
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


STATIC = Path(__file__).resolve().parent.parent / "flow" / "home" / "static"


@unittest.skipIf(sync_playwright is None, "Playwright is available in the browser verification environment")
class HistoryRealDomTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(channel="chrome", headless=True)
        except Exception:
            cls.playwright.stop()
            raise unittest.SkipTest("installed Chrome is required for real DOM verification")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 1440, "height": 900})
        self.page.set_content('<!doctype html><html><head></head><body><main id="page" class="page"></main><div id="toast"></div></body></html>')
        for name in ("tokens.css", "app.css", "history.css"):
            self.page.add_style_tag(path=str(STATIC / name))
        self.page.add_script_tag(path=str(STATIC / "runtime.js"))
        self.page.add_script_tag(path=str(STATIC / "history.js"))
        self.page.evaluate(r"""
() => {
  const refined = {id: 'refined', kind: 'refined', outcome: 'refined', style: 'Prompt', text: 'Look at why the export queue drains early.', time: '16:42', app: 'Terminal'};
  const asked = {id: 'asked', kind: 'asked', outcome: 'asked', text: 'Should the retry live in the scheduler?', answer: 'In the scheduler.', time: '16:20', ws: 'billing'};
  const aside = {id: 'aside', kind: 'set_aside', outcome: 'set_aside', text: 'and the cache key should still', time: '16:02', recover: true, why: 'Too quiet to be sure it was you'};
  const failed = {id: 'failed', kind: 'dictated', outcome: 'not_pasted', text: 'Ask whether the cache key includes the platform.', time: '15:48', recover: true, note: 'Terminal was blocking typing'};
  const long = {id: 'long', kind: 'dictated', outcome: 'dictated', text: Array.from({length: 65}, (_, i) => 'word' + i).join(' '), time: '14:10', app: 'Slack'};
  const groups = (rows, query = '') => [{day: 'Today', count: rows.length, entries: rows}];
  const base = (rows, extra = {}) => ({choice: 'keep', profile: true, days: 30, kind: 'all', query: '', total_count: 5, match_count: rows.length, counts: {all: 5, dictated: 2, refined: 1, asked: 1, set_aside: 1}, entries: rows, groups: groups(rows), today: {words: 0}, ...extra});
  window.rows = {refined, asked, aside, failed, long};
  window.allData = base([refined, asked, aside, failed, long]);
  window.searchData = base([aside, failed], {query: 'cache key', match_count: 2, total_count: 5, counts: {all: 2, dictated: 1, refined: 0, asked: 0, set_aside: 1}});
  window.emptyData = base([], {query: 'quarterly forecast', match_count: 0, entries: [], groups: []});
  window.askedData = base([asked], {kind: 'asked', match_count: 1});
  window.currentData = allData;
  window.calls = [];
  window.copied = [];
  window.flowTheme = {current: () => document.documentElement.dataset.theme || 'light', apply: (theme) => { document.documentElement.dataset.theme = theme; }};
  Object.defineProperty(navigator, 'clipboard', {value: {writeText: async (text) => copied.push(text)}});
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  window.draw = () => { document.getElementById('page').innerHTML = FlowPages.render('history', currentData, window.context); };
  window.context = {
    esc, icon: () => '<svg class="icon"></svg>', C: {}, HERE: 'this Mac',
    redraw: draw, toast: (text) => { document.getElementById('toast').textContent = text; },
    fetchPage: () => context.api('history/list', {}),
    run: async (fn, message) => { const result = await fn(); if (result) { currentData = result; draw(); } if (message) context.toast(message); },
    api: async (path, body = {}) => {
      calls.push({path, body});
      if (path === 'history/list') {
        if (body.query === 'quarterly forecast') return emptyData;
        if (body.query === 'cache key') return searchData;
        if (body.kind === 'asked') return askedData;
        return allData;
      }
      if (path === 'history/heard') return {id: body.id, heard: 'look at why the export cue drains early', corrected: 'look at why the export queue drains early', landed: refined.text, words: [{word: 'cue', score: -0.544727, scale: 'token', unsure: true}], lexicon: true};
      if (path === 'history/pause') { [allData, searchData, emptyData, askedData].forEach((data) => { data.paused = body.paused; }); return {}; }
      return {};
    },
  };
  let timer;
  document.addEventListener('input', (event) => {
    if (event.target.id !== 'history-q') return;
    clearTimeout(timer);
    timer = setTimeout(() => context.run(() => context.api('history/list', {kind: 'all', query: event.target.value})), 250);
  });
  document.addEventListener('click', (event) => {
    const element = event.target.closest('[data-act]');
    if (element) FlowPages.action('history', element.dataset.act, element, context);
  });
  draw();
}
""")

    def tearDown(self):
        self.page.close()

    def test_trailing_more_menu_reachable_by_keyboard_and_pointer(self):
        self.page.locator('[data-act="history-kind"][data-value="asked"]').click()
        self.page.wait_for_selector(".history-answer")
        row = self.page.locator(".history-item").last
        summary = row.locator("summary")
        summary.press("Enter")
        self.page.keyboard.press("Tab")
        self.assertTrue(row.locator('[data-act="history-fix"]').evaluate("el => el === document.activeElement"))
        self.page.keyboard.press("Escape")
        self.assertTrue(summary.evaluate("el => el === document.activeElement && !el.parentElement.open"))
        summary.click()
        row.locator('[data-act="history-delete"]').click(trial=True)
        row.locator('[data-act="history-heard"]').click()
        self.page.wait_for_selector(".history-unsure")

    def test_filters_search_rows_heard_correction_copy_and_loading(self):
        self.page.locator('[data-act="history-kind"][data-value="asked"]').click()
        self.page.wait_for_selector('.history-answer:text("In the scheduler.")')
        self.page.locator('#history-q').fill('cache key')
        self.page.wait_for_selector('mark:text("cache key")')
        self.assertEqual(self.page.locator('mark').count(), 2)
        self.assertIn('Today · 2 matches', self.page.locator('.history-daybar').inner_text())
        self.page.locator('.history-item').nth(0).focus()
        self.assertEqual(self.page.locator('.history-item').nth(0).locator('.history-actions').evaluate('(el) => getComputedStyle(el).opacity'), '1')
        self.page.locator('[data-act="history-copy"][data-id="aside"]').click()
        self.page.wait_for_function('copied.length === 1')
        self.page.locator('[data-row="aside"] summary[aria-label="More actions"]').click()
        self.page.locator('[data-act="history-heard"][data-id="aside"]').click()
        self.page.wait_for_selector('.history-unsure[title="Not sure: 58%"]')
        self.page.get_by_role("button", name="Copy original words").click()
        self.page.wait_for_function("copied.length === 2")
        self.assertEqual(self.page.evaluate("copied[1]"), "look at why the export cue drains early")
        self.page.locator('.history-unsure').click()
        self.page.locator('[data-history-fix="right"]').fill('queue')
        self.page.locator('[data-act="history-fix-always"]').click()
        self.page.wait_for_selector('.history-correction-confirm')
        self.page.locator('[data-act="history-correction-yes"]').click()
        self.page.wait_for_function("calls.some((call) => call.path === 'history/fix' && call.body.confirmed === true && call.body.wrong === 'cue' && call.body.right === 'queue')")
        self.page.locator('[data-act="history-pause"]').click()
        self.page.wait_for_selector('.history-paused')
        self.page.locator('.history-paused [data-act="history-resume"]').click()
        self.page.wait_for_selector('.history-paused', state='detached')
        self.page.evaluate("document.getElementById('page').innerHTML = FlowPages.loading('history', window.context)")
        self.page.wait_for_selector('.history-loading .history-skeleton-row')
        self.assertEqual(self.page.locator('.history-skeleton-row').count(), 8)

    def test_text_scale_and_dark_theme_keep_rows_readable(self):
        words = self.page.locator('[data-row="refined"] .history-words')
        self.assertEqual(words.evaluate('(el) => getComputedStyle(el).fontSize'), '16px')
        self.assertEqual(words.evaluate('(el) => getComputedStyle(el).lineHeight'), '22px')
        original = words.bounding_box()
        self.page.evaluate("document.body.style.zoom = '200%'")
        scaled = words.bounding_box()
        self.assertEqual(scaled['height'], original['height'] * 2)
        self.assertEqual(words.inner_text(), 'Look at why the export queue drains early.')
        self.assertEqual(self.page.locator('.history-item').count(), 5)
        self.page.evaluate("document.body.style.zoom = ''")
        self.page.evaluate("window.flowTheme.apply('dark')")
        self.page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
        self.assertEqual(self.page.locator('.history-item').count(), 5)
        self.assertEqual(self.page.locator('.history-list').evaluate('(el) => getComputedStyle(el).backgroundColor'), 'rgb(41, 38, 34)')

    def test_drawn_density_recovery_washes_and_search_chrome_survive_text_scaling(self):
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.page.evaluate("document.documentElement.style.fontSize = '200%'")
        words = self.page.locator('[data-row="refined"] .history-words')
        self.assertEqual(words.evaluate('(el) => getComputedStyle(el).fontSize'), '16px')
        self.assertEqual(self.page.locator('.history-head h1').evaluate(
            '(el) => getComputedStyle(el).fontSize'), '28px')
        self.assertEqual(self.page.locator('.history-head .sub').evaluate(
            '(el) => getComputedStyle(el).fontSize'), '14px')
        self.assertLessEqual(self.page.locator('.history-filters').evaluate(
            '(el) => el.getBoundingClientRect().right'), 1024)
        aside = self.page.locator('[data-row="aside"]')
        failed = self.page.locator('[data-row="failed"]')
        self.assertNotEqual(aside.evaluate('(el) => getComputedStyle(el).backgroundColor'), 'rgba(0, 0, 0, 0)')
        self.assertNotEqual(failed.evaluate('(el) => getComputedStyle(el).backgroundColor'), 'rgba(0, 0, 0, 0)')
        for row in (aside, failed):
            time_box = row.locator('.history-time').bounding_box()
            words_box = row.locator('.history-words').bounding_box()
            self.assertLessEqual(time_box['x'] + time_box['width'], words_box['x'])
        self.page.locator('#history-q').fill('cache key')
        self.page.wait_for_selector('.history-words mark')
        self.assertEqual(self.page.locator('.history-list-foot').count(), 0)
        self.assertEqual(self.page.locator('#history-q').get_attribute('type'), 'text')
        self.assertEqual(self.page.locator('#history-q').get_attribute('role'), 'searchbox')

    def test_no_results_clear_and_long_row_expansion(self):
        self.page.locator('#history-q').fill('quarterly forecast')
        self.page.wait_for_selector('.history-empty')
        self.assertIn('Nothing you said matches', self.page.locator('.history-empty').inner_text())
        self.page.locator('[data-act="history-clear-search"]').click()
        self.page.wait_for_selector('[data-row="long"]')
        self.assertEqual(self.page.locator('[data-row="long"] .history-words').evaluate('(el) => getComputedStyle(el).webkitLineClamp'), '3')
        self.page.locator('[data-act="row-expand"][data-row-key="long"]').click()
        self.assertIn('Show less', self.page.locator('[data-row="long"]').inner_text())


if __name__ == "__main__":
    unittest.main()
