import os
import re
import sys
from itertools import islice

import flask


app = flask.Flask(
    __name__,
    template_folder="templates",
    static_folder="static"
)

SEARCH_PAGE_SIZE = 25


def read_css_file(file_path):
    with open(file_path, 'r') as file:
        return file.read()


def _render_viewer(**context):
    css = None
    if app.no_external_references:
        css = read_css_file(os.path.join(app.static_folder, "viewer.css"))
    return flask.render_template(
        "viewer.html",
        channels=sorted(app.channels),
        groups=sorted(app.groups or {}),
        dm_users=app.dm_users,
        mpim_users=app.mpim_users,
        no_sidebar=app.no_sidebar,
        no_external_references=app.no_external_references,
        viewer_css_contents=css,
        **context,
    )


def _matches(query):
    pattern = re.compile(re.escape(query), re.IGNORECASE)
    # Only visit the conversations already selected by the archive reader.
    for conversations, label, endpoint, key, members in (
        (app.channels, "#", "channel_name", "name", ()),
        (app.groups, "Private channel", "group_name", "name", ()),
        (app.dms, "DM", "dm_id", "id", app.dm_users),
        (app.mpims, "Group DM", "mpim_name", "name", app.mpim_users),
    ):
        participants = {entry[key]: entry["users"] for entry in members}
        for name, messages in (conversations or {}).items():
            for index, message in enumerate(messages):
                text = message.search_text
                match = pattern.search(text)
                if not match:
                    continue
                start, end = match.span()
                yield {
                    "url": flask.url_for(endpoint, **{key: name}, _anchor=f"message-{index}"),
                    "label": label,
                    "name": name,
                    "users": participants.get(name),
                    "message": message,
                    "before": ("…" if start > 80 else "") + text[max(0, start - 80):start],
                    "match": match.group(),
                    "after": text[end:end + 80] + ("…" if end + 80 < len(text) else ""),
                }


@app.post("/search/")
def search():
    if not app.config.get("SEARCH_ENABLED"):
        flask.abort(404)
    query = flask.request.form.get("q", "").strip()
    page = flask.request.form.get("page", 1, type=int)
    if len(query) > 200 or page < 1 or page * SEARCH_PAGE_SIZE >= sys.maxsize:
        flask.abort(400)
    # One extra match tells us whether to offer another page. Don't materialize
    # all hits or write a second copy of the archive to disk.
    start = (page - 1) * SEARCH_PAGE_SIZE
    results = []
    if query:
        results = list(islice(_matches(query), start, start + SEARCH_PAGE_SIZE + 1))
    return _render_viewer(
        query=query,
        results=results[:SEARCH_PAGE_SIZE],
        page=page,
        has_more=len(results) > SEARCH_PAGE_SIZE,
    )


@app.route("/channel/<name>/")
def channel_name(name):
    return _render_viewer(messages=app.channels[name], name=name)


@app.route("/channel/<name>/attachments/<attachment>")
def channel_name_attachment(name, attachment):
    return flask.send_file(os.path.join(app.slack_path, name, "attachments", attachment))


@app.route("/group/<name>/")
def group_name(name):
    return _render_viewer(messages=app.groups[name], name=name)


@app.route("/group/<name>/attachments/<attachment>")
def group_name_attachment(name, attachment):
    return flask.send_file(os.path.join(app.slack_path, name, "attachments", attachment))


@app.route("/dm/<id>/")
def dm_id(id):
    return _render_viewer(messages=app.dms.get(id, []), id=id)


@app.route("/dm/<name>/attachments/<attachment>")
def dm_name_attachment(name, attachment):
    return flask.send_file(os.path.join(app.slack_path, name, "attachments", attachment))


@app.route("/mpim/<name>/")
def mpim_name(name):
    return _render_viewer(messages=app.mpims.get(name, []), name=name)


@app.route("/mpim/<name>/attachments/<attachment>")
def mpim_name_attachment(name, attachment):
    return flask.send_file(os.path.join(app.slack_path, name, "attachments", attachment))


@app.route("/")
def index():
    channels = list(app.channels.keys())
    groups = list(app.groups.keys())
    dms = list(app.dms.keys())
    mpims = list(app.mpims.keys())
    if channels:
        if "general" in channels:
            return channel_name("general")
        else:
            return channel_name(channels[0])
    elif groups:
        return group_name(groups[0])
    elif dms:
        return dm_id(dms[0])
    elif mpims:
        return mpim_name(mpims[0])
    else:
        return "No content was found in your export that we could render."

