"""OS notifications follow the ladder, once per cause and never with dictation."""

import unittest

from flow.failure import ladder
from flow.notifications import Notifications


class Backend:
    def __init__(self):
        self.shown = []
        self.withdrawn = []

    def notify(self, failure):
        self.shown.append(failure)

    def withdraw(self, code):
        self.withdrawn.append(code)


def snapshot(*failures, draft="private words never for the lock screen"):
    return {"draft": draft, "failures": list(failures)}


class TestNotifications(unittest.TestCase):
    def setUp(self):
        self.backend = Backend()
        self.notifications = Notifications(self.backend)

    def test_only_a_hidden_level_three_cause_notifies_once_and_withdraws(self):
        hidden = ladder("permission_off", False)
        visible = ladder("permission_off", True)
        card = ladder("not_pasted", False)
        self.notifications.sync(snapshot(visible, card))
        self.assertEqual(self.backend.shown, [])
        self.notifications.sync(snapshot(hidden))
        self.notifications.sync(snapshot(hidden))
        self.assertEqual(self.backend.shown, [hidden])
        self.notifications.sync(snapshot())
        self.assertEqual(self.backend.withdrawn, ["permission_off"])

    def test_a_recurring_cause_can_notify_again_after_it_was_fixed(self):
        failure = ladder("model_missing", False)
        self.notifications.sync(snapshot(failure))
        self.notifications.sync(snapshot())
        self.notifications.sync(snapshot(failure))
        self.assertEqual(len(self.backend.shown), 2)

    def test_a_second_crash_notifies_even_when_the_pill_is_visible(self):
        crash = ladder("core_crashed", True)
        self.notifications.sync(snapshot(crash))
        self.assertEqual(self.backend.shown, [crash])

    def test_notification_content_is_only_the_named_cause_and_fix(self):
        self.notifications.sync(snapshot(ladder("key_helper_exited", False)))
        failure = self.backend.shown[0]
        self.assertNotIn("private words", repr(failure))
        self.assertEqual(set(failure), {"code", "sentence", "level", "fix"})

    def test_incremental_active_update_survives_partial_failure(self):
        first = ladder("permission_off", False)
        second = ladder("model_missing", False)

        def flaky_notify(failure):
            if failure["code"] == "model_missing":
                raise RuntimeError("transient notification failure")
            self.backend.shown.append(failure)

        self.backend.notify = flaky_notify
        with self.assertRaises(RuntimeError):
            self.notifications.sync(snapshot(first, second))
        # First cause was notified and must already be tracked in self.active.
        self.assertIn("permission_off", self.notifications.active)
        self.assertNotIn("model_missing", self.notifications.active)


if __name__ == "__main__":
    unittest.main()
