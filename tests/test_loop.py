"""Tests for Dark Cinema A-B loop bar, MPV loop commands, and CinemaSlider loop visuals."""
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from xueji.loop_ui import LoopBar, point_text
from xueji.mpv_engine import MPV
from xueji.player import CinemaSlider, _configure_player_styles


class LoopTests(unittest.TestCase):
    def test_point_text_formatting(self):
        self.assertEqual(point_text(None), '--:--.---')
        self.assertEqual(point_text(12.345), '00:12.345')
        self.assertEqual(point_text(3661.5), '1:01:01.500')

    def test_controls_validate_toggle_clear_and_slider_sync(self):
        root = tk.Tk()
        root.withdraw()
        try:
            _configure_player_styles(root)
            sync_mock = Mock()
            player = SimpleNamespace(
                ready=False, position=1.0, duration=10.0, engine=Mock(),
                send=Mock(), status=tk.StringVar(), sync_seek_loop=sync_mock,
            )
            bar = LoopBar(root, player)
            bar.set_point('a')
            self.assertIsNone(bar.a)
            player.ready = True
            bar.set_point('b')
            self.assertIsNone(bar.b)
            bar.set_point('a')
            player.position = 0.5
            bar.set_point('b')
            self.assertIsNone(bar.b)
            player.position = 3.0
            bar.set_point('b')
            bar.toggle()
            self.assertTrue(bar.active)
            player.engine.set_loop.assert_called_once_with(1.0, 3.0)
            player.send.assert_any_call('seek', 1.0, 'absolute+exact')
            sync_mock.assert_called_with(1.0, 3.0, True)
            bar.toggle()
            self.assertFalse(bar.active)
            self.assertEqual((bar.a, bar.b), (1.0, 3.0))
            bar.toggle()
            player.position = 4.0
            bar.set_point('a')
            self.assertFalse(bar.active)
            self.assertIsNone(bar.b)
            bar.clear()
            self.assertIsNone(bar.a)
            self.assertIsNone(bar.b)

            slider = CinemaSlider(root, maximum=100.0, value=25.0)
            slider.set_loop(0.1, 0.4, True)
            self.assertEqual(slider._loop, (0.1, 0.4, True))
        finally:
            root.destroy()

    def test_mpv_set_loop_validation_and_commands(self):
        fake = MPV.__new__(MPV)
        fake.command = Mock()
        fake.set_loop(2.0, 5.5)
        self.assertEqual(fake.command.call_args_list[-3][0], ('set', 'ab-loop-count', 'inf'))
        self.assertEqual(fake.command.call_args_list[-2][0], ('set', 'ab-loop-a', 2.0))
        self.assertEqual(fake.command.call_args_list[-1][0], ('set', 'ab-loop-b', 5.5))
        with self.assertRaises(ValueError):
            fake.set_loop(5.0, 5.0)
        with self.assertRaises(ValueError):
            fake.set_loop(-1.0, 2.0)
        with self.assertRaises(ValueError):
            fake.set_loop(1.0, float('nan'))


if __name__ == '__main__':
    unittest.main()
