"""Pin the document even when macOS replaces its title bar on a Space change."""
from unittest import TestCase, mock

from flow import windows_mac as wm, ui_compact as uc
from test_ui_compact import panel_pill
from test_windows_mac import win


class SpacePin(TestCase):
    def setUp(self):
        self.doc = win(11, 50, frame=(0, 34, 1147, 719))
        self.other = win(12, 50, frame=self.doc["frame"])
        self.rows = [win(27, 50, frame=(6, 8, 66, 20)),
                     win(18, 50, frame=(0, 34, 1147, 32)), self.doc]
        self.enterContext(mock.patch.object(wm, "pin_editor", return_value=None))
        self.enterContext(mock.patch.object(uc.sys, "platform", "darwin"))
        self.enterContext(mock.patch.object(wm, "_windows", side_effect=self.windows))
        self.enterContext(mock.patch.object(wm, "_front_pid", return_value=50))
        for name in ("foreground_hwnd", "window_alive", "window_pid"):
            self.enterContext(mock.patch.object(uc, name, getattr(wm, name)))
        self.p = panel_pill()
        self.p._say = mock.Mock()
        self.p._note_front = mock.Mock()
        self.p.paste_target = 27
        self.p._toggle_pin()

    def windows(self, option, relative=0):
        if relative:
            return [w for w in self.rows + [self.doc, self.other] if w["number"] == relative]
        return self.rows

    def test_switch_and_paste_uses_recreated_controls_only_for_delivery(self):
        self.rows = [self.other]
        self.p._track_target()
        self.assertEqual(self.p.pinned, 11)
        self.assertEqual(self.p.paste_target, 11)
        sent = []
        self.p.on_send = lambda text, target: sent.append((text, target))
        self.p.landing_probe = lambda *_: ""
        self.p._schedule_pin_restore = mock.Mock()

        def raise_document(number):
            self.assertEqual(number, 11)
            self.rows = [win(99, 50, frame=(6, 8, 66, 20)), self.doc]
            return True

        with mock.patch.object(uc, "bring_forward", side_effect=raise_document):
            self.assertEqual(self.p._hand("words", 11), "")
        self.assertEqual(sent, [("words", 99)])
        self.p._schedule_pin_restore.assert_called_once_with(12, 11)

    def test_same_process_different_document_cannot_receive_paste(self):
        self.rows = [self.other]
        self.p.on_send = mock.Mock(return_value="")
        with mock.patch.object(uc, "bring_forward", return_value=True):
            self.assertTrue(self.p._hand("words", self.p.pinned))
        self.p.on_send.assert_not_called()

    def test_off_space_editor_can_receive_dictation_without_moving_focus(self):
        self.rows = [self.other]
        self.p._pin_editor = mock.Mock()
        self.p._pin_editor.insert.return_value = True
        self.p.on_send = mock.Mock()
        with mock.patch.object(uc, "bring_forward", return_value=False) as switch:
            self.assertEqual(self.p._hand("words", 11), "")
        self.p._pin_editor.insert.assert_called_once_with("words")
        self.p.on_send.assert_not_called()
        switch.assert_not_called()
