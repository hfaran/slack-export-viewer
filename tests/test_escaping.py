"""Text from an export must never become live HTML or script in the page (#249)."""
import json
import re
import zipfile
from html.parser import HTMLParser
from urllib.parse import urlsplit

import flask
import pytest
from click.testing import CliRunner

from slackviewer.app import app
from slackviewer.cli import cli
from slackviewer.formatter import SlackFormatter
from slackviewer.message import Message
from slackviewer.user import User

PAYLOADS = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "<svg/onload=alert(1)>",
    "</pre></div><script>alert(1)</script>",
    "<!--<img src=x onerror=alert(1)>",
    # Shaped like Slack's own <...> sequences
    "<https://x.com|<img src=x onerror=alert(1)>>",
    "<https://onclick=alert('1')//>",
    "<https://x.com/%20|a onmouseover=alert(1)>",
    '<https://x.com"onmouseover="alert(1)|a>',
    "<!subteam^S1|<script>alert(1)</script>>",
    "<@U1|<script>alert(1)</script>>",
    # Turned into HTML by the Markdown step
    "[a](javascript:alert(1))",
    "[a](java&#115;cript:alert(1))",
    "[a]\n\n[a]: javascript:alert(1)",
    "<javascript:alert(1)|a>",
    '![a" onerror="alert(1)](x)',
    '![a](x "t" onerror="alert(1)")',
    '[a](x "t\\" onclick=\\"alert(1)")',
    '![`" onerror=alert(1) `](x)',
    '[a](`"onclick=alert(1)//`)',
    '[a](x "`" onclick=alert(1) `")',
    '```![a" onerror="alert(1)](x)```',
    "```\n<script>alert(1)</script>\n```",
    "`<script>alert(1)</script>",
]


class LiveContent(HTMLParser):
    """Collects anything in a page that would run script."""

    def __init__(self, page):
        super().__init__()
        self.found = []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "svg", "iframe", "object", "embed"):
            self.found.append(tag)
        for name, value in attrs:
            is_script = re.sub(r"[\x00-\x20]", "", value or "").lower().startswith("javascript:")
            if name.startswith("on") or (name in ("href", "action", "formaction") and is_script):
                self.found.append((tag, name, value))


def message(user_name="alice", **fields):
    formatter = SlackFormatter(
        {"U1": User({"id": "U1", "name": user_name, "profile": {"display_name": user_name}})},
        {"C1": {"id": "C1", "name": "general"}},
    )
    return Message(formatter, {"ts": "1700000000.1", "user": "U1", **fields}, "C1", "test")


def render(msg):
    with app.test_request_context():
        return str(flask.get_template_attribute("util.html", "render_message")(msg))


def rich_text(*elements, kind="rich_text_section"):
    return [{"type": "rich_text", "elements": [{"type": kind, "elements": list(elements)}]}]


def text(value, **fields):
    return {"type": "text", "text": value, **fields}


def section(value, kind="mrkdwn"):
    return {"type": "section", "text": {"type": kind, "text": value}}


