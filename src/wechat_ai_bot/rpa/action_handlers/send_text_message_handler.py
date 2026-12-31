"""Send text through visual RPA, optionally quoting the message being answered."""

import re
import time
from dataclasses import dataclass, field
from typing import Optional

from Levenshtein import ratio

import wechat_ai_bot.utils.mouse as mouse
from wechat_ai_bot.rpa.accessibility import label_sources
from wechat_ai_bot.rpa.action_handlers.base_handler import (
    BaseActionHandler,
    RPAAction,
    RPAActionType,
)

# The WeChat context menu labels we rely on. The menu opens above or below the
# pointer depending on the screen edge, so OCR must see the whole popup.
QUOTE_MENU_ITEM = "引用"
QUOTE_MENU_TOP_ANCHORS = ("收藏", "多选", "提醒")
QUOTE_MENU_BOTTOM_ANCHOR = "删除"
QUOTE_MENU_ANY_ANCHOR = ("收藏", "多选", "删除", "转发", "复制")
QUOTE_TARGET_MAX_CHARS = 40
# WeChat renders an @ as a chip, and its OCR can drop it; keep the reply text
# after it as an alternative quote probe.
_MENTION_PREFIX = re.compile(r"@[^\u2005\u00a0\u200b\u200c\u200d\n\r]{1,64}[\u2005\u00a0\u200b\u200c\u200d]")


def _comparable(text: str) -> str:
    """Text used for OCR matching: ignore whitespace, @ chips and separators."""
    return re.sub(r"[\s@\u2005\u00a0\u200b\u200c\u200d]+", "", str(text or ""))


def _quote_probes(text: str) -> list[str]:
    """Comparable quote targets, with and without a leading @ chip."""
    raw = str(text or "")
    probes = [_comparable(raw)[:QUOTE_TARGET_MAX_CHARS]]
    match = _MENTION_PREFIX.search(raw)
    if match:
        without_mention = _comparable(raw[match.end():])[:QUOTE_TARGET_MAX_CHARS]
        if len(without_mention) >= 4:
            probes.append(without_mention)
    return list(dict.fromkeys(probe for probe in probes if probe))


def _target_matches(probe: str, candidate: str) -> bool:
    """Whether one OCR box plausibly shows the quote target.

    YOLO can split one wide bubble into overlapping boxes, so a box holding a
    substantial prefix of the target still identifies that bubble.
    """
    if not probe or not candidate:
        return False
    if len(probe) >= 4 and probe in candidate:
        return True
    if len(candidate) >= 10 and candidate in probe:
        return True
    limit = max(len(probe), len(candidate))
    return ratio(probe, candidate[:limit]) >= 0.85


@dataclass
class SendTextMessageAction(RPAAction):
    """Send a text message to a contact or room by visible name."""

    content: str = field(default="")
    target: str = field(default="")
    is_chatroom: bool = field(default=False)
    at_user_name: Optional[str] = field(default=None)
    # Text of the message to quote before sending (located on screen, RPA only).
    quote_message: Optional[str] = field(default=None)
    random_at_quote: bool = field(default=False)

    def __post_init__(self):
        self.action_type = RPAActionType.SEND_TEXT_MESSAGE
        self.is_send_message = True


