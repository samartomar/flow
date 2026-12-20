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
                mock.patch.object(pill_menu, "_objc_send", return_value=None), \
                mock.patch.object(pill_menu, "mac_shape"):
            menu.tk_popup(10, 10)
        panel = top.return_value
        panel.grab_set.assert_not_called()
        panel.wait_window.assert_not_called()
        self.assertIs(menu.master._active_pill_menu, menu)
        panel.focus_force.assert_not_called()
        panel.focus_set.assert_called_once_with()
        self.assertNotIn("<FocusOut>", [b.args[0] for b in panel.bind.call_args_list])
        destroy = next(binding.args[1] for binding in panel.bind.call_args_list
                       if binding.args[0] == "<Destroy>")
        destroy(SimpleNamespace(widget=panel))
        self.assertIsNone(menu.master._active_pill_menu)
        self.assertIsNone(menu.popup)

    def test_only_an_outside_click_dismisses_the_popup(self):
        panel = mock.Mock()
        panel.winfo_rootx.return_value = 50
        panel.winfo_rooty.return_value = 120
        panel.winfo_pointerxy.return_value = (75, 145)
        buttons = mock.Mock(side_effect=(0, 1, 0, 1))
        pill_menu._watch_outside(panel, 252, 230, buttons)
        for _ in range(2):
            panel.master.after.call_args.args[1]()
        panel.destroy.assert_not_called()
        panel.winfo_pointerxy.return_value = (15, 80)
        panel.master.after.call_args.args[1]()
        panel.destroy.assert_called_once_with()

    def test_repeated_not_pasted_card_does_not_dismiss_a_menu(self):
        pill = panel_pill(State.IDLE)
        pill.session.failures = [{"code": "not_pasted", "holding": False}]
        pill._sync_failures()
        self.assertTrue(pill._panel_open)
        menu = pill._active_pill_menu = mock.Mock()
        pill._sync_failures()
        menu.dismiss.assert_not_called()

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

    def test_oversized_menu_clamps_origin_before_platform_popup(self):
        menu = object.__new__(pill_menu.PillMenu)
        menu.master = mock.Mock(work=(20, 30, 300, 200), lite=False)
        menu._rows = lambda: iter(())
        menu.winfo_reqwidth = lambda: 400
        menu.winfo_reqheight = lambda: 300
        with mock.patch.object(pill_menu.tk.Menu, "tk_popup") as fallback:
            menu.tk_popup(500, 500, "entry")
        fallback.assert_called_once_with(20, 30, "entry")

    def test_empty_variable_is_guarded_and_bg_tag_used_for_highlight(self):
        menu = object.__new__(pill_menu.PillMenu)
        menu.master = mock.Mock(work=(0, 0, 800, 600), lite=False,
                               _text_width=lambda s, _f: len(s) * 6)
        menu._rows = lambda: iter([(0, "checkbutton", 6, 32)])
        menu.type = lambda _i: "checkbutton"
        menu.entrycget = lambda _i, opt: {"label": "Item", "state": "normal", "variable": "", "accelerator": ""}.get(opt, "")
        menu.getvar = mock.Mock()
        menu.dismiss = mock.Mock()
        canvas = mock.Mock()
        bg_marker = object()
        with mock.patch.object(pill_menu.tk, "Toplevel") as top, \
                mock.patch.object(pill_menu.tk, "Canvas", return_value=canvas), \
                mock.patch.object(pill_menu, "_shell_window"), \
                mock.patch.object(pill_menu, "_round_rect", return_value=bg_marker), \
                mock.patch.object(pill_menu, "_mark"), \
                mock.patch.object(pill_menu, "mac_panel"), \
                mock.patch.object(pill_menu, "_objc_send", return_value=None), \
                mock.patch.object(pill_menu, "mac_shape"):
            top.return_value.winfo_rootx.return_value = 0
            top.return_value.winfo_rooty.return_value = 0
            menu.tk_popup(10, 10)
            menu.getvar.assert_not_called()
            hover = next(b.args[1] for b in menu.popup.bind.call_args_list if b.args[0] == "<Motion>")
            hover(SimpleNamespace(widget=canvas, x_root=20, y_root=20))
        canvas.tag_raise.assert_called_once_with("highlight", bg_marker)
        esc = next(b.args[1] for b in menu.popup.bind.call_args_list if b.args[0] == "<Escape>")
        self.assertEqual(esc(None), "break")
        menu.dismiss.assert_called_once()

    def test_transient_popup_destroys_menu_after_dismissal(self):
        menu = object.__new__(pill_menu.PillMenu)
        menu._transient = True
        menu.master = mock.Mock(work=(0, 0, 800, 600), lite=False)
        menu._rows = lambda: iter(())
        menu.destroy = mock.Mock()
        with mock.patch.object(pill_menu.tk, "Toplevel") as top, \
                mock.patch.object(pill_menu.tk, "Canvas"), \
                mock.patch.object(pill_menu, "_shell_window"), \
                mock.patch.object(pill_menu, "_round_rect"), \
                mock.patch.object(pill_menu, "mac_panel"), \
                mock.patch.object(pill_menu, "_objc_send", return_value=None), \
                mock.patch.object(pill_menu, "mac_shape"):
            menu.tk_popup(10, 10)
        panel = top.return_value
        destroy_cb = next(b.args[1] for b in panel.bind.call_args_list if b.args[0] == "<Destroy>")
        destroy_cb(SimpleNamespace(widget=panel))
        menu.destroy.assert_called_once_with()
