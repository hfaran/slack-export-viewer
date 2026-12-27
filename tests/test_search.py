import pytest

from slackviewer.app import app
from slackviewer.formatter import SlackFormatter
from slackviewer.message import Message
from slackviewer.user import User


def message(text, **fields):
    formatter = SlackFormatter({"U1": User({"name": "Alice"})}, {})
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