class SendTextMessageHandler(BaseActionHandler):
    """Handler for text-message sending via visual RPA."""

    def execute(self, action: SendTextMessageAction) -> bool:
        try:
            if not action.target:
                self.logger.error("SendTextMessageAction target is empty")
                return False
            if not self.window_manager.switch_session(action.target):
                action.execution_result["send_attempted"] = False  # nothing was typed yet
                return False
            quoted = False
            if action.quote_message:
                quoted = self._quote_message(action.quote_message)
                action.execution_result.update(quote_requested=True, quoted=quoted)
            if action.at_user_name:
                # Quote and mention are alternative anchors; callers send one.
                if not self.controller.message_sender.mention_user(action.at_user_name):
                    self.logger.error(
                        "Failed to mention user before sending text: %s",
                        action.at_user_name,
                    )
                    return False
                time.sleep(self.window_manager.action_delay)
            # A quote reference is part of the draft, not of the editable text,
            # so the reply must append to it instead of clearing the input.
            keep_draft = quoted or action.at_user_name is not None
            return self.controller.message_sender.send_message(
                action.content,
                clear_input_box=not keep_draft,
                activate_input_box=not keep_draft,
                expect_text_only=quoted,
            )
        finally:
            self._cleanup()

    def _quote_message(self, text: str) -> bool:
        """Right-click the newest bubble showing `text` and choose 引用."""
        region = self.window_manager.get_message_region()
        if not region or region[2] <= 0 or region[3] <= 0:
            return False
        # Leftover draft text would end up combined with the quoted reply.
        self.controller.message_sender.clear_input_box()
        box = self._find_quote_bubble(region, text)
        if box is None:
            self.logger.info("Quote target is not visible; sending without a quote")
            return False
        left, top = region[0], region[1]
        center_x = left + int((box[0] + box[2]) / 2)
        center_y = top + int((box[1] + box[3]) / 2)
        mouse.moveTo(center_x, center_y)
        mouse.click(center_x, center_y, button="right")
        time.sleep(0.4)
        if not self._click_quote_menu():
            self.logger.info("Quote menu item not found; sending without a quote")
            # Closes the context menu without sending or hiding the client.
            self.window_manager.activate_input_box()
            return False
        time.sleep(0.4)
        return True

    def _find_quote_bubble(self, region, text):
        """Newest visible incoming bubble whose text matches the quote target."""
        probes = _quote_probes(text)
        if not probes:
            return None
        shot = self.image_processor.take_screenshot(region=region)
        if shot is None:
            return None
        detections = self.image_processor.detect_objects(shot)
        boxes = [
            item for item in detections
            if item.get("label") in ("text", "quote")
            and item.get("confidence", 0) >= 0.55
        ]
        if not boxes:
            return None
        boxes.sort(key=lambda item: item["pixel_bbox"][1], reverse=True)
        matches = []
        candidates = []
        for item in boxes[:12]:
            box = item["pixel_bbox"]
            candidate = _comparable(self._bubble_text(shot, box))
            if not candidate:
                continue
            candidates.append(candidate)
            if any(_target_matches(probe, candidate) for probe in probes):
                matches.append(box)
        if not matches:
            self.logger.info(
                "Quote target %r did not match visible bubbles: %r",
                probes[0], [candidate[:40] for candidate in candidates[:6]],
            )
            return None
        # Incoming messages sit left of the middle; the trigger is their newest line.
        incoming = [box for box in matches if box[0] < shot.width * 0.6]
        return max(incoming or matches, key=lambda box: box[1])

    def _bubble_text(self, shot, box):
        width, height = shot.size
        x1, y1, x2, y2 = [int(round(value)) for value in box]
        pad_x, pad_y = 6, 4
        crop = shot.crop((
            max(0, x1 - pad_x), max(0, y1 - pad_y),
            min(width, x2 + pad_x), min(height, y2 + pad_y),
        ))
        if crop.width <= 0 or crop.height <= 0:
            return ""
        items = self.ocr_processor.process_image(image=crop)
        return " ".join(str(item.get("label", "")).strip() for item in items).strip()

    def _click_quote_menu(self) -> bool:
        """OCR the popup opened at the pointer and click its 引用 item."""
        x, y = mouse.position()
        screen = mouse.size()
        left, top = max(0, int(x) - 200), max(0, int(y) - 420)
        width = min(520, screen.width - left)
        height = min(840, screen.height - top)
        shot = self.image_processor.take_screenshot(region=[left, top, width, height])
        if shot is None:
            return False
        region = [left, top, width, height]
        return any(
            self._click_quote_item(items, left, top, shot.height)
            for items in label_sources(self.window_manager, self.ocr_processor, shot, region, popup=True)
        )

    def _click_quote_item(self, items, left: int, top: int, height: int) -> bool:
        entries = []
        for item in items:
            label = self._menu_label(item)
            box = item.get("pixel_bbox")
            if label and box:
                entries.append((label, [int(round(value)) for value in box]))
        if not entries:
            return False
        if not any(self._label_matches(label, anchor)
                   for label, _box in entries for anchor in QUOTE_MENU_ANY_ANCHOR):
            self.logger.warning("Quote menu not identified; OCR labels=%r",
                                [label for label, _box in entries[:20]])
            return False
        # 引用 sits below 收藏/多选/提醒 and above 删除; that band also keeps a
        # chat bubble containing the word 引用 further away out of the match.
        top_edge = max(
            (box[3] for label, box in entries
             if any(self._label_matches(label, anchor) for anchor in QUOTE_MENU_TOP_ANCHORS)),
            default=0,
        )
        bottom_edge = min(
            (box[1] for label, box in entries
             if self._label_matches(label, QUOTE_MENU_BOTTOM_ANCHOR)),
            default=height,
        )
        candidates = [
            box for label, box in entries
            if self._label_matches(label, QUOTE_MENU_ITEM)
            and top_edge <= box[1] <= bottom_edge
        ]
        if not candidates:
            return False
        box = candidates[-1]
        mouse.click(left + int((box[0] + box[2]) / 2), top + int((box[1] + box[3]) / 2))
        return True

    @staticmethod
    def _menu_label(item) -> str:
        # OCR can merge the menu icon with its text, e.g. 图引用.
        return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", str(item.get("label", "")))

    @staticmethod
    def _label_matches(label: str, expected: str) -> bool:
        return label.endswith(expected) and len(label) <= len(expected) + 2
