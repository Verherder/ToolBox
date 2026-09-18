import shutil
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from syncFiles import (
    clean_directory,
    get_filenames_without_extension,
    get_files_to_clean,
)


class SyncFilesTest(unittest.TestCase):
    def test_collects_filenames_from_subdirectories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "nested").mkdir()
            (root / "top.txt").touch()
            (root / "nested" / "child.jpg").touch()

            self.assertEqual(
                get_filenames_without_extension(root),
                {"top", "child"},
            )

    def test_keeps_same_filename_at_different_directory_levels(self):
        with tempfile.TemporaryDirectory() as dir1, tempfile.TemporaryDirectory() as dir2:
            reference = Path(dir1)
            target = Path(dir2)
            (reference / "nested").mkdir()
            (target / "nested").mkdir()
            (reference / "nested" / "shared.jpg").touch()
            (target / "shared.mov").touch()
            (target / "nested" / "remove.mov").touch()

            backup_dir = clean_directory(reference, target)

            self.assertTrue((target / "shared.mov").exists())
            self.assertFalse((target / "nested" / "remove.mov").exists())
            self.assertIsNotNone(backup_dir)
            backup = Path(backup_dir)
            self.assertTrue((backup / "nested" / "remove.mov").exists())
            shutil.rmtree(backup)

    def test_keeps_nested_target_when_reference_is_at_root(self):
        with tempfile.TemporaryDirectory() as dir1, tempfile.TemporaryDirectory() as dir2:
            reference = Path(dir1)
            target = Path(dir2)
            (target / "nested").mkdir()
            (reference / "shared.jpg").touch()
            (target / "nested" / "shared.mov").touch()

            backup_dir = clean_directory(reference, target)

            self.assertTrue((target / "nested" / "shared.mov").exists())
            self.assertIsNone(backup_dir)

    def test_nested_reference_file_is_never_selected_for_cleaning(self):
        with tempfile.TemporaryDirectory() as dir1, tempfile.TemporaryDirectory() as dir2:
            reference = Path(dir1)
            target = Path(dir2)
            (reference / "person" / "album").mkdir(parents=True)
            (reference / "person" / "album" / "DSC09630.JPG").touch()
            (target / "DSC09630.ARW").touch()

            self.assertEqual(get_files_to_clean(reference, target), [])


if __name__ == "__main__":
    unittest.main()