PLACES = {
    "plain text": lambda p: dict(text=p),
    "rich text": lambda p: dict(blocks=rich_text(text(p))),
    "styled text": lambda p: dict(blocks=rich_text(text(p, style={"bold": True, "italic": True}))),
    "quote": lambda p: dict(blocks=rich_text(text(p), kind="rich_text_quote")),
    "code block": lambda p: dict(blocks=rich_text(text(p), kind="rich_text_preformatted")),
    "list": lambda p: dict(blocks=[{"type": "rich_text", "elements": [
        {"type": "rich_text_list", "style": "bullet", "elements": rich_text(text(p))[0]["elements"]}]}]),
    "emoji name": lambda p: dict(blocks=rich_text({"type": "emoji", "name": p})),
    "unknown user": lambda p: dict(blocks=rich_text({"type": "user", "user_id": p})),
    "section": lambda p: dict(blocks=[section(p)]),
    "plain_text section": lambda p: dict(blocks=[section(p, "plain_text")]),
    "section field": lambda p: dict(blocks=[{"type": "section", "fields": [{"type": "mrkdwn", "text": p}]}]),
    "header": lambda p: dict(blocks=[{"type": "header", "text": {"type": "plain_text", "text": p}}]),
    "context": lambda p: dict(blocks=[{"type": "context", "elements": [{"type": "mrkdwn", "text": p}]}]),
    "button": lambda p: dict(blocks=[{"type": "actions", "elements": [
        {"type": "button", "text": {"type": "plain_text", "text": p}}]}]),
    "unsupported block": lambda p: dict(blocks=[{"type": "actions", "elements": [{"type": "x", "text": p}]}]),
    "image": lambda p: dict(blocks=[
        {"type": "image", "image_url": p + "'", "alt_text": p + "'", "title": {"text": p + "' onload='alert(1)"}}]),
    "context image": lambda p: dict(blocks=[{"type": "context", "elements": [
        {"type": "image", "image_url": p, "alt_text": "' onload='alert(1)"}]}]),
    "attachment": lambda p: dict(text="m", attachments=[{
        "title": p, "text": p, "pretext": p, "footer": p, "author_name": p, "fields": [{"title": p, "value": p}]}]),
    "attachment markdown": lambda p: dict(text="m", attachments=[{
        "title": p, "text": p, "fields": [{"title": p, "value": p}], "mrkdwn_in": ["text", "fields"]}]),
    "file": lambda p: dict(text="m", files=[{"title": p, "url_private": p}]),
}


@pytest.mark.parametrize("payload", PAYLOADS)
@pytest.mark.parametrize("place", PLACES)
def test_export_text_never_runs(place, payload):
    html = render(message(**PLACES[place](payload)))
    assert LiveContent(html).found == []


@pytest.mark.parametrize("fields", [
    dict(text="<@U1>"),
    dict(blocks=rich_text({"type": "user", "user_id": "U1"})),
])
def test_user_names_are_escaped(fields):
    html = render(message(user_name="<script>alert(1)</script>", **fields))
    assert LiveContent(html).found == []


@pytest.mark.parametrize("url", ["javascript:alert(1)", " JaVa\tScript:alert(1)"])
def test_unsafe_attachment_and_file_links_are_dropped(url):
    html = render(message(
        text="m",
        attachments=[{"title": "t", "title_link": url, "author_name": "a", "author_link": url,
                      "from_url": url, "image_url": "https://x.com/i.png"}],
        files=[{"title": "f", "url_private": url}],
    ))
    assert LiveContent(html).found == []


def test_file_links_are_kept():
    for url in ("https://files.slack.com/a.png", "attachments/a.png"):
        assert f'href="{url}"' in render(message(text="m", files=[{"title": "f", "url_private": url}]))


def test_local_attachment_with_hash_in_filename(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "slack_path", str(tmp_path), raising=False)
    folder = tmp_path / "general" / "attachments"
    folder.mkdir(parents=True)
    (folder / "MyTest#file.pdf").write_bytes(b"attachment")
    html = render(message(text="m", files=[{"title": "f", "url_private": "attachments/MyTest#file.pdf"}]))
    href = re.search(r'href="(attachments/[^"]+)"', html)[1]
    # A browser sends only the path, leaving any fragment behind.
    with app.test_client().get("/channel/general/" + urlsplit(href).path) as response:
        assert response.status_code == 200
        assert response.data == b"attachment"


def test_local_thumbnail_and_existing_urls():
    html = render(message(text="m", files=[{
        "title": "f", "url_private": "attachments/a%23b.png", "thumb_360": "./attachments/small#a.png",
    }]))
    assert 'src="./attachments/small%23a.png"' in html
    assert 'href="attachments/a%23b.png"' in html
    url = "https://files.slack.com/a.pdf#page=2"
    assert f'href="{url}"' in render(message(text="m", files=[{"title": "f", "url_private": url}]))


def test_local_attachment_preview_links():
    html = render(message(text="m", attachments=[{
        "title_link": "attachments/title#1.png", "from_url": "attachments/full#1.png",
        "image_url": "attachments/preview#1.png",
    }]))
    assert 'href="attachments/title%231.png"' in html
    assert 'href="attachments/full%231.png"' in html
    assert 'src="attachments/preview%231.png"' in html


