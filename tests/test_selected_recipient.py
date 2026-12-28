import unittest
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wechat_ai_bot.rpa.action_handlers.send_file_handler import SendFileAction, SendFileHandler
from wechat_ai_bot.rpa.action_handlers.send_text_message_handler import (
    SendTextMessageAction,
    SendTextMessageHandler,
)


class SelectedRecipientTest(unittest.TestCase):
    def setUp(self):
        self.controller = Mock()
        self.window = self.controller.window_manager
        self.window.switch_session.return_value = True
        self.window.action_delay = 0
        self.contacts = [
            SimpleNamespace(username="a@chatroom", display_name="Team"),
            SimpleNamespace(username="b@chatroom", display_name="Team East"),
        ]
        self.controller.db.get_contact_by_display_name.return_value = self.contacts
        self.sender = self.controller.message_sender
        self.sender.send_message.return_value = True
        self.handler = SendTextMessageHandler(self.controller)
        self.action = SendTextMessageAction(target="Team", target_username="a@chatroom", content="hello")

    def test_controller_passes_resolved_username_for_display_name_send(self):
        from wechat_ai_bot.rpa.controller import RPAController

        controller = object.__new__(RPAController)
        controller.logger = self.controller.logger
        controller.window_manager = self.window
        self.window.ui_lock = Lock()
        controller.db = self.controller.db
        controller.db.get_contact_by_username.return_value = None
        controller.db.get_messages_by_username.return_value = []
        controller.message_sender = self.sender
        controller._can_send_message = lambda: True
        self.handler.controller = controller
        controller.action_handlers = {self.action.action_type: self.handler}
        self.window.read_chat_title.return_value = "Team (5)"
        self.action.target_username = ""
        with patch("wechat_ai_bot.rpa.controller.time.sleep"), \
                patch("wechat_ai_bot.rpa.controller.SendVerifier.verify", return_value={"verified": True}):
            self.assertTrue(controller.execute_action(self.action))
        self.assertEqual(self.action.target_username, "a@chatroom")
        self.sender.send_message.assert_called_once()

    def test_wrong_or_missing_title_stops_before_mention(self):
        self.action.at_user_name = "Alice"
        for title in ("Team East (6)", "Team…", "Renamed", "", None):
            with self.subTest(title=title), self.assertRaises(RuntimeError):
                self.window.read_chat_title.return_value = title
                self.handler.execute(self.action)
        self.sender.mention_user.assert_not_called()
        self.sender.send_message.assert_not_called()

    def test_duplicate_and_literal_count_titles_are_ambiguous(self):
        self.window.read_chat_title.return_value = "Team (6)"
        for duplicate in ("Team", "Team (6)"):
            self.contacts[1].display_name = duplicate
            with self.subTest(duplicate=duplicate), self.assertRaises(RuntimeError):
                self.handler.execute(self.action)
        self.sender.send_message.assert_not_called()

    def test_changed_count_and_file_transfer_titles(self):
        for title in ("Team (5)", "Team（6）"):
            self.window.read_chat_title.return_value = title
            self.assertTrue(self.handler.execute(self.action))
        self.window.read_chat_title.return_value = "File Transfer Assistant"
        self.action.target = "文件传输助手"
        self.action.target_username = "filehelper"
        self.assertTrue(self.handler.execute(self.action))
        self.assertEqual(self.sender.send_message.call_count, 3)

    def test_file_stops_before_touching_editor_or_clipboard(self):
        self.window.read_chat_title.return_value = "Team East (6)"
        action = SendFileAction(target="Team", target_username="a@chatroom", file_path=__file__)
        with patch("wechat_ai_bot.rpa.action_handlers.send_file_handler.copy_file_to_clipboard",
                   return_value=False) as copy:
            with self.assertRaises(RuntimeError):
                SendFileHandler(self.controller).execute(action)
        self.sender.clear_input_box.assert_not_called()
        copy.assert_not_called()

    def test_title_changes_while_quoting(self):
        self.window.read_chat_title.side_effect = ["Team", "Team East"]
        self.action.quote_message = "question"
        with patch.object(self.handler, "_quote_message", return_value=True):
            with self.assertRaises(RuntimeError):
                self.handler.execute(self.action)
        self.sender.send_message.assert_not_called()

    def test_title_changes_after_file_paste(self):
        self.window.read_chat_title.side_effect = ["Team", "Team East"]
        action = SendFileAction(target="Team", target_username="a@chatroom", file_path=__file__)
        module = "wechat_ai_bot.rpa.action_handlers.send_file_handler"
        with patch(module + ".copy_file_to_clipboard", return_value=True), \
                patch(module + ".time.sleep"), patch(module + ".pyautogui.hotkey") as paste:
            with self.assertRaises(RuntimeError):
                SendFileHandler(self.controller).execute(action)
        paste.assert_called_once_with("ctrl", "v")
        self.controller.ui_helper.click_send_button.assert_not_called()

    def test_lost_focus_aborts_before_text_input(self):
        self.window.read_chat_title.return_value = "Team"
        self.window.require_chat_foreground.side_effect = RuntimeError("focus lost")
        with self.assertRaisesRegex(RuntimeError, "focus lost"):
            self.handler.execute(self.action)
        self.sender.send_message.assert_not_called()
