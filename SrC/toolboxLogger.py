"""ToolBox 的共享文件日志工具。"""

from __future__ import annotations

import logging
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOG_FILE = PROJECT_ROOT / "logs" / "toolbox.log"
_LOGGER_NAME = "toolbox"
_LOCK = threading.Lock()


def _configure_logger() -> logging.Logger:
    logger = logging.getLogger(_LOGGER_NAME)
    with _LOCK:
        if logger.handlers:
            return logger
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            LOG_FILE,
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        ))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def get_logger(module_name: str) -> logging.Logger:
    """返回写入 ToolBox 轮转日志文件的模块日志器。"""
    _configure_logger()
    return logging.getLogger(f"{_LOGGER_NAME}.{module_name}")


def log_stream_output(text: str) -> None:
    """将 SSE 中原有的 print 输出同步归档到文件日志。"""
    logger = get_logger("stream")
    for line in text.splitlines():
        if line.strip():
            logger.info(line.rstrip())
