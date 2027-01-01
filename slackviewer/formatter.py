import html
import logging
import re
import sys

import emoji
import markdown2

from slackviewer.user import User

# Workaround for ASCII encoding error in Python 2.7
# See https://github.com/hfaran/slack-export-viewer/issues/81
if sys.version_info[0] == 2:
    reload(sys)
    sys.setdefaultencoding('utf8')

# The escape_* functions below leave no raw "<", quote or backtick in text from an export, so
# neither the text itself nor the Markdown step in render_text can turn it into a tag or an attribute.
_LINK = r"<(?P<url>(?:https?|mailto):[^<>\"\s|]+)(?:\|(?P<label>[^<>]*))?>"
_LINK_IN_CODE_PAT = re.compile(_LINK)
_MRKDWN_PAT = re.compile(
    r"```(?P<block>.+?)```|`(?P<code>[^`\n]+)`"
    # Kept as they are, for render_text to look up
    r"|(?P<mention><(?:[@#]\w+(?:\|[^<>\"'`]*)?|!(?P<all>channel|here|everyone)(?:\|@(?P=all))?)>)"
    r"|" + _LINK + r"|[<\"'`]",
    re.DOTALL)
_HREF_PAT = re.compile(r'(\bhref=")([^"]*)(?=")')


def is_script_url(url):
    """Whether following this link could run script, ignoring whitespace as browsers do"""
    url = re.sub(r"[\x00-\x20]", "", html.unescape(url or ""))
    return url.lower().startswith(("javascript:", "vbscript:", "data:"))


def escape_text(text):
    """Escape text that an export stores exactly as typed: rich text elements and names"""
    return html.escape(str(text)).replace("`", "&#96;")


def _as_entities(text, characters):
    return re.sub("[" + re.escape(characters) + "]", lambda m: "&#{};".format(ord(m[0])), text)


def _escape_code(code):
    code = _LINK_IN_CODE_PAT.sub(lambda m: m["label"] or m["url"], code)
    # Also hide the characters that Markdown would format
    return _as_entities(code, "<\"'`*_-[]!\\")


def _escape_mrkdwn_match(match):
    if match["block"]:
        return "<pre>{}</pre>".format(_escape_code(match["block"].strip("\n")))
    if match["code"]:
        return "<code>{}</code>".format(_escape_code(match["code"]))
    if match["mention"]:
        return match["mention"]
    if match["url"]:
        label = match["label"] or _as_entities(match["url"], "_*")
        return '<a href="{}">{}</a>'.format(_as_entities(match["url"], "'`*"), _as_entities(label, "\"'`"))
    return _as_entities(match[0], "<\"'`")


def escape_mrkdwn(text):
    """
    Escape text in Slack's own markup, where an export already escapes &, < and > as typed.
    Links and code become HTML here.
    """
    return _MRKDWN_PAT.sub(_escape_mrkdwn_match, text)


