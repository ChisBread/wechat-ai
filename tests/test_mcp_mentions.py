"""Structured group @ mentions in MCP message payloads."""

import json
import unittest
from types import SimpleNamespace

from wechat_ai_bot.mcp import app as mcp_app
from wechat_ai_bot.models import Contact, UserInfo


def contact(username, nickname, room_remark=""):
    member = Contact.from_db_row(
        (1, username, 0, "", "", 0, 0, 0, "", "", "", nickname, "", "", "", "", "", 0, 0, "", b"", 0)
    )
    member.room_remark = room_remark
    return member


class FakeDb:
    def __init__(self, members):
        self.members = members
        self.calls = 0

    def get_room_member_list(self, room_username):
        self.calls += 1
        return self.members


class MentionHelperTests(unittest.TestCase):
    @staticmethod
    def resolve(text, members):
        db = FakeDb(members)
        # Each case owns the room's cached member index.
        mcp_app._ROOM_MENTION_CACHE.clear()
        return mcp_app._message_mentions(db, "room@chatroom", text)

    def test_mentions_use_the_wechat_separator_and_keep_spaces(self):
        names = mcp_app._mention_names("@Nemu\u2005你好 @小 明\u2005在吗")
        self.assertEqual(names, ["Nemu", "小 明"])
        # An e-mail address is not a mention: WeChat terminates mentions with U+2005.
        self.assertEqual(mcp_app._mention_names("mail me at a@b.com"), [])

    def test_mentions_resolve_room_display_names_to_usernames(self):
        members = [contact("wxid_bot", "Nemu", "群昵称机器人"), contact("wxid_alice", "Alice", "小A")]
        mentions = self.resolve("@小A\u2005看这个，@群昵称机器人\u2005在吗", members)
        self.assertEqual(mentions["usernames"], ["wxid_alice", "wxid_bot"])
        self.assertEqual([entry["name"] for entry in mentions["users"]], ["小A", "群昵称机器人"])
        self.assertFalse(mentions["all"])

    def test_at_all_is_flagged_without_becoming_a_member(self):
        mentions = self.resolve("@所有人\u2005开会", [contact("wxid_bot", "Nemu")])
        self.assertTrue(mentions["all"])
        self.assertEqual(mentions["usernames"], [])
        self.assertEqual(mentions["users"], [])

    def test_message_without_mentions_returns_none(self):
        self.assertIsNone(self.resolve("今天天气不错", [contact("wxid_bot", "Nemu")]))

    def test_room_index_is_cached_between_messages(self):
        db = FakeDb([contact("wxid_bot", "Nemu")])
        mcp_app._ROOM_MENTION_CACHE.clear()
        mcp_app._message_mentions(db, "cached-room@chatroom", "@Nemu\u2005one")
        mcp_app._message_mentions(db, "cached-room@chatroom", "@Nemu\u2005two")
        self.assertEqual(db.calls, 1)


class PayloadTests(unittest.TestCase):
    def test_payload_marks_a_self_mention(self):
        room = contact("room@chatroom", "测试群")
        alice = contact("wxid_alice", "Alice", "小A")
        bot = contact("wxid_bot", "Nemu", "群昵称机器人")
        row = (
            1, 100, 1, 1, 3, 1780998000, 0, 0, 0, 0, 0, "",
            "alice:\n@群昵称机器人\u2005帮我看下\n", None, None, 0, 0, "/tmp/message_0.db",
        )
        db = SimpleNamespace(
            is_available=True,
            user_info=UserInfo(account="wxid_bot"),
            ensure_contact=lambda name: room if name == room.username else None,
            get_contact_by_sender_id=lambda sender_id, path=None: alice,
            get_contact_in_room=lambda room_username, username: bot if username == "wxid_bot" else alice,
            get_room_member_list=lambda room_username: [alice, bot],
            get_messages_by_username=lambda *args, **kwargs: [row],
            refresh_contact_metadata=lambda: None,
            get_contact_by_display_name=lambda name: [room],
        )
        bot_service = SimpleNamespace(database_service=db, message_factory_service=None)
        mcp_app._ROOM_MENTION_CACHE.clear()
        app = mcp_app.create_app(UserInfo(account="wxid_bot"), {"debug": {"enabled": False}}, bot=bot_service)
        result = json.loads(app._tool_manager._tools["get_recent_messages"].fn(None, room.username, 10, True, False))
        message = result["messages"][0]
        self.assertEqual(message["at_usernames"], ["wxid_bot"])
        self.assertTrue(message["mentions_self"])
        self.assertEqual(message["at"], [{"username": "wxid_bot", "name": "群昵称机器人"}])


if __name__ == "__main__":
    unittest.main()
