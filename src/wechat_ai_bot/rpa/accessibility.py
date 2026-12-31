"""Labels from WeChat's accessibility tree, in the shape of OCR results.

Exact text and position without a screenshot. Callers keep their own matching
rules and fall back to OCR whenever this has no answer.
"""
from __future__ import annotations

import json
import logging
import os
import select
import subprocess
import sys
import time
from pathlib import Path
from threading import Lock
from typing import Optional

WORKER = Path(__file__).with_name("accessibility_worker.py")


def label_sources(window_manager, ocr_processor, shot, region, *, popup: bool = False):
    """Label lists to try in order: the controls themselves, then OCR of the screenshot."""
    reader = getattr(window_manager, "accessibility", None)
    if isinstance(reader, AccessibilityReader):
        items = reader.labels(region, popup=popup)
        if items:
            yield items
    yield ocr_processor.process_image(image=shot)


def _wechat_user() -> Optional[int]:
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if (proc / "comm").read_text().strip() == "wechat":
                return proc.stat().st_uid
        except OSError:
            continue
    return None


class AccessibilityReader:
    def __init__(self, enabled: bool = True, *, timeout: float = 3.0, retry_after: float = 30.0):
        self.enabled = enabled
        self.timeout = timeout
        self.retry_after = retry_after
        self.logger = logging.getLogger(self.__class__.__name__)
        self._lock = Lock()
        self._process: Optional[subprocess.Popen] = None
        self._quiet_until = 0.0

    def _start(self) -> subprocess.Popen:
        user = _wechat_user()
        if user is None:
            raise RuntimeError("wechat_not_running")
        options = {}
        if os.geteuid() == 0 and user != 0:
            options = {"user": user, "group": user, "extra_groups": []}
        environ = {key: os.environ[key] for key in ("PATH", "DISPLAY", "LANG") if key in os.environ}
        return subprocess.Popen(
            [sys.executable, "-I", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=environ, cwd="/", **options)

    def _ask(self) -> list:
        if self._process is None or self._process.poll() is not None:
            self.close()
            self._process = self._start()
        self._process.stdin.write(b"\n")
        self._process.stdin.flush()
        data, deadline = b"", time.monotonic() + self.timeout
        output = self._process.stdout.fileno()
        while not data.endswith(b"\n"):
            ready, _, _ = select.select([output], [], [], max(0.0, deadline - time.monotonic()))
            part = os.read(output, 1 << 16) if ready else b""
            if not part:
                raise RuntimeError("worker_timeout" if not ready else "worker_stopped")
            data += part
        answer = json.loads(data)
        if "error" in answer:
            raise RuntimeError(answer["error"])
        return answer["labels"]

    def labels(self, region, *, popup: bool = False) -> list[dict]:
        """Named controls whose centre lies in region [x, y, width, height]. Empty when unavailable."""
        return self.read(region, popup=popup) or []

    def read(self, region, *, popup: bool = False) -> Optional[list[dict]]:
        """As labels(), but None when the controls cannot be read at all.

        popup: only controls outside the main window. Chat text covered by a menu
        still counts as showing there, although a screenshot would not contain it.
        """
        if not self.enabled:
            return None
        with self._lock:
            if time.monotonic() < self._quiet_until:
                return None
            try:
                found = self._ask()
            except Exception as exc:
                # Without this pause every action would wait for the same failure.
                self._quiet_until = time.monotonic() + self.retry_after
                self.logger.info("Accessibility labels unavailable (%s); using OCR", exc)
                self.close()
                return None
        left, top, width, height = map(int, region)
        items, taken = [], set()
        for text, x, y, w, h, in_popup in found:
            if popup and not in_popup:
                continue
            if not (left <= x + w / 2 < left + width and top <= y + h / 2 < top + height):
                continue
            # A button and the text inside it carry the same name.
            if any(name == text and bx <= x + w / 2 < bx + bw and by <= y + h / 2 < by + bh
                   for name, bx, by, bw, bh in taken):
                continue
            taken.add((text, x, y, w, h))
            items.append({
                "label": text, "confidence": 1.0, "source": "accessibility",
                "pixel_bbox": [max(0, x - left), max(0, y - top),
                               min(width, x + w - left), min(height, y + h - top)],
            })
        return items

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        process.wait()
        process.stdin.close()
        process.stdout.close()
