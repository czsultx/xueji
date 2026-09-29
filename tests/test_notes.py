import tempfile
from pathlib import Path
import tkinter as tk
import unittest
from unittest.mock import patch

from xueji.app import Application
from xueji.scanner import ScanEntry
from xueji.store import Store


class NotesTests(unittest.TestCase):
    def test_independent_note_edit_cancel_clear_and_restore_offline(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp) / 'catalog.sqlite3')
            sid = store.add_source('离线课程', str(Path(temp) / 'absent-drive'))
            store.apply_scan(sid, [ScanEntry('lesson.mp4', 1, 0)])
            vid = store.videos()[0]['id']
            store.edit_video(vid, ['Python'], '已有笔记', '在学')
            root = tk.Tk()
            root.withdraw()
            try:
                app = Application(root, store)
                app.video_tree.selection_set(str(vid))
                app.on_video_selection()
                self.assertTrue(hasattr(app, 'edit_notes'))
                note = '第 03:20 讲函数，参数\n复习：列表、字典\n'
                with patch('xueji.actions.NotesDialog') as dialog:
                    dialog.return_value.result = note
                    app.edit_notes()
                    self.assertEqual(dialog.call_args.kwargs['initial'], '已有笔记')
                    self.assertEqual(store.video(vid)['notes'], note)
                    self.assertEqual(store.video(vid)['tags'], ['Python'])
                    self.assertEqual(store.video(vid)['state'], '在学')
                    dialog.return_value.result = None
                    app.edit_notes()
                    self.assertEqual(store.video(vid)['notes'], note)
                    backup = Path(temp) / 'notes.xueji'
                    store.backup(backup)
                    dialog.return_value.result = ''
                    app.edit_notes()
                    self.assertEqual(store.video(vid)['notes'], '')
                    store.restore(backup)
                    app.refresh_all()
                    self.assertEqual(app.notes.get('1.0', 'end-1c'), note)
                    self.assertEqual(store.video(vid)['tags'], ['Python'])
                    # The modal event loop can run a queued search and clear selection.
                    def search_during_dialog(*args, **kwargs):
                        from types import SimpleNamespace
                        app.search_var.set('no match')
                        if app.search_job:
                            app.root.after_cancel(app.search_job)
                        app.run_search()
                        return SimpleNamespace(result='弹窗独立备注')
                    dialog.side_effect = search_during_dialog
                    app.edit_notes()
                    self.assertEqual(store.video(vid)['notes'], '弹窗独立备注')
            finally:
                root.update_idletasks()
                root.destroy()
                store.close()

    def test_multiline_dialog_preserves_text_and_return_does_not_submit(self):
        from xueji.dialogs import NotesDialog
        root = tk.Tk()
        root.withdraw()
        try:
            with patch.object(tk.Toplevel, 'wait_window'):
                dialog = NotesDialog(root, 'lesson', initial='第一行\n第二行，备注')
            self.assertFalse(dialog.bind('<Return>'))
            self.assertTrue(dialog.bind('<Control-s>'))
            dialog.submit()
            self.assertEqual(dialog.result, '第一行\n第二行，备注')
        finally:
            root.destroy()
