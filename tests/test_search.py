import json


import pytest

from slackviewer.app import app
from slackviewer.config import Config
from slackviewer.formatter import SlackFormatter
from slackviewer.message import Message
from slackviewer.reader import Reader
from slackviewer.user import User


def message(text, **fields):
    formatter = SlackFormatter({"U1": User({"name": "Alice"})}, {"C1": {"name": "general"}})
    data = {"text": text, "ts": "1700000000.001", "user": "U1", **fields}
    return Message(formatter, data, "C1", "test")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(app.config, "TESTING", True)
    monkeypatch.setitem(app.config, "SEARCH_ENABLED", True)
    for key, value in {
        "channels": {"general": [message("first"), message("Find ME", ts="1700000000.002")]},
        "groups": {"design": [message("find me here")]},
        "dms": {"D1": [message("Find me too")]},
        "mpims": {"team": [message("find me")]},
        "dm_users": [],
        "mpim_users": [],
        "no_sidebar": False,
        "no_external_references": False,
    }.items():
        monkeypatch.setattr(app, key, value, raising=False)
    return app.test_client()


def search(client, query, page=1):
    response = client.post("/search/", data={"q": query, "page": page})
    assert response.status_code == 200
    return response.get_data(as_text=True)


def test_search_links_to_the_exact_message_across_conversation_types(client):
    html = search(client, "  find me  ")
    for path in ("channel/general", "group/design", "dm/D1", "mpim/team"):
        index = 1 if path == "channel/general" else 0
        assert f'href="/{path}/#message-{index}"' in html
        conversation = client.get(f"/{path}/").get_data(as_text=True)
        assert f'id="message-{index}"' in conversation
    assert "<mark>Find ME</mark>" in html
    assert "Alice" in html


def test_only_loaded_messages_are_searched(client):
    app.dms.clear()
    app.mpims.clear()
    result = search(client, "find me")
    assert "/dm/" not in result
    assert "/mpim/" not in result
    assert "/channel/general/#message-1" in result


def test_search_uses_block_text_and_replies_not_hidden_metadata(client):
    reply = message("notification fallback", blocks=[
        {"type": "rich_text", "elements": [
            {"type": "rich_text_section", "elements": [
                {"type": "text", "text": "A "},
                {"type": "text", "text": "café", "style": {"bold": True}},
            ]}
        ]}
    ])
    reply.is_thread_msg = True
    app.channels["general"].append(reply)
    assert "/channel/general/#message-2" in search(client, "A CAFÉ")
    assert "No messages found" in search(client, "notification fallback")


def test_literal_match_and_escaped_output(client):
    app.channels["general"] = [message("x" * 300 + " [a.b] <em>Hi</em> &amp; bye")]
    html = search(client, "[a.b]")
    assert "<mark>[a.b]</mark>" in html
    assert "&lt;em&gt;Hi&lt;/em&gt; &amp; bye" in html
    assert "x" * 200 not in html
    assert "No messages found" in search(client, ".*")
    assert "<script>bad()</script>" not in search(client, '"><script>bad()</script>')


def test_paging_and_empty_queries(client):
    app.channels["general"] = [message(f"hit {i}") for i in range(27)]
    first = search(client, "hit")
    assert first.count("<mark>") == 25
    assert "Next" in first
    second = search(client, "hit", 2)
    assert second.count("<mark>") == 2
    assert "/channel/general/#message-25" in second
    assert "Previous" in second
    assert "Next" not in second
    assert "<mark>" not in search(client, "  ")
    assert "No messages found" in search(client, "missing")


def test_search_is_only_available_in_the_live_viewer(client, monkeypatch):
    assert b'action="/search/"' in client.get("/").data
    assert client.get("/search/").status_code == 405
    monkeypatch.setitem(app.config, "SEARCH_ENABLED", False)
    assert b'action="/search/"' not in client.get("/").data
    assert client.post("/search/", data={"q": "first"}).status_code == 404


def test_search_stops_after_one_page_and_one_lookahead(client):
    def messages():
        for i in range(26):
            yield message(f"hit {i}")
        pytest.fail("read beyond the next match")

    app.channels["general"] = messages()
    assert "Next" in search(client, "hit")


def test_section_text_and_fields_are_searchable(client):
    app.channels["general"] = [message("", blocks=[{
        "type": "section",
        "text": {"type": "mrkdwn", "text": "Build report"},
        "fields": [{"type": "plain_text", "text": "Release candidate"}],
    }])]
    assert "<mark>Release candidate</mark>" in search(client, "release candidate")
    assert "<mark>Build report</mark>" in search(client, "build report")


