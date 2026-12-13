"""A pending Refine reply must not strand the Mac menu over the panel."""

import unittest
from types import SimpleNamespace
from unittest import mock

from flow import pill_menu
from flow.session import Event, REFINE, State
from test_ui_compact import panel_pill


class MacPillPopup(unittest.TestCase):
    def test_drawn_popup_neither_grabs_input_nor_runs_a_nested_event_loop(self):
        menu = object.__new__(pill_menu.PillMenu)
        menu.master = mock.Mock(work=(0, 0, 800, 600), lite=False)
        menu._rows = lambda: iter(())
        with mock.patch.object(pill_menu.tk, "Toplevel") as top, \
                mock.patch.object(pill_menu.tk, "Canvas"), \
                mock.patch.object(pill_menu, "_shell_window"), \
                mock.patch.object(pill_menu, "_round_rect"), \
                mock.patch.object(pill_menu, "mac_panel"), \
                mock.patch.object(pill_menu, "mac_shape"):
            menu.tk_popup(10, 10)
        panel = top.return_value
        panel.grab_set.assert_not_called()
        panel.wait_window.assert_not_called()
        self.assertIs(menu.master._active_pill_menu, menu)
        panel.focus_force.assert_called_once()
        destroy = next(binding.args[1] for binding in panel.bind.call_args_list
                       if binding.args[0] == "<Destroy>")
        destroy(SimpleNamespace(widget=panel))
        self.assertIsNone(menu.master._active_pill_menu)
        self.assertIsNone(menu.popup)

    def test_incoming_reply_dismisses_a_menu_even_if_the_panel_is_already_open(self):
        pill = panel_pill(State.REFINING, mode=REFINE)
        pill._panel_mode = REFINE
        pill._open_panel()
        menu = pill._active_pill_menu = mock.Mock()
        pill.session.events.return_value = [Event("reply", "Ready to send")]
        pill._pump_events()
        menu.dismiss.assert_called_once()
        self.assertEqual(pill._panel_result, "Ready to send")

    def test_first_press_dismisses_the_menu_and_activates_the_hit_control(self):
        for control, action in (("copy", "_copy_result"), ("edit", "_open_editor"),
                                ("send", "_panel_send"), ("close", "_close_panel")):
            with self.subTest(control=control):
                pill = panel_pill(mode=REFINE)
                pill._panel_mode = REFINE
                pill._panel_result = "Ready to send"
                pill._open_panel()
                menu = pill._active_pill_menu = mock.Mock()
                rect = getattr(pill._panel_layout(), control)
                x, y = (pill.dev((a + b) / 2) for a, b in zip(rect[:2], rect[2:]))
                with mock.patch.object(pill, action) as activate:
                    pill._on_press(SimpleNamespace(x=x, y=y, x_root=x, y_root=y))
                    pill._on_release()
                menu.dismiss.assert_called_once()
                activate.assert_called_once()
