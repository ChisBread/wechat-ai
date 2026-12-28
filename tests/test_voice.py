import base64
import io
import json
import logging
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call
import wave

import pytest
from PIL import Image

from tests.test_debug_routes import DummyConfig, DummyMcpBot
from tests.test_send_verification import controller_for, db, prepared, row
from wechat_ai_bot.mcp.app import AppContext, create_app
from wechat_ai_bot.mcp.dispatchers import QueueCommandDispatcher
from wechat_ai_bot.models import UserInfo
from wechat_ai_bot.rpa.action_handlers import SendVoiceAction, SendVoiceHandler
from wechat_ai_bot.rpa.action_handlers.send_voice_handler import VoiceControls
from wechat_ai_bot.rpa.send_verifier import SendVerificationError
from wechat_ai_bot.rpa.voice_audio import prepare_voice, PulseVoiceSource, MAX_AUDIO_BYTES
from wechat_ai_bot.services.core.rpa_service import RPAService
from wechat_ai_bot.weixin.message_classes import MessageType


def wav_bytes(seconds=2):
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(48000)
        stream.writeframes(b"\x00\x01" * int(seconds * 48000))
    return output.getvalue()


@pytest.mark.parametrize("seconds", [0.1, 0.99, 55.01, 60])
def test_audio_duration_rejected_without_truncation(tmp_path, seconds):
    with pytest.raises(ValueError, match="between 1 and 55"):
        prepare_voice(tmp_path, audio_base64=base64.b64encode(wav_bytes(seconds)).decode())


@pytest.mark.parametrize("seconds", [1, 55])
def test_audio_duration_boundaries(tmp_path, seconds):
    path, metadata = prepare_voice(tmp_path, audio_base64=base64.b64encode(wav_bytes(seconds)).decode())
    assert path.is_file()
    assert metadata["duration_seconds"] == seconds


