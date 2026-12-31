import sys
import textwrap
import time
from unittest.mock import Mock

import pytest
from PIL import Image

from wechat_ai_bot.rpa import accessibility
from wechat_ai_bot.rpa import accessibility_worker as worker
from wechat_ai_bot.rpa.accessibility import AccessibilityReader, label_sources
from wechat_ai_bot.rpa.action_handlers import send_text_message_handler as text_handler


class FakeBus:
    """nodes: path -> (showing, name, extents, children)"""

    def __init__(self, nodes):
        self.nodes, self.asked, self.largest = nodes, [], 0

    def ask(self, questions):
        self.largest = max(self.largest, len(questions))
        return [self.answer(*question) for question in questions]

    def answer(self, node, interface, method, signature, body):
        showing, name, extents, children = self.nodes[node[1]]
        self.asked.append((node[1], method))
        return {
            "GetState": ([worker.STATE_SHOWING if showing else 0, 0],),
            "GetChildren": ([(":1", child) for child in children],),
            "Get": (("s", name),),
            "GetExtents": (extents,),
        }[method]


def test_only_controls_on_screen_are_listed_and_popups_are_marked():
    bus = FakeBus({
        "app": (True, "wechat", (0, 0, 0, 0), ["main", "menu"]),
        "main": (True, "微信", (0, 0, 1000, 900), ["hidden", "bubble"]),
        "hidden": (False, "取消", (0, 0, 0, 0), ["below"]),
        "below": (True, "切换账号", (1, 1, 5, 5), []),
        "bubble": (True, "引用", (400, 300, 40, 20), []),
        "menu": (True, "", (380, 250, 120, 200), ["quote"]),
        "quote": (True, "引用", (390, 290, 100, 30), []),
    })
    assert worker.visible_labels(bus, (":1", "app")) == [
        ["微信", 0, 0, 1000, 900, False], ["引用", 400, 300, 40, 20, False], ["引用", 390, 290, 100, 30, True]]
    # WeChat 4.1.13 exits on Properties.GetAll.
    assert {method for _node, method in bus.asked} == {"GetState", "GetChildren", "Get", "GetExtents"}


def test_wide_trees_are_asked_in_batches_and_huge_ones_refused():
    def tree(count):
        nodes = {str(i): (True, str(i), (0, i, 5, 1), []) for i in range(count)}
        return FakeBus({"app": (True, "", (0, 0, 0, 0), ["w"]), "w": (True, "", (0, 0, 9, 9), list(nodes)), **nodes})

    bus = tree(1000)
    assert len(worker.visible_labels(bus, (":1", "app"))) == 1000
    assert bus.largest == worker.BATCH
    with pytest.raises(worker.Unavailable):
        worker.visible_labels(tree(worker.MAX_NODES + 1), (":1", "app"))


def test_wechat_may_join_the_bus_a_moment_later(monkeypatch):
    answers = iter([([],), ([(":7", "x"), (":8", "app")],), (11,), (22,)])
    bus = Mock(one=Mock(side_effect=lambda *_args: next(answers)))
    assert worker.application(bus, 22) == (":8", "app")
    monkeypatch.setattr(worker, "JOIN_SECONDS", 0.05)
    with pytest.raises(worker.Unavailable):
        worker.application(Mock(one=Mock(return_value=([],))), 22)


def reader_with(monkeypatch, tmp_path, body, **options):
    script = tmp_path / "worker.py"
    script.write_text("import sys, json, time\nfor _ in sys.stdin:\n" + textwrap.indent(textwrap.dedent(body), "    "))
    monkeypatch.setattr(accessibility, "WORKER", script)
    monkeypatch.setattr(accessibility, "_wechat_user", lambda: accessibility.os.geteuid())
    return AccessibilityReader(**options)


def test_labels_are_relative_to_the_region_and_a_button_is_listed_once(monkeypatch, tmp_path):
    reader = reader_with(monkeypatch, tmp_path, """
        print(json.dumps({"labels": [["发送", 900, 800, 60, 30, False], ["发送", 910, 805, 40, 20, False],
                                     ["引用", 100, 100, 60, 30, True], ["外面", 0, 0, 10, 10, False]]}), flush=True)
    """)
    try:
        assert reader.labels([80, 80, 1000, 800]) == [
            {"label": "发送", "confidence": 1.0, "source": "accessibility", "pixel_bbox": [820, 720, 880, 750]},
            {"label": "引用", "confidence": 1.0, "source": "accessibility", "pixel_bbox": [20, 20, 80, 50]}]
        assert [item["label"] for item in reader.labels([80, 80, 1000, 800], popup=True)] == ["引用"]
    finally:
        reader.close()


@pytest.mark.parametrize("body", [
    "time.sleep(30)", "sys.exit()", "print('nonsense', flush=True)", """print('{"error": "no_accessibility_bus"}', flush=True)""",
])
def test_a_broken_worker_costs_one_wait_and_leaves_no_process(monkeypatch, tmp_path, body):
    reader = reader_with(monkeypatch, tmp_path, body, timeout=0.5)
    started = time.monotonic()
    assert reader.labels([0, 0, 10, 10]) == []
    assert reader._process is None
    for _ in range(20):
        assert reader.labels([0, 0, 10, 10]) == []
    assert time.monotonic() - started < 3


def test_disabled_reader_starts_nothing(monkeypatch):
    monkeypatch.setattr(accessibility, "_wechat_user", Mock(side_effect=AssertionError))
    assert AccessibilityReader(False).labels([0, 0, 10, 10]) == []


def item(label, box):
    return {"label": label, "pixel_bbox": box, "confidence": 1.0}


MENU = [item("收藏", [10, 10, 60, 30]), item("引用", [10, 40, 60, 60]), item("删除", [10, 70, 60, 90])]


@pytest.mark.parametrize("controls, ocr, used_ocr", [
    (MENU, [], False),
    ([], MENU, True),
    ([item("别的", [0, 0, 9, 9])], MENU, True),
])
def test_quote_menu_prefers_controls_and_falls_back_to_ocr(monkeypatch, controls, ocr, used_ocr):
    reader = AccessibilityReader()
    reader.labels = Mock(return_value=controls)
    mouse = Mock(position=Mock(return_value=(500, 500)), size=Mock(return_value=Mock(width=1920, height=1080)))
    monkeypatch.setattr(text_handler, "mouse", mouse)
    handler = object.__new__(text_handler.SendTextMessageHandler)
    handler.logger, handler.window_manager = Mock(), Mock(accessibility=reader)
    handler.image_processor = Mock(take_screenshot=Mock(return_value=Image.new("RGB", (520, 840))))
    handler.ocr_processor = Mock(process_image=Mock(return_value=ocr))
    assert handler._click_quote_menu()
    mouse.click.assert_called_once_with(300 + 35, 80 + 50)
    assert reader.labels.call_args.kwargs == {"popup": True}
    assert handler.ocr_processor.process_image.called is used_ocr


def test_window_managers_without_the_reader_use_ocr_only():
    ocr = Mock(process_image=Mock(return_value=MENU))
    assert list(label_sources(Mock(), ocr, None, [0, 0, 1, 1])) == [MENU]
