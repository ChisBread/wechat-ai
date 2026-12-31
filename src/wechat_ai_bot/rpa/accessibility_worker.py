"""Read the visible labels of WeChat's own controls over AT-SPI.

A separate process because the bus only accepts the desktop user, while the bot
usually runs as root. One JSON request per input line, one JSON answer per line.
Read-only: nothing is clicked, focused or typed through this interface.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from jeepney import DBusAddress, MessageType, new_method_call
from jeepney.io.blocking import open_dbus_connection

ACCESSIBLE = "org.a11y.atspi.Accessible"
COMPONENT = "org.a11y.atspi.Component"
PROPERTIES = "org.freedesktop.DBus.Properties"
ROOT = ("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root")
STATE_SHOWING = 1 << 25
SCREEN = 0
MAX_NODES = 5000
BATCH = 400  # questions on the wire at once
WALK_SECONDS = 1.5
REPLY_SECONDS = 1.0
JOIN_SECONDS = 1.0

# WeChat 4.1.13 exits when it is asked for Properties.GetAll. Ask only for these.
QUESTIONS = (
    (ACCESSIBLE, "GetState", None, ()),
    (ACCESSIBLE, "GetChildren", None, ()),
    (PROPERTIES, "Get", "ss", (ACCESSIBLE, "Name")),
    (COMPONENT, "GetExtents", "u", (SCREEN,)),
)


class Unavailable(RuntimeError):
    pass


def wechat_pid() -> int:
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if (proc / "comm").read_text().strip() == "wechat" and proc.stat().st_uid == os.getuid():
                return int(proc.name)
        except OSError:
            continue
    raise Unavailable("wechat_not_running")


class Bus:
    def __init__(self, connection):
        self.connection = connection

    def ask(self, questions):
        """Send every question at once, then collect the answers. A failed one is None."""
        serials = {}
        for index, (node, interface, method, signature, body) in enumerate(questions):
            message = new_method_call(
                DBusAddress(node[1], bus_name=node[0], interface=interface), method, signature, body)
            serial = next(self.connection.outgoing_serial)
            serials[serial] = index
            self.connection.send(message, serial=serial)
        answers = [None] * len(serials)
        deadline = time.monotonic() + REPLY_SECONDS
        while serials:
            reply = self.connection.receive(timeout=max(0.001, deadline - time.monotonic()))
            index = serials.pop(self._answers(reply), None)
            if index is not None and reply.header.message_type == MessageType.method_return:
                answers[index] = reply.body
        return answers

    @staticmethod
    def _answers(message):
        from jeepney import HeaderFields

        return message.header.fields.get(HeaderFields.reply_serial)

    def one(self, node, interface, method, signature=None, body=()):
        return self.ask([(node, interface, method, signature, body)])[0]


def bus_address(pid: int) -> str:
    try:
        entries = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        entries = []
    environ = dict(item.decode(errors="replace").split("=", 1) for item in entries if b"=" in item)
    session = environ.get("DBUS_SESSION_BUS_ADDRESS")
    if session:
        try:
            with open_dbus_connection(bus=session) as connection:
                answer = Bus(connection).one(("org.a11y.Bus", "/org/a11y/bus"), "org.a11y.Bus", "GetAddress")
            if answer and answer[0]:
                return answer[0]
        except Exception:
            pass
    # Qt falls back to this property as well.
    display = environ.get("DISPLAY") or os.environ.get("DISPLAY") or ":1"
    found = subprocess.run(["xprop", "-display", display, "-root", "AT_SPI_BUS"],
                           capture_output=True, text=True, timeout=3, check=False).stdout
    if '"' not in found:
        raise Unavailable("no_accessibility_bus")
    return found.split('"')[1]


def application(bus: Bus, pid: int):
    # The bus starts with the first question; WeChat joins it a moment later.
    deadline = time.monotonic() + JOIN_SECONDS
    while True:
        children = bus.one(ROOT, ACCESSIBLE, "GetChildren")
        for node in (children or ([],))[0]:
            owner = bus.one(("org.freedesktop.DBus", "/org/freedesktop/DBus"), "org.freedesktop.DBus",
                            "GetConnectionUnixProcessID", "s", (node[0],))
            if owner and owner[0] == pid:
                return node
        if time.monotonic() > deadline:
            raise Unavailable("wechat_not_on_bus")
        time.sleep(0.05)


def visible_labels(bus: Bus, start) -> list[list]:
    """[name, x, y, width, height, in_popup] of every named control that is on screen."""
    deadline = time.monotonic() + WALK_SECONDS
    level, seen, labels, areas = [(tuple(start), None)], 0, [], {}
    while level:
        seen += len(level)
        if seen > MAX_NODES or time.monotonic() > deadline:
            raise Unavailable("too_many_controls")
        questions = [(node, *question) for node, _window in level for question in QUESTIONS]
        answers = []
        for first in range(0, len(questions), BATCH):
            answers += bus.ask(questions[first:first + BATCH])
        following = []
        for index, (node, window) in enumerate(level):
            state, children, name, extents = answers[index * len(QUESTIONS):(index + 1) * len(QUESTIONS)]
            # Hidden pages stay in the tree with their names. Skip them and all below.
            if not state or not state[0] or not state[0][0] & STATE_SHOWING:
                continue
            text = str(name[0][1]).strip() if name else ""
            x, y, width, height = extents[0] if extents else (0, 0, 0, 0)
            for child in (children or ([],))[0]:
                # The children of the application are its top-level windows.
                following.append((tuple(child), tuple(child) if window is None else window))
            if window is not None and node == window:
                areas[window] = width * height
            if text and width > 0 and height > 0:
                labels.append((window, [text, x, y, width, height]))
        level = following
    main_window = max(areas, key=areas.get, default=None)
    return [[*label, window != main_window] for window, label in labels if window is not None]


def main() -> None:
    bus = start = pid = None
    for _line in sys.stdin:
        try:
            current = wechat_pid()
            if bus is None or current != pid:
                bus, pid = Bus(open_dbus_connection(bus=bus_address(current))), current
                start = application(bus, pid)
            answer = {"labels": visible_labels(bus, start)}
        except Exception as exc:
            bus = None  # reconnect next time
            answer = {"error": str(exc) if isinstance(exc, Unavailable) else type(exc).__name__}
        print(json.dumps(answer), flush=True)


if __name__ == "__main__":
    main()