@pytest.mark.parametrize("kwargs", [{}, {"audio_base64": "@@"}, {"audio_base64": "data:text/plain;base64,YQ=="},
    {"audio_base64": "YQ==", "file_path": "a.wav"}, {"file_path": "https://example.com/audio.mp3"},
    {"audio_base64": base64.b64encode(b"not audio").decode()},
    {"audio_base64": "A" * (4 * ((MAX_AUDIO_BYTES + 2) // 3) + 129)}])
def test_invalid_audio(tmp_path, kwargs):
    with pytest.raises(ValueError):
        prepare_voice(tmp_path, **kwargs)


def test_data_uri_and_snapshot(tmp_path):
    source = tmp_path / "original.wav"
    source.write_bytes(wav_bytes())
    staged, meta = prepare_voice(tmp_path, file_path=str(source))
    source.write_bytes(b"changed")
    assert wave.open(str(staged)).getnframes() == 96000
    staged, meta = prepare_voice(tmp_path, audio_base64="data:audio/wav;base64," + base64.b64encode(wav_bytes()).decode())
    assert meta["duration_seconds"] == 2


@pytest.fixture
def voice_tool(tmp_path, monkeypatch):
    import tempfile
    monkeypatch.setenv("WECHAT_AI_MCP_WRITE_ENABLED", "true")
    original = tempfile.TemporaryDirectory
    monkeypatch.setattr("wechat_ai_bot.mcp.app.tempfile.TemporaryDirectory",
                        lambda **kw: original(dir=tmp_path, **kw))
    bot = DummyMcpBot()
    bot.rpa_task_queue = Queue()
    user = UserInfo(account="synthetic")
    dispatcher = QueueCommandDispatcher(bot, user)
    app = create_app(user, DummyConfig({"debug": {"enabled": False}}), bot=bot)
    context = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=AppContext(user, dispatcher, {}, {})))

    def call(**kw):
        args = {"recipient_name": "Alice", "audio_base64": base64.b64encode(wav_bytes()).decode(), **kw}
        return json.loads(app._tool_manager._tools["send_voice_msg"].fn(context, **args))

    return SimpleNamespace(call=call, bot=bot, path=tmp_path, context=context)


def test_mcp_dry_run_and_write_gate(voice_tool, monkeypatch):
    monkeypatch.setenv("WECHAT_AI_MCP_WRITE_ENABLED", "false")
    assert voice_tool.call()["status"] == "blocked"
    result = voice_tool.call(dry_run=True)
    assert result["status"] == "dry_run"
    assert result["audio"]["duration_seconds"] == 2
    assert "file_path" not in result["action_data"]
    assert not list(voice_tool.path.iterdir())
    assert voice_tool.bot.rpa_task_queue.empty()


def test_mcp_invalid_audio_and_missing_target(voice_tool):
    assert voice_tool.call(audio_base64="invalid")["status"] == "invalid_request"
    assert voice_tool.call(recipient_name="")["status"] == "invalid_request"
    assert not list(voice_tool.path.iterdir())
    assert voice_tool.bot.rpa_task_queue.empty()


@pytest.mark.parametrize(("name", "ambiguous", "accepted"), [
    ("Ali", False, False),
    ("Alice", True, False),
    ("alice", True, True),
    ("Alice", False, True),
])
def test_mcp_voice_only_queues_an_exact_username_or_unique_name(voice_tool, name, ambiguous, accepted):
    db = voice_tool.bot.database_service
    contacts = [SimpleNamespace(username="coworker", display_name="Alice coworker"), db.contact]
    if ambiguous:
        contacts.append(SimpleNamespace(username="other", display_name="Alice"))
    db.get_contact_by_display_name = Mock(return_value=contacts)

    result = voice_tool.call(recipient_name=name, wait_seconds=0)
    if not accepted:
        assert result["status"] == "not_found"
        assert voice_tool.bot.rpa_task_queue.empty()
        assert not list(voice_tool.path.iterdir())
        return
    assert result["status"] == "queued"
    action = voice_tool.bot.rpa_task_queue.get_nowait()
    assert action.target_username == "alice"
    action.on_complete()


@pytest.mark.parametrize("collision", [True, False])
def test_mcp_voice_reserves_english_filehelper_title_even_with_a_chinese_contact_row(voice_tool, collision):
    db = voice_tool.bot.database_service
    title = "File Transfer Assistant"
    db._contact_by_username["filehelper"] = SimpleNamespace(username="filehelper", display_name="文件传输助手")
    matches = []
    if collision:
        lookalike = SimpleNamespace(username="xiaowang", nick_name=title, remark="小王", display_name="小王")
        db._contact_by_username[lookalike.username] = lookalike
        matches.append(lookalike)
    db.get_contact_by_display_name = Mock(return_value=matches)

    result = voice_tool.call(recipient_name=title, wait_seconds=0)
    if collision:
        assert result["status"] == "not_found"
        assert voice_tool.bot.rpa_task_queue.empty()
        assert not list(voice_tool.path.iterdir())
    else:
        assert result["status"] == "queued"
        action = voice_tool.bot.rpa_task_queue.get_nowait()
        assert action.target_username == "filehelper"
        action.on_complete()


@pytest.mark.parametrize("wait", [0, 0.001])
def test_mcp_pending_preserves_audio_until_worker_cleanup(voice_tool, wait):
    result = voice_tool.call(wait_seconds=wait)
    assert result["status"] in {"queued", "timeout"}
    action = voice_tool.bot.rpa_task_queue.get_nowait()
    assert isinstance(action, SendVoiceAction)
    assert action.target == "Alice" and action.target_username == "alice"
    path = Path(action.file_path)
    assert path.is_file()
    action.on_complete()
    assert not path.exists()


@pytest.mark.parametrize("success", [True, False])
def test_worker_completion_cleans_staged_voice(voice_tool, success):
    def execute(action):
        assert Path(action.file_path).is_file()
        action.execution_result = {"verified": success}
        return success
    service = RPAService(voice_tool.bot.rpa_task_queue, SimpleNamespace(execute_action=execute))
    service.start()
    try:
        assert voice_tool.call(wait_seconds=3)["status"] == ("executed" if success else "failed")
    finally:
        service.stop()
    assert not list(voice_tool.path.iterdir())


def test_mcp_remote_dispatcher_rejected_and_cleans(voice_tool):
    voice_tool.context.request_context.lifespan_context.command_dispatcher = Mock()
    assert voice_tool.call()["status"] == "unavailable"
    assert not list(voice_tool.path.iterdir())


@pytest.mark.parametrize("candidate", [
    row(kind=MessageType.Audio, text='<msg><voicemsg voicelength="3000"/></msg>', local_id=1),
    row(kind=MessageType.Audio, text='<msg><voicemsg voicelength="3000"/></msg>', server_id=0),
    row(kind=MessageType.Audio, text='<msg><voicemsg voicelength="3000"/></msg>', sender_id=2),
    row(kind=MessageType.Audio, text='<msg><voicemsg voicelength="30000"/></msg>'),
    row(kind=MessageType.Audio, text='<msg><voicemsg voicelength="nan"/></msg>'),
    row(kind=MessageType.Audio, text='<msg/>'),
    row(kind=MessageType.File, text='<msg><voicemsg voicelength="3000"/></msg>'),
])
def test_voice_verification_rejects_wrong_pending_old_and_malformed(db, candidate):
    action = SendVoiceAction(target="Alice")
    action.recording_seconds = 3
    verifier, _ = prepared(db, action, baseline=[row(local_id=1)])
    db.get_messages_by_username.return_value = [candidate]
    with pytest.raises(SendVerificationError):
        verifier.verify(action)


def test_voice_verification_reports_metadata_limit_and_ambiguity(db):
    action = SendVoiceAction(target="Alice")
    action.recording_seconds = 3
    verifier, _ = prepared(db, action)
    db.get_messages_by_username.return_value = [row(kind=MessageType.Audio, text='<msg><voicemsg voicelength="3200"/></msg>')]
    result = verifier.verify(action)
    assert result["verification"] == "database_voice_metadata"
    assert result["audio_content_verified"] is False
    db.get_messages_by_username.return_value.append(row(local_id=3, kind=MessageType.Audio, text='<msg><voicemsg voicelength="3100"/></msg>'))
    with pytest.raises(SendVerificationError, match="ambiguous"):
        verifier.verify(action)


def test_voice_handler_uses_the_same_username_as_database_verification(db, monkeypatch):
    def record(action):
        assert action.target_username == "alice"
        action.recording_seconds = 3
        db.get_messages_by_username.return_value = [
            row(kind=MessageType.Audio, text='<msg><voicemsg voicelength="3000"/></msg>'),
        ]
        return True

    handler = SimpleNamespace(execute=record)
    controller = controller_for(db, handler, monkeypatch)
    action = SendVoiceAction(target="Alice")
    controller.action_handlers[action.action_type] = handler
    assert controller.execute_action(action)
    assert action.execution_result["recipient_username"] == "alice"


def test_template_matching_rejects_unknown_ui_and_tracks_window_offset():
    assets = Path(__file__).parents[1] / "src/wechat_ai_bot/rpa/assets"
    screenshot = Image.new("RGB", (320, 70), "white")
    screenshot.paste(Image.open(assets / "voice_start.png"), (150, 20))
    wm = SimpleNamespace(refresh_window_geometry=lambda: {"x": 100, "y": 50, "width": 1008, "height": 900})
    ip = SimpleNamespace(take_screenshot=lambda **kw: screenshot)
    controls = VoiceControls(wm, ip)
    assert controls.locate("start") == [(948, 910)]
    with pytest.raises(RuntimeError, match="not recognized"):
        controls.locate("send")


@pytest.mark.parametrize("failure", [None, "bind", "play", "controls", "deadline"])
def test_recording_failure_cancels_and_never_sends(tmp_path, monkeypatch, db, failure):
    module = "wechat_ai_bot.rpa.action_handlers.send_voice_handler"
    wav = tmp_path / "voice.wav"
    wav.write_bytes(wav_bytes())
    clicks = []
    monkeypatch.setattr(module + ".mouse.click", lambda *xy: clicks.append(xy))
    monkeypatch.setattr(module + ".time.sleep", lambda _: None)
    audio = Mock()
    audio.__enter__ = Mock(return_value=audio)
    audio.__exit__ = Mock(return_value=False)
    if failure == "deadline":
        timers = []
        def timer(delay, callback):
            timers.append(callback)
            return Mock()
        monkeypatch.setattr(module + ".Timer", timer)
        audio.play.side_effect = lambda *args: timers[0]()
    if failure in {"bind", "play"}:
        getattr(audio, "bind_recording" if failure == "bind" else "play").side_effect = RuntimeError("probe failure")
    monkeypatch.setattr(module + ".PulseVoiceSource", lambda: audio)
    controls = Mock()
    def locate(*names):
        if failure == "controls" and "send" in names:
            raise RuntimeError("not recognized")
        return [{"start": (1, 1), "cancel": (2, 2), "send": (3, 3)}[name] for name in names]
    controls.locate.side_effect = locate
    monkeypatch.setattr(module + ".VoiceControls", lambda *args: controls)
    db.refresh_contact_metadata = Mock()
    controller = SimpleNamespace(logger=logging.getLogger("voice-test"), window_manager=Mock(), db=db,
                                 image_processor=Mock(), ocr_processor=Mock(), input_handler=Mock(), ui_helper=Mock())
    controller.window_manager.read_chat_title.return_value = "Alice"
    action = SendVoiceAction(file_path=str(wav), target="Alice", target_username="alice")
    handler = SendVoiceHandler(controller)
    if failure:
        with pytest.raises(RuntimeError):
            handler.execute(action)
        assert (2, 2) in clicks and (3, 3) not in clicks
    else:
        assert handler.execute(action)
        assert clicks == [(1, 1), (3, 3)]
    audio.__exit__.assert_called_once()


def test_pulse_partial_setup_failure_unloads_owned_modules(monkeypatch):
    audio = PulseVoiceSource()
    calls = []
    def pactl(*args):
        calls.append(args)
        if args[:2] == ("-f", "json"):
            return "[]"
        if args[0] == "get-default-source":
            return "original"
        if args[:2] == ("load-module", "module-null-sink"):
            return "42"
        if args[:2] == ("load-module", "module-remap-source"):
            raise RuntimeError("module unavailable")
        return ""
    monkeypatch.setattr(audio, "pactl", pactl)
    with pytest.raises(RuntimeError, match="module unavailable"):
        with audio:
            pass
    assert ("unload-module", "42") in calls
    assert not any(call[0] == "set-default-source" for call in calls)


def test_pulse_refuses_existing_wechat_recording(monkeypatch):
    audio = PulseVoiceSource()
    monkeypatch.setattr(audio, "streams", lambda: [{"index": 1}])
    pactl = Mock()
    monkeypatch.setattr(audio, "pactl", pactl)
    with pytest.raises(RuntimeError, match="already recording"):
        with audio:
            pass
    pactl.assert_not_called()


@pytest.mark.parametrize("current_default", ["ours", "changed-by-user"])
def test_pulse_restores_only_its_default_and_unloads_reverse_order(monkeypatch, current_default):
    audio = PulseVoiceSource()
    audio.original_source = "original"
    audio.modules = ["sink-module", "source-module"]
    def pactl(*args):
        return audio.source if current_default == "ours" else "user-microphone"
    run = Mock(side_effect=pactl)
    monkeypatch.setattr(audio, "pactl", run)
    audio.__exit__(None, None, None)
    args = [call.args for call in run.call_args_list]
    assert (("set-default-source", "original") in args) == (current_default == "ours")
    assert args[-2:] == [("unload-module", "source-module"), ("unload-module", "sink-module")]


def test_pulse_route_change_prevents_submission(monkeypatch):
    audio = PulseVoiceSource()
    audio.stream_id = 12
    monkeypatch.setattr(audio, "pactl", lambda *args: json.dumps([{"name": audio.source, "index": 4}]))
    monkeypatch.setattr(audio, "streams", lambda: [{"index": 12, "source": 5}])
    with pytest.raises(RuntimeError, match="route changed"):
        audio.check_recording()


@pytest.fixture
def voice_ui(monkeypatch, db):
    module = "wechat_ai_bot.rpa.action_handlers.send_voice_handler"
    window = Mock()
    window.get_current_session_name.return_value = "文件传输助手"
    events = Mock()
    events.switch.return_value = True
    window.read_chat_title = events.title
    window.switch_session = events.switch
    contacts = [SimpleNamespace(username="filehelper", display_name="文件传输助手")]
    db.get_contact_by_username.side_effect = lambda username: next(
        (contact for contact in contacts if contact.username == username), None,
    )
    db.get_contact_by_display_name.return_value = contacts
    db.refresh_contact_metadata = Mock()
    controller = SimpleNamespace(logger=logging.getLogger("voice-test"), window_manager=window, db=db,
                                 image_processor=Mock(), ocr_processor=Mock(), input_handler=Mock(), ui_helper=Mock())
    monkeypatch.setattr(module + ".mouse.click", events.click)
    monkeypatch.setattr(module + ".mouse.press", events.press)
    monkeypatch.setattr(module + ".voice_duration", lambda _: 2)
    monkeypatch.setattr(module + ".time.sleep", lambda _: None)
    timer = Mock()
    monkeypatch.setattr(module + ".Timer", timer)
    audio = MagicMock()
    monkeypatch.setattr(module + ".PulseVoiceSource", audio)
    controls = Mock()
    controls.locate.side_effect = [[(1, 1)], [(2, 2), (3, 3)], [(2, 2), (3, 3)]]
    monkeypatch.setattr(module + ".VoiceControls", lambda *args: controls)
    return SimpleNamespace(
        handler=SendVoiceHandler(controller), window=window, events=events, contacts=contacts,
        audio=audio, controls=controls, timer=timer,
        action=SendVoiceAction(target="文件传输助手", target_username="filehelper"),
    )


@pytest.mark.parametrize(("title", "initially_selected", "can_record"), [
    ("文件传输助手", True, True),
    ("File Transfer Assistant", True, True),
    ("文件传输助手", False, True),
    ("Alice", False, False),
    ("文件传输助手 - 网页搜索", False, False),
    (None, False, False),
])
def test_filehelper_requires_live_title_before_recording(voice_ui, title, initially_selected, can_record):
    ui = voice_ui
    ui.events.title.side_effect = ([title] if initially_selected else ["Alice", title]) + [title, title]
    expected = [call.title()]
    if not initially_selected:
        expected += [call.switch(ui.action.target), call.title()]
    if can_record:
        assert ui.handler.execute(ui.action)
        expected += [call.title(), call.click(1, 1), call.title(), call.click(3, 3)]
    else:
        with pytest.raises(RuntimeError, match="Cannot verify the selected WeChat conversation"):
            ui.handler.execute(ui.action)
        ui.audio.assert_not_called()
        ui.controls.locate.assert_not_called()
    assert ui.events.mock_calls == expected


@pytest.mark.parametrize("title", ["文件传输助手", "File Transfer Assistant"])
def test_filehelper_same_title_remark_is_ambiguous(voice_ui, title):
    ui = voice_ui
    ui.contacts.append(SimpleNamespace(username="not-filehelper", display_name="Alice", remark=title))
    ui.events.title.return_value = title
    with pytest.raises(RuntimeError, match="does not uniquely identify"):
        ui.handler.execute(ui.action)
    ui.events.switch.assert_not_called()
    ui.audio.assert_not_called()
    ui.events.click.assert_not_called()


@pytest.mark.parametrize("title", ["文件传输助手", "File Transfer Assistant"])
def test_normal_contact_cannot_use_a_reserved_filehelper_title(voice_ui, title):
    ui = voice_ui
    ui.contacts[0].display_name = "filehelper"
    ui.contacts.append(SimpleNamespace(username="alice", display_name=title, remark=title))
    ui.events.title.return_value = title
    with pytest.raises(RuntimeError, match="does not uniquely identify"):
        ui.handler.execute(SendVoiceAction(target=title, target_username="alice"))
    ui.audio.assert_not_called()
    ui.events.click.assert_not_called()


@pytest.mark.parametrize("cleanup", ["finally", "watchdog", "missing_cancel_control"])
def test_voice_cancellation_does_not_input_to_a_background_window(voice_ui, caplog, cleanup):
    ui = voice_ui
    ui.events.title.return_value = ui.action.target

    def lose_focus():
        ui.window.require_chat_foreground.side_effect = RuntimeError("WeChat main window is not in the foreground")

    if cleanup == "missing_cancel_control":
        def locate(*names):
            if names == ("start",):
                return [(1, 1)]
            lose_focus()
            raise RuntimeError("recording controls not recognized")
        ui.controls.locate.side_effect = locate
    else:
        def play(*args):
            lose_focus()
            if cleanup == "watchdog":
                ui.timer.call_args.args[1]()
            raise RuntimeError("playback interrupted")
        ui.audio.return_value.__enter__.return_value.play.side_effect = play

    with pytest.raises(RuntimeError, match="recording controls not recognized|playback interrupted"):
        ui.handler.execute(ui.action)
    assert ui.events.click.call_args_list == [call(1, 1)]
    ui.events.press.assert_not_called()
    assert "Voice recording cancellation unconfirmed; no input sent" in caplog.text


@pytest.mark.parametrize("drift", ["before_title_read", "before_switch", "after_pulse_setup", "before_send"])
def test_focus_or_title_drift_never_sends_voice(voice_ui, drift):
    ui = voice_ui
    title = ui.action.target
    error = RuntimeError("WeChat main window is not in the foreground")
    if drift == "before_title_read":
        ui.events.title.side_effect = error
    elif drift == "before_switch":
        ui.events.title.return_value = None
        ui.window.require_chat_foreground.side_effect = error
    elif drift == "after_pulse_setup":
        ui.events.title.side_effect = [title, error]
    else:
        ui.events.title.side_effect = [title, title, "Alice"]

    with pytest.raises(RuntimeError, match="not in the foreground|Cannot verify the selected"):
        ui.handler.execute(ui.action)
    ui.events.switch.assert_not_called()
    if drift in {"before_title_read", "before_switch"}:
        ui.audio.assert_not_called()
    else:
        ui.audio.return_value.__exit__.assert_called_once()
    if drift == "before_send":
        assert ui.events.click.call_args_list == [call(1, 1), call(2, 2)]
    else:
        ui.events.click.assert_not_called()


@pytest.mark.parametrize(("title", "conflicting_title", "error"), [
    ("Review (3)", False, None),
    ("Review（3）", False, None),
    ("Review extra (3)", False, "Cannot verify the selected"),
    ("Review (3)", True, "does not uniquely identify"),
])
def test_group_member_count_requires_an_exact_unambiguous_base_title(voice_ui, title, conflicting_title, error):
    ui = voice_ui
    action = SendVoiceAction(target="Review", target_username="review@chatroom", is_chatroom=True)
    ui.contacts.append(SimpleNamespace(username=action.target_username, display_name=action.target))
    if conflicting_title:
        ui.contacts.append(SimpleNamespace(username="lookalike", display_name=title))
    ui.events.title.return_value = title
    if error:
        with pytest.raises(RuntimeError, match=error):
            ui.handler.execute(action)
        ui.events.click.assert_not_called()
    else:
        assert ui.handler.execute(action)
        assert ui.events.click.call_args_list == [call(1, 1), call(3, 3)]