def test_escaped_text_is_shown_as_typed():
    # Rich text is stored as typed, everything else with &, < and > already escaped
    assert "a &lt;b&gt; &amp;amp; c" in message(blocks=rich_text(text("a <b> &amp; c"))).msg
    assert "a &lt;b&gt; &amp; c" in message(text="a &lt;b&gt; &amp; c").msg
    assert "a &lt;b&gt; &amp; c" in message(blocks=[section("a &lt;b&gt; &amp; c")]).msg


def test_missing_name_does_not_hide_the_message():
    assert "hi " in render(message(user_name=None, blocks=rich_text(text("hi "), {"type": "user", "user_id": "U1"})))


def test_rich_text_backticks_do_not_double_escape():
    assert "&amp;lt;" not in message(blocks=rich_text(text("`a < b`"))).msg


def test_code_block_renders_the_same_every_time():
    msg = message(blocks=rich_text(text("a_b < c_d"), kind="rich_text_preformatted"))
    assert msg.msg == msg.msg == "<pre>a&#95;b &lt; c&#95;d</pre>"


@pytest.mark.parametrize("source, expected", [
    ("<https://x.com/a_b_c>", '<a href="https://x.com/a_b_c">https://x.com/a&#95;b&#95;c</a>'),
    ("<https://x.com|label>", '<a href="https://x.com">label</a>'),
    ("<https://x.com/a%20b?c=1&amp;d=2|two words>", '<a href="https://x.com/a%20b?c=1&amp;d=2">two words</a>'),
    ("<mailto:a@x.com|a@x.com>", '<a href="mailto:a@x.com">a@x.com</a>'),
    ("<@U1> in <#C1>", "@alice in <b>#general</b>"),
    ("<#C9|other> <!here> <!channel|@channel>", "<b>#other</b> @here @channel"),
    ("*bold*", "<strong>bold</strong>"),
    ("[docs](https://x.com)", '<a href="https://x.com">docs</a>'),
])
@pytest.mark.parametrize("make", [lambda t: message(text=t), lambda t: message(blocks=[section(t)])])
def test_slack_formatting_still_works(make, source, expected):
    assert expected in make(source).msg


@pytest.mark.parametrize("source, expected", [
    ("`curl <https://x.com|x.com>`", "<code>curl x.com</code>"),
    ("run `a &lt; *b*` now", "run <code>a &lt; &#42;b&#42;</code> now"),
    ("```\nif a &lt; b:\n    c_d\n```", "<pre>if a &lt; b:<br>    c&#95;d</pre>"),
])
def test_code_in_plain_text(source, expected):
    assert expected in message(text=source).msg


@pytest.mark.parametrize("mrkdwn_in", [[], ["text"]])
def test_attachment_text_is_rendered_as_html(mrkdwn_in):
    html = render(message(text="m", attachments=[{"text": "see <https://x.com|docs>", "mrkdwn_in": mrkdwn_in}]))
    assert 'see <a href="https://x.com">docs</a>' in html


def test_single_file_export_never_runs(tmp_path, monkeypatch):
    bad = "<script>alert(1)</script>"
    archive = tmp_path / "export"
    (archive / "general").mkdir(parents=True)
    (archive / "users.json").write_text(json.dumps([{"id": "U1", "name": bad, "profile": {"email": bad}}]))
    (archive / "channels.json").write_text(json.dumps([{"id": "C1", "name": "general", "members": []}]))
    (archive / "general" / "2023-11-14.json").write_text(json.dumps([
        {"type": "message", "user": "U1", "ts": f"170000000{i}.1", **place(bad)}
        for i, place in enumerate(PLACES.values())
    ]))
    template = tmp_path / "custom.html"
    template.write_text("<style>{{ css }}</style>{% for c in channels %}{% for m in c.messages %}"
                        "{{ m.username }}{{ m.msg }}{% endfor %}{% endfor %}")
    monkeypatch.chdir(tmp_path)

    for args in ([], ["--template", str(template)]):
        result = CliRunner().invoke(cli, ["export", *args, str(archive)])
        assert result.exit_code == 0, result.output
        html = (tmp_path / "export.html").read_text(encoding="utf-8")
        assert LiveContent(html).found == []
        assert "&lt;script&gt;alert(1)" in html
        assert "<b>&lt;script&gt;" in html
        # The stylesheet is ours, so it must not be escaped
        assert "font-family: 'Lato', sans-serif" in html
