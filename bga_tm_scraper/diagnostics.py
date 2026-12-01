"""
Client-side diagnostics for failed games.

Everything lands in a `debug` folder next to the executable (or the repo root when run from
source), so a contributor can zip that one folder and send it:

    debug/client.log        full log of every module, rotating, secrets redacted
    debug/failures.jsonl    one JSON record per failed game: stage, reason, detail, traceback
    debug/pages/            the page that failed (gzipped), newest MAX_PAGES kept

Nothing here may raise: a diagnostics problem must never fail a scrape.
"""

import gzip
import json
import logging
import os
import platform
import re
import sys
import threading
import traceback
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from typing import Any, Dict, Optional

LOG_FILE = "client.log"
FAILURES_FILE = "failures.jsonl"
PAGES_DIR = "pages"
MAX_LOG_BYTES = 5_000_000
LOG_BACKUPS = 3
MAX_FAILURES_BYTES = 2_000_000
MAX_PAGES = 20

logger = logging.getLogger(__name__)

# The registry key travels as ?code=... and requests puts the full URL in its error messages.
_SECRET_PARAM_RE = re.compile(r"""(\b(?:code|api_key|apikey|password)=)[^&\s'"<>]+""", re.IGNORECASE)
# Per-session token in the inline script of a BGA page.
_REQUEST_TOKEN_RE = re.compile(r"""(requestToken\s*:\s*['"])[^'"]*(['"])""")

_lock = threading.Lock()
_configured = False


def redact(text: Any) -> str:
    """Remove the registry key, passwords and BGA session tokens from a piece of text."""
    text = _SECRET_PARAM_RE.sub(r"\1REDACTED", str(text))
    return _REQUEST_TOKEN_RE.sub(r"\1REDACTED\2", text)


def base_dir() -> str:
    """Folder of the executable when frozen, the repo root otherwise."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def debug_dir() -> str:
    path = os.path.join(base_dir(), "debug")
    os.makedirs(path, exist_ok=True)
    return path


def build_version() -> str:
    try:
        from gui.version import BUILD_VERSION
        return str(BUILD_VERSION)
    except Exception:
        return "unknown"


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def setup_logging(source: str = "client") -> Optional[str]:
    """
    Send every module's log (INFO and up, with tracebacks) to debug/client.log.
    Safe to call more than once. Returns the log path, or None if it could not be set up.
    """
    global _configured
    try:
        path = os.path.join(debug_dir(), LOG_FILE)
        if _configured:
            return path

        handler = RotatingFileHandler(path, maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
        handler.setFormatter(_RedactingFormatter(
            "%(asctime)s | %(levelname)-8s | %(threadName)s | %(name)s | %(message)s"
        ))
        root = logging.getLogger()
        root.addHandler(handler)
        if root.level == logging.NOTSET or root.level > logging.INFO:
            root.setLevel(logging.INFO)
        logging.getLogger("selenium").setLevel(logging.WARNING)
        logging.getLogger("urllib3").setLevel(logging.WARNING)
        logging.getLogger("WDM").setLevel(logging.WARNING)

        _install_exception_hooks()
        _configured = True
        logger.info(
            "=== %s start | build=%s | python=%s | %s | frozen=%s | pid=%s ===",
            source, build_version(), platform.python_version(), platform.platform(),
            bool(getattr(sys, "frozen", False)), os.getpid(),
        )
        return path
    except Exception:
        return None


def _install_exception_hooks() -> None:
    """Uncaught exceptions (main thread and worker threads) go to the log instead of vanishing."""
    previous_hook = sys.excepthook

    def log_uncaught(exc_type, exc, tb):
        if not issubclass(exc_type, KeyboardInterrupt):
            logger.critical("Uncaught exception", exc_info=(exc_type, exc, tb))
        previous_hook(exc_type, exc, tb)

    sys.excepthook = log_uncaught

    previous_thread_hook = threading.excepthook

    def log_uncaught_in_thread(args):
        if args.exc_type is not SystemExit:
            logger.critical(
                "Uncaught exception in thread %s", getattr(args.thread, "name", "?"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
        previous_thread_hook(args)

    threading.excepthook = log_uncaught_in_thread


def save_failed_page(table_id: Any, stage: str, html: str) -> Optional[str]:
    """Keep the page a game failed on (gzipped, session token removed). Returns the file path."""
    try:
        if not html:
            return None
        pages = os.path.join(debug_dir(), PAGES_DIR)
        os.makedirs(pages, exist_ok=True)
        path = os.path.join(pages, f"{stage}_{table_id}.html.gz")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            f.write(redact(html))

        files = sorted(
            (os.path.join(pages, name) for name in os.listdir(pages) if name.endswith(".html.gz")),
            key=os.path.getmtime,
        )
        for old in files[:-MAX_PAGES]:
            try:
                os.remove(old)
            except OSError:
                pass
        return path
    except Exception:
        return None


def record_failure(table_id: Any, stage: str, reason: str, detail: Any = "",
                   exc: Optional[BaseException] = None, page_html: Optional[str] = None,
                   **context: Any) -> str:
    """
    Record why a game failed and return a one-line description for the user.

    stage:   where it failed: "scrape", "parse" or "upload"
    reason:  short machine-readable code, e.g. "auth_failed", "parse_error", "http_400"
    detail:  free text: the error message, the registry's response body, ...
    exc:     the exception, if there was one (its traceback is stored)
    page_html: the page that could not be scraped or parsed (stored under debug/pages)
    context: anything that identifies the game (player_perspective, version_id, game_mode, ...)
    """
    detail = redact(detail)[:2000] if detail else ""
    summary = f"{stage}: {reason}" + (f" - {detail[:200]}" if detail else "")
    try:
        entry: Dict[str, Any] = {
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "build": build_version(),
            "table_id": str(table_id),
            "stage": stage,
            "reason": reason,
            "detail": detail,
        }
        entry.update({k: v for k, v in context.items() if v is not None})
        if exc is not None:
            trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            entry["traceback"] = redact(trace)[-6000:]
        if page_html:
            page_file = save_failed_page(table_id, stage, page_html)
            if page_file:
                entry["page_file"] = os.path.relpath(page_file, debug_dir())

        path = os.path.join(debug_dir(), FAILURES_FILE)
        with _lock:
            try:
                if os.path.getsize(path) > MAX_FAILURES_BYTES:
                    os.replace(path, path + ".1")
            except OSError:
                pass
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

        logger.error("Game %s failed | %s", table_id, summary, exc_info=exc)
    except Exception:
        pass
    return summary
