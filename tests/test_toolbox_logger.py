import sys
import unittest
import uuid
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from toolboxLogger import LOG_FILE, get_logger


class ToolboxLoggerTest(unittest.TestCase):
    def test_writes_messages_to_project_log_file(self):
        marker = f"logger-test-{uuid.uuid4()}"
        logger = get_logger("test")
        logger.info(marker)
        for handler in get_logger("root").handlers:
            handler.flush()

        self.assertIn(marker, LOG_FILE.read_text(encoding="utf-8"))