@pytest.mark.parametrize("data", [{"page": "0"}, {"page": "9" * 80}, {"q": "x" * 201}])
def test_invalid_search_bounds(client, data):
    assert client.post("/search/", data=data).status_code == 400


@pytest.mark.parametrize(("element", "visible"), [
    ({"type": "link", "url": "https://example.org/docs"}, "https://example.org/docs"),
    ({"type": "user", "user_id": "U1"}, "@Alice"),
    ({"type": "channel", "channel_id": "C1"}, "#general"),
    ({"type": "emoji", "name": "rocket", "unicode": "1f680"}, "🚀"),
    ({"type": "emoji", "name": "custom-wave"}, "custom-wave"),
    ({"type": "user", "user_id": "U9"}, "[ Unknown user U9 ]"),
    ({"type": "channel", "channel_id": "C9"}, "[ Unknown channel C9 ]"),
])
def test_search_uses_visible_rich_text(client, element, visible):
    msg = message("", blocks=[{"type": "rich_text", "elements": [
        {"type": "rich_text_section", "elements": [
            {"type": "text", "text": "See "}, element,
            {"type": "text", "text": " now"},
        ]},
    ]}])
    app.channels["general"] = [msg]
    assert f"See <mark>{visible}</mark> now" in search(client, visible)
    assert visible in msg.msg


def test_search_keeps_hidden_link_targets_out_of_excerpts(client):
    app.channels["general"] = [message("", blocks=[{"type": "rich_text", "elements": [
        {"type": "link", "url": "https://hidden.example", "text": "Guide"},
    ]}])]
    assert "<mark>Guide</mark>" in search(client, "guide")
    assert "No messages found" in search(client, "hidden.example")


def test_search_resolves_mentions_in_plain_messages_and_sections(client):
    text = "Hi <@U1> in <#C1> and <@U2|guest> with <@U3>"
    app.channels["general"] = [message(text), message("", blocks=[
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
    ])]
    result = search(client, "alice")
    assert result.count("Hi @<mark>Alice</mark> in #general and @guest with @U3") == 2
    assert "No messages found" in search(client, "U1")


def test_search_uses_sidebar_names_for_direct_messages(client):
    users = [User({"name": "a", "real_name": "Alice & Co"}), User({"name": "bob"})]
    app.dm_users = [{"id": "D1", "users": users}]
    app.mpim_users = [{"name": "team", "users": [*users, User({"name": "charlie"})]}]
    html = search(client, "find me")
    assert 'href="/dm/D1/#message-0">DM Alice &amp; Co, bob ·' in html
    assert 'href="/mpim/team/#message-0">Group DM Alice &amp; Co, bob, charlie ·' in html


def test_direct_message_resolves_only_selected_channel_names(tmp_path):
    (tmp_path / "users.json").write_text('[{"id":"U1","name":"alice"}]')
    (tmp_path / "channels.json").write_text(json.dumps([
        {"id": "C1", "name": "general"}, {"id": "C2", "name": "hidden"},
    ]))
    (tmp_path / "dms.json").write_text('[{"id":"D1"}]')
    (tmp_path / "D1").mkdir()
    (tmp_path / "D1" / "day.json").write_text(json.dumps([
        {"ts": "1", "user": "U1", "text": "In <#C1> and <#C2>"},
    ]))
    (tmp_path / "mpims.json").write_text('[{"id":"G1","name":"mpdm-team"}]')
    (tmp_path / "mpdm-team").mkdir()
    (tmp_path / "mpdm-team" / "day.json").write_text(json.dumps([
        {"ts": "2", "user": "U1", "blocks": [{"type": "rich_text", "elements": [
            {"type": "channel", "channel_id": "C1"},
        ]}]},
    ]))
    reader = Reader(Config({"archive": str(tmp_path), "hide_channels": "hidden"}))
    reader.compile_channels()
    dm = reader.compile_dm_messages()["D1"][0]
    assert dm.search_text == "In #general and #C2"
    assert reader.compile_mpim_messages()["mpdm-team"][0].search_text == "#general"


def test_search_distinguishes_slack_markup_from_literal_rich_text():
    msg = message("See <https://hidden.example|docs> with <@U1> and `<@U1>`")
    assert msg.search_text == "See docs with @Alice and <@U1>"
    rich = message("", blocks=[{"type": "rich_text", "elements": [
        {"type": "text", "text": "<@U1> &amp;"},
    ]}])
    assert rich.search_text == "<@U1> &amp;"
