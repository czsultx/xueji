"""Desktop integration tests; do not touch actual user data or source drives."""
import importlib.util
import unittest
from unittest.mock import patch
import tkinter as tk


class DesktopModuleTest(unittest.TestCase):
    def test_player_arrows_do_not_seek_while_editing_marker_title(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from tkinter import ttk
        from xueji.player import Player
        root = tk.Tk()
        root.withdraw()
        try:
            entry = ttk.Entry(root)
            player = SimpleNamespace(seek_relative=Mock())
            Player.seek_key(player,SimpleNamespace(widget=entry),-5)
            player.seek_relative.assert_not_called()
            Player.seek_key(player,SimpleNamespace(widget=root),5)
            player.seek_relative.assert_called_once_with(5)
        finally:
            root.destroy()

    def test_desktop_is_implemented(self):
        self.assertIsNotNone(importlib.util.find_spec('xueji.app'), '尚未实现桌面窗口')

    def test_desktop_workflow(self):
        if importlib.util.find_spec('xueji.app') is None:
            self.skipTest('Waiting for desktop implementation')
        from xueji.smoke import run_smoke
        report = run_smoke()
        self.assertTrue(report['ok'])
        self.assertGreaterEqual(report['checks'], 8)

    def test_tag_picker_selects_existing_and_adds_manual_tags(self):
        from xueji.dialogs import TagDialog
        root = tk.Tk()
        root.withdraw()
        try:
            with patch('xueji.dialogs.Form.finish'):
                dialog = TagDialog(root, ['Python', '入门', '项目'], initial=['入门'])
            dialog.filter_var.set('py')
            dialog.listbox.selection_set(0)
            dialog.filter_var.set('')
            dialog.new_var.set('python，复习')
            dialog.submit()
            self.assertEqual(set(dialog.result), {'Python', '入门', '复习'})
            with patch('xueji.dialogs.Form.finish'):
                cancelled = TagDialog(root, ['Python'], initial=['Python'])
            cancelled.destroy()
            self.assertIsNone(cancelled.result)
        finally:
            root.destroy()
