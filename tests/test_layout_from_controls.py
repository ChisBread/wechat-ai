from unittest.mock import Mock

import pytest
from PIL import Image

from wechat_ai_bot.rpa.accessibility import AccessibilityReader
from wechat_ai_bot.rpa.xfce_window_manager import XFCEWindowManager

MESSAGES = {"label": "消息", "pixel_bbox": [301, 81, 1005, 1679]}


@pytest.fixture
def manager(monkeypatch):
    result = XFCEWindowManager(Mock(), Mock(), {})
    result.size_config.width, result.size_config.height = 1008, 1820
    result.accessibility = Mock(spec=AccessibilityReader)
    result.image_processor.take_screenshot.return_value = Image.new("RGB", (1008, 1820), "white")
    monkeypatch.setattr(result, "_save_layout_debug", Mock())
    return result


def test_the_layout_follows_the_message_list(manager):
    manager.accessibility.labels.return_value = [MESSAGES]
    assert manager._init_window_part_size()
    assert (manager.MSG_TOP_X, manager.MSG_TOP_Y, manager.MSG_HEIGHT) == (301, 81, 1598)


@pytest.mark.parametrize("labels", [
    [],
    [{"label": "消息", "pixel_bbox": [400, 900, 440, 920]}],  # only a word in the chat
])
def test_without_the_list_the_screenshot_decides(manager, labels):
    manager.accessibility.labels.return_value = labels
    assert not manager._init_window_part_size()  # a blank picture has no boundaries
