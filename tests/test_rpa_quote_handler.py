"""Quote-target matching for the WeChat quote-reply RPA."""

import logging
import unittest
from types import SimpleNamespace

from PIL import Image

from wechat_ai_bot.rpa.action_handlers.send_text_message_handler import (
    SendTextMessageHandler,
    _quote_probes,
    _target_matches,
)


class QuoteTargetTests(unittest.TestCase):
    def test_probes_strip_the_mention_chip(self):
        self.assertEqual(
            _quote_probes("@Nemu\u2005你去闲鱼看看"),
            ["Nemu你去闲鱼看看", "你去闲鱼看看"],
        )
        self.assertEqual(_quote_probes("普通消息"), ["普通消息"])

    def test_split_bubble_prefix_still_matches(self):
        # Real OCR: one wide bubble split into two overlapping boxes, the left
        # box truncated before the end of the message.
        target = "Nemu你去闲鱼看看最近有什么好玩的电子垃圾可以捡"
        left = "Nemu你去闲鱼看看最近有什么好玩的电"
        right = "因鱼看看最近有什么好玩的电子垃圾可以捡"
        self.assertTrue(_target_matches(target, left))
        self.assertFalse(_target_matches(target, right))

    def test_short_target_matches_exactly(self):
        self.assertTrue(_target_matches("一般", "一般"))
        self.assertFalse(_target_matches("一般", "一般般吧"))

    def test_find_bubble_accepts_split_detections(self):
        handler = object.__new__(SendTextMessageHandler)
        handler.logger = logging.getLogger("test")
        shot = Image.new("RGB", (707, 1599), "white")
        boxes = [
            {"label": "text", "confidence": 0.9, "pixel_bbox": [68, 267, 347, 303]},
            {"label": "text", "confidence": 0.7, "pixel_bbox": [181, 267, 444, 303]},
        ]
        texts = iter([
            "@Nemu你去闲鱼看看最近有什么好玩的电",
            "因鱼看看最近有什么好玩的电子垃圾可以捡",
        ])
        handler.image_processor = SimpleNamespace(
            take_screenshot=lambda region=None: shot,
            detect_objects=lambda image: boxes,
        )
        handler.ocr_processor = SimpleNamespace(
            process_image=lambda image: [{"label": next(texts)}],
        )
        box = handler._find_quote_bubble(
            (0, 0, 707, 1599), "@Nemu\u2005你去闲鱼看看最近有什么好玩的电子垃圾可以捡",
        )
        self.assertEqual(box, [68, 267, 347, 303])

    def test_find_bubble_returns_none_when_nothing_matches(self):
        handler = object.__new__(SendTextMessageHandler)
        handler.logger = logging.getLogger("test")
        shot = Image.new("RGB", (707, 1599), "white")
        handler.image_processor = SimpleNamespace(
            take_screenshot=lambda region=None: shot,
            detect_objects=lambda image: [
                {"label": "text", "confidence": 0.9, "pixel_bbox": [68, 267, 347, 303]},
            ],
        )
        handler.ocr_processor = SimpleNamespace(
            process_image=lambda image: [{"label": "完全无关的一句话"}],
        )
        self.assertIsNone(handler._find_quote_bubble((0, 0, 707, 1599), "另一条消息"))


if __name__ == "__main__":
    unittest.main()
