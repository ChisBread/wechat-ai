from unittest.mock import Mock

import pytest

from wechat_ai_bot.rpa import xfce_window_manager as module
from wechat_ai_bot.rpa.accessibility import AccessibilityReader
from wechat_ai_bot.rpa.xfce_window_manager import XFCEWindowManager


def row(label, y, x=73, height=34):
    return {"label": label, "pixel_bbox": [x, y, x + 320, y + height]}


MESSAGES = {"label": "消息", "pixel_bbox": [301, 81, 1005, 1679]}
HEADER = [
    {"label": "搜索", "pixel_bbox": [99, 46, 247, 68]},
    {"label": "整个聊天区", "pixel_bbox": [301, 1, 1005, 1819]},
    {"label": "聊天记录", "pixel_bbox": [939, 42, 965, 70]},
]


class Screen:
    """What the controls say. A click opens the chat of the result below it."""

    def __init__(self, monkeypatch, title="旧聊天", results=(), opens=None):
        self.title, self.results, self.keys, self.clicks, self.opens = title, list(results), [], [], opens
        manager = self.manager = XFCEWindowManager(Mock(), Mock(), {"action_delay": 0, "switch_contact_delay": 0})
        manager.MSG_TOP_X, manager.MSG_TOP_Y = 357, 81  # as misread from a screenshot
        manager.accessibility = Mock(spec=AccessibilityReader)
        manager.accessibility.read.side_effect = lambda region: (
            None if self.title is None else [MESSAGES, *HEADER, *([row(self.title, 46, 317)] if self.title else [])])
        manager.accessibility.labels.side_effect = lambda region, popup: self.results
        monkeypatch.setattr(module, "set_clipboard_text", Mock(return_value=True))
        monkeypatch.setattr(module, "_xdotool", lambda *args: self.keys.append(args[-1]))
        monkeypatch.setattr(module.pyautogui, "click", self.click)
        clock = iter(range(10**6))
        monkeypatch.setattr(module, "time", Mock(monotonic=lambda: next(clock) / 10, sleep=Mock(), time=Mock(return_value=1)))

    def click(self, x, y):
        self.clicks.append((x, y))
        if self.opens is not None:
            self.title = self.opens


WEB_FIRST = [row("搜索网络结果", 72), row("好友群", 104), row("好友群大全", 138),
             row("群聊", 240), row("好友群\n包含: 某人", 272), row("聊天记录", 340), row("好友群", 372)]


def test_the_chat_is_clicked_even_when_web_results_come_first(monkeypatch):
    screen = Screen(monkeypatch, results=WEB_FIRST, opens="好友群(12)")
    assert screen.manager.switch_session("好友群")
    assert screen.clicks == [(233, 289)]
    assert "Return" not in screen.keys


def test_an_open_chat_needs_no_search(monkeypatch):
    screen = Screen(monkeypatch, title="好友群（12）")
    assert screen.manager.switch_session("好友群")
    assert screen.keys == screen.clicks == []


@pytest.mark.parametrize("results, opens", [
    (WEB_FIRST[:3], None),  # only on the web
    ([row("联系人", 72), row("好友群", 104), row("好友群", 168)], None),  # two of them
    ([row("新的分类", 72), row("好友群", 104)], None),
    (WEB_FIRST, "别的群"),  # something else opened
    (WEB_FIRST, None),  # nothing opened
])
def test_no_chat_is_reported_open_unless_its_title_shows(monkeypatch, results, opens):
    screen = Screen(monkeypatch, results=results, opens=opens)
    assert not screen.manager.switch_session("好友群")
    assert screen.manager.current_session_name == ""


def test_without_controls_the_old_way_is_used(monkeypatch):
    screen = Screen(monkeypatch, title=None)
    assert screen.manager.switch_session("好友群")
    assert screen.keys == ["ctrl+f", "ctrl+v", "Return"]


def test_only_a_member_count_may_differ():
    same = XFCEWindowManager._same_chat
    assert same("群 (3)", "群") and same("群(3)", "群(3)")
    assert not same("群2", "群") and not same("", "群")


def test_no_open_chat_has_no_title(monkeypatch):
    screen = Screen(monkeypatch)
    screen.manager.accessibility.read.side_effect = lambda region: [HEADER[0]]
    assert screen.manager.shown_chat() == ""
