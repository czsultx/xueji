import ctypes
from pathlib import Path
import tempfile
import unittest

import main


class InstanceTests(unittest.TestCase):
    def test_catalog_key_uses_filesystem_identity(self):
        key = getattr(main, 'catalog_key', None)
        self.assertTrue(callable(key), '单实例锁需要基于真实文件身份')
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as temp:
            directory = Path(temp) / 'catalog directory'
            directory.mkdir()
            short = ctypes.create_unicode_buffer(32768)
            long = ctypes.create_unicode_buffer(32768)
            kernel = ctypes.windll.kernel32
            self.assertTrue(kernel.GetShortPathNameW(str(directory), short, len(short)))
            self.assertTrue(kernel.GetLongPathNameW(str(directory), long, len(long)))
            self.assertTrue(Path(short.value).samefile(long.value))
            self.assertEqual(key(Path(short.value)), key(Path(long.value)))
