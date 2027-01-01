"""Every message shows who wrote it, also if the export doesn't list that user (#107)."""
import flask
import pytest

from slackviewer.app import app
from slackviewer.formatter import SlackFormatter
from slackviewer.message import Message
from slackviewer.user import User

PROFILE = {
    "name": "carol",
    "real_name": "Carol Jones",
    "display_name": "carol.j",
    "image_72": "https://example.com/carol_72.png",
}


def message(**fields):
    formatter = SlackFormatter(
        {"U1": User({"id": "U1", "name": "alice", "profile": {"display_name": "Alice"}})}, {}
    )
    return Message(formatter, {"ts": "1700000000.1", "text": "Hi", **fields}, "C1", "test")


def render(msg):
    with app.test_request_context():
        return str(flask.get_template_attribute("util.html", "render_message")(msg))


@pytest.mark.parametrize("fields, name", [
    ({"user": "U1"}, "Alice"),
    ({"user": "U1", "user_profile": PROFILE}, "Alice"),
    # Imported from another chat program: no user and no bot ID
    ({"subtype": "bot_message", "username": "HipChat"}, "HipChat"),
    ({"user": "U2", "username": "bob"}, "bob"),
    ({"user": "U2", "username": None}, "U2"),
    ({"user": None, "bot_id": "B2"}, "B2"),
    # Not in users.json, but the message has the profile
    ({"user": "U2", "user_profile": PROFILE}, "carol.j"),
    ({"user": "U2", "user_profile": {**PROFILE, "display_name": ""}}, "Carol Jones"),
    ({"user": "U2"}, "U2"),
    ({"bot_id": "B2"}, "B2"),
    ({"subtype": "bot_message", "bot_id": "B2", "username": "Jenkins"}, "Jenkins"),
])
def test_username(fields, name):
    msg = message(**fields)
    assert msg.username == name
    assert name in render(msg)


def test_icon_of_unlisted_user():
    assert PROFILE["image_72"] in render(message(user="U2", user_profile=PROFILE))


@pytest.mark.parametrize("fields", [{}, {"subtype": "file_comment"}])
def test_message_without_any_user(fields):
    msg = message(**fields)
    assert msg.username == ""
    html = render(msg)
    assert "Hi" in html
    assert "None" not in html
