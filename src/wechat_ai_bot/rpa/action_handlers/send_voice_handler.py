"""Send a native WeChat voice bubble using the desktop recording UI."""

from dataclasses import dataclass, field
from pathlib import Path
import re
from threading import Lock, Timer
import time

import cv2
import numpy as np

from wechat_ai_bot.rpa.action_handlers.base_handler import BaseActionHandler, RPAAction, RPAActionType
from wechat_ai_bot.rpa.send_verifier import exact_contact_usernames, filehelper_username_for_title
from wechat_ai_bot.rpa.voice_audio import PulseVoiceSource, voice_duration
import wechat_ai_bot.utils.mouse as mouse


@dataclass
class SendVoiceAction(RPAAction):
    file_path: str = ""
    target: str = ""
    is_chatroom: bool = False
    recording_seconds: float = field(default=0, init=False)

    def __post_init__(self):
        self.action_type = RPAActionType.SEND_VOICE
        self.is_send_message = True


class VoiceControls:
    """Recognize the actual 4.1.13 toolbar controls before clicking anything.

    These small templates are cropped from WeChat at the project's 100% DPI.
    An unsupported theme/layout fails closed instead of using blind offsets.
    """

    def __init__(self, window_manager, image_processor):
        self.window_manager = window_manager
        self.image_processor = image_processor

    def locate(self, *names):
        geometry = self.window_manager.refresh_window_geometry()
        if not geometry or geometry["width"] < 600 or geometry["height"] < 400:
            raise RuntimeError("WeChat window geometry is unavailable")
        x = geometry["x"] + geometry["width"] - 320
        y = geometry["y"] + geometry["height"] - 70
        shot = self.image_processor.take_screenshot(region=[x, y, 320, 70])
        if shot is None:
            raise RuntimeError("Cannot inspect WeChat voice controls")
        pixels = cv2.cvtColor(np.asarray(shot.convert("RGB")), cv2.COLOR_RGB2BGR)
        points = []
        for name in names:
            template = cv2.imread(str(Path(__file__).parent.parent / "assets" / f"voice_{name}.png"))
            if template is None:
                raise RuntimeError("Voice control template is missing")
            scores = cv2.matchTemplate(pixels, template, cv2.TM_CCOEFF_NORMED)
            _, score, _, position = cv2.minMaxLoc(scores)
            if score < 0.92:
                raise RuntimeError(f"WeChat voice {name} control not recognized; requires 4.1.13 light theme at 100% DPI")
            points.append((x + position[0] + template.shape[1] // 2,
                           y + position[1] + template.shape[0] // 2))
        return points


class SendVoiceHandler(BaseActionHandler):
    def _verify_ready_target(self, target: str, username: str, *, allow_switch: bool = False) -> bool:
        title = self.window_manager.read_chat_title()
        count_suffix = re.fullmatch(r"(.+?) *(?:\([0-9]+\)|（[0-9]+）)", title or "")
        room_title = count_suffix[1] if count_suffix else None
        if not title or not (
            title == target or filehelper_username_for_title(title) == username
            or (username.endswith("@chatroom") and room_title == target)
        ):
            if allow_switch:
                return False
            raise RuntimeError("Cannot verify the selected WeChat conversation")

        db = self.controller.db
        if not db.is_available:
            raise RuntimeError("Database unavailable for voice recipient verification")
        candidates = exact_contact_usernames(db, title, reserve_filehelper=True)
        if room_title is not None:
            candidates.update(name for name in exact_contact_usernames(db, room_title) if name.endswith("@chatroom"))
        if candidates != {username}:
            raise RuntimeError("WeChat chat title does not uniquely identify the voice recipient")
        self.window_manager.require_chat_foreground()
        return True

    def execute(self, action):
        duration = voice_duration(action.file_path)
        if not action.target:
            raise ValueError("Voice recipient is required")
        controls = VoiceControls(self.window_manager, self.image_processor)
        lock = Lock()
        recording = False
        expired = False
        cancel = None
        timer = None

        def cancel_recording():
            nonlocal recording
            if not recording:
                return
            point = cancel
            try:
                self.window_manager.require_chat_foreground()
                if point is None:
                    try:
                        point, = controls.locate("cancel")
                    except RuntimeError:
                        # A missing recording toolbar is not permission to click Send.
                        pass
                    self.window_manager.require_chat_foreground()
            except RuntimeError as exc:
                self.logger.warning("Voice recording cancellation unconfirmed; no input sent: %s", exc)
                return
            if point is None:
                mouse.press("esc")
            else:
                mouse.click(*point)
            recording = False

        def abort():
            nonlocal expired
            with lock:
                expired = True
                cancel_recording()

        try:
            db = self.controller.db
            if db is None or not db.is_available:
                raise RuntimeError("Database unavailable for voice recipient verification")
            db.refresh_contact_metadata()
            username = action.target_username
            if not username or not db.get_contact_by_username(username):
                raise RuntimeError("Voice recipient username is unavailable")
            if not self._verify_ready_target(action.target, username, allow_switch=True):
                self.window_manager.require_chat_foreground()
                if not self.window_manager.switch_session(action.target):
                    raise RuntimeError("Could not switch to the requested WeChat conversation")
                self._verify_ready_target(action.target, username)
            with PulseVoiceSource() as audio:
                try:
                    start, = controls.locate("start")
                    self._verify_ready_target(action.target, username)
                    mouse.click(*start)
                    recording = True
                    started = time.monotonic()
                    time.sleep(0.2)
                    cancel, send = controls.locate("cancel", "send")
                    # Cancel before WeChat's automatic 60-second submission,
                    # even if a playback process or audio-server command hangs.
                    timer = Timer(max(0.1, 58 - (time.monotonic() - started)), abort)
                    timer.daemon = True
                    timer.start()
                    audio.bind_recording()
                    if time.monotonic() - started + duration > 56:
                        raise RuntimeError("Not enough recording time remains for the complete audio")
                    audio.play(action.file_path, duration)
                    time.sleep(0.15)
                    cancel, send = controls.locate("cancel", "send")
                    self._verify_ready_target(action.target, username)
                    with lock:
                        if expired:
                            raise RuntimeError("Voice recording exceeded its deadline")
                        action.recording_seconds = time.monotonic() - started
                        if action.recording_seconds >= 58:
                            raise RuntimeError("Voice recording deadline exceeded")
                        mouse.click(*send)
                        recording = False
                    return True
                finally:
                    if timer:
                        timer.cancel()
                    with lock:
                        cancel_recording()
        finally:
            self._cleanup()
