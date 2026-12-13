import time
import unittest

from test_home import Pumped


class TestTodayApi(unittest.TestCase):
    def test_home_supplies_the_local_calendar_date_for_its_header(self):
        h = Pumped(self)
        status, page = h.call("GET", "/api/home")
        self.assertEqual(status, 200)
        expected = time.strftime("%A %d %B").replace(" 0", " ")
        self.assertEqual(page["date"], expected)


if __name__ == "__main__":
    unittest.main()
