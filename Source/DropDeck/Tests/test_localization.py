"""Validate every KeyboardShortcuts table with the same converter as the Mac build."""
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path


class LocalizationTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', "requires macOS plutil")
    def test_localized_shortcut_tables(self):
        folder = Path(__file__).resolve().parents[2] / "Vendor/keyboardshortcuts/Sources/KeyboardShortcuts/Localization"
        files = sorted(folder.glob("*.lproj/Localizable.strings"))
        self.assertIn(folder / "ar.lproj/Localizable.strings", files)
        for table in files:
            with self.subTest(locale=table.parent.name):
                raw = subprocess.check_output(["/usr/bin/plutil", "-convert", "binary1", "-o", "-", table])
                self.assertTrue(plistlib.loads(raw)["record_shortcut"])