class SlackFormatter(object):
    "This formats messages and provides access to workspace-wide data (user and channel metadata)."

    # Class-level constants for precompilation of frequently-reused regular expressions
    _MENTION_PAT = re.compile(r"<((?:#C|@[UB])\w+)(?:\|([A-Za-z0-9.-_]*))?>")
    _HASHTAG_PAT = re.compile(r"(^| )#[A-Za-z][\w\.\-\_]+( |$)")

    def __init__(self, USER_DATA, CHANNEL_DATA):
        self.__USER_DATA = USER_DATA
        self.__CHANNEL_DATA = CHANNEL_DATA

    def find_user(self, message):
        if message.get("subtype", "").startswith("bot_") and "bot_id" in message and message["bot_id"] not in self.__USER_DATA:
            bot_id = message["bot_id"]
            logging.debug("bot addition for %s", bot_id)
            if "bot_link" in message:
                (bot_url, bot_name) = message["bot_link"].strip("<>").split("|", 1)
            elif "username" in message:
                bot_name = message["username"]
                bot_url = None
            else:
                bot_name = None
                bot_url = None

            self.__USER_DATA[bot_id] = User({
                "user": bot_id,
                "real_name": bot_name,
                "bot_url": bot_url,
                "is_bot": True,
                "is_app_user": True
            })
        user_id = message.get("user") or message.get("bot_id")
        if user_id in self.__USER_DATA:
            return self.__USER_DATA.get(user_id)
        profile = message.get("user_profile")
        if user_id and profile:
            # Not in users.json, but the message itself says who wrote it
            return User({"id": user_id, "name": profile.get("name") or user_id, "profile": profile})
        logging.error("unable to find user in %s", message)

    def find_channel(self, channel_id):
        """Name of the channel, or None if the export doesn't list it"""
        channel = self.__CHANNEL_DATA.get(channel_id)
        return channel["name"] if channel else None

    def _replace_mentions(self, message, *, plain=False):
        message = message.replace("<!channel>", "@channel")
        message = message.replace("<!channel|@channel>", "@channel")
        message = message.replace("<!here>", "@here")
        message = message.replace("<!here|@here>", "@here")
        message = message.replace("<!everyone>", "@everyone")
        message = message.replace("<!everyone|@everyone>", "@everyone")

        # Handle mentions of users, channels and bots (e.g "<@U0BM1CGQY|calvinchanubc> has joined the channel")
        return self._MENTION_PAT.sub(
            lambda match: self._sub_annotated_mention(match, plain), message
        )

    def search_text(self, message):
        """Resolve Slack markup without generating HTML or indexing link targets."""
        def visible(match):
            if match["mention"]:
                return self._replace_mentions(match["mention"], plain=True)
            if match["url"]:
                return match["label"] or match["url"]
            if match["block"] or match["code"]:
                code = match["block"] or match["code"]
                return _LINK_IN_CODE_PAT.sub(lambda m: m["label"] or m["url"], code)
            return match[0]

        return html.unescape(_MRKDWN_PAT.sub(visible, message))

    def render_text(self, message, process_markdown=True):
        """Turn text into HTML. It must already be escaped, by one of the escape_* functions above."""
        message = self._replace_mentions(message)
        # Handle hashtags (that are meant to be hashtags and not headings)
        message = self._HASHTAG_PAT.sub(self._sub_hashtag, message)

        # Introduce unicode emoji
        message = self.slack_to_accepted_emoji(message)
        message = emoji.emojize(message, language='alias')

        message = self.selective_replace(message)


        if process_markdown:
            # Handle bold (convert * * to ** **)
            message = re.sub(r'\*', "**", message)
            # Make sure --- won't wrap the previous line with <h2>
            message = re.sub(r'---', "\\-\\-\\-", message)

            message = markdown2.markdown(
                message,
                extras=[
                    "cuddled-lists",
                    # This gives us <pre> and <code> tags for ```-fenced blocks
                    "fenced-code-blocks",
                    "pyshell"
                ]
            ).strip()
            # Markdown has link syntax of its own
            message = _HREF_PAT.sub(lambda m: m[1] + ("" if is_script_url(m[2]) else m[2]), message)

        # Special handling cases for lists
        message = message.replace("\n\n<ul>", "<ul>")
        message = message.replace("\n<li>", "<li>")

        return message

    def selective_replace(self, text):
        # Render newlines but with exception for code
        result = []
        code_blocks = re.split(r"(```.*?```)", text, flags=re.DOTALL)
        for block in code_blocks:
            if block.startswith("```") and block.endswith("```"):
                result.append(block)
            else:
                result.append(block.replace("\n", "<br>"))
        return "".join(result)


    def slack_to_accepted_emoji(self, message):
        """Convert some Slack emoji shortcodes to more universal versions"""
        # Convert -'s to _'s except for the 1st char (preserve things like :-1:)
        # For example, Slack's ":woman-shrugging:" is converted to ":woman_shrugging:"
        message = re.sub(
            r":([^ <>/:])([^ <>/:]+):",
            lambda x: ":{}{}:".format(x.group(1), x.group(2).replace("-", "_")),
            message
        )

        # https://github.com/Ranks/emojione/issues/114
        message = message.replace(":simple_smile:", ":slightly_smiling_face:")
        return message

    def _sub_annotated_mention(self, matchobj, plain):
        ref_id = matchobj.group(1)[1:]  # drop #/@ from the start, we don't care
        annotation = matchobj.group(2)
        if ref_id.startswith('C'):
            mention_format = "#{}" if plain else "<b>#{}</b>"
            if not annotation:
                channel = self.__CHANNEL_DATA.get(ref_id)
                annotation = escape_text(channel["name"]) if channel else ref_id
        else:
            mention_format = "@{}"
            if not annotation:
                user = self.__USER_DATA.get(ref_id)
                annotation = escape_text(user.display_name) if user else ref_id
        return mention_format.format(annotation)

    def _sub_hashtag(self, matchobj):
        text = matchobj.group(0)

        starting_space = " " if text[0] == " " else ""
        ending_space = " " if text[-1] == " " else ""

        return "{}<b>{}</b>{}".format(
            starting_space,
            text.strip(),
            ending_space
        )
