import webbrowser
import os
import shutil

import click

from slackviewer.app import app
from slackviewer.config import Config
from slackviewer.freezer import CustomFreezer
from slackviewer.reader import Reader


def configure_app(app, config):
    app.debug = config.debug
    app.no_sidebar = config.no_sidebar
    app.no_external_references = config.no_external_references
    if app.debug:
        print("WARNING: DEBUG MODE IS ENABLED!")
    app.config["PROPAGATE_EXCEPTIONS"] = True

    reader = Reader(config)

    app.slack_path = reader.archive_path()
    app.channels = reader.compile_channels(config.channels)
    app.groups = reader.compile_groups()
    app.dms = {}
    app.dm_users = []
    app.mpims = {}
    app.mpim_users = []
    if config.show_dms:
        app.dms = reader.compile_dm_messages()
        app.dm_users = reader.compile_dm_users()
        app.mpims = reader.compile_mpim_messages()
        app.mpim_users = reader.compile_mpim_users()

    reader.warn_not_found_to_hide_channels()

    # remove any empty channels & groups. DM's are needed for now
    # since the application loads the first
    app.channels = {k: v for k, v in app.channels.items() if v}
    app.groups = {k: v for k, v in app.groups.items() if v}


# Lists every file the last --html-only build wrote, so the next build can replace them
MANIFEST_NAME = ".slack-export-viewer-manifest"
CLEAN_FLAG = "--delete-all-files-from-target-directory-before-generation"


def _is_within(path, directory):
    path, directory = os.path.realpath(path), os.path.realpath(directory)
    try:
        return os.path.commonpath([path, directory]) == directory
    except ValueError:  # on Windows, paths on different drives
        return False


def _read_manifest(output_dir):
    try:
        with open(os.path.join(output_dir, MANIFEST_NAME), encoding="utf-8") as manifest:
            return {line.rstrip("\n") for line in manifest if line.strip()}
    except FileNotFoundError:
        return set()


def _raise(error):
    raise error


def _foreign_files(output_dir):
    """Files in output_dir that the last build did not list in its manifest."""
    built = _read_manifest(output_dir)
    foreign = []
    for root, _dirs, files in os.walk(output_dir, onerror=_raise):
        for name in files:
            path = os.path.relpath(os.path.join(root, name), output_dir).replace(os.sep, "/")
            if path != MANIFEST_NAME and path not in built:
                foreign.append(path)
    return sorted(foreign)


def check_output_dir(config):
    """Refuse an --html-only output directory before the archive is read."""
    output_dir = config.output_dir
    if not output_dir:
        raise click.BadParameter("must not be empty.", param_hint="'-o' / '--output-dir'")
    if os.path.exists(output_dir) and not os.path.isdir(output_dir):
        raise click.ClickException("Output path '{}' is not a directory.".format(output_dir))
    if _is_within(config.archive, output_dir):
        raise click.ClickException(
            "The archive '{}' is inside the output directory '{}'. Choose an output directory "
            "that does not contain the archive.".format(config.archive, output_dir))
    if not os.path.isdir(output_dir) or config.delete_all_files_from_target_directory_before_generation:
        return
    try:
        foreign = _foreign_files(output_dir)
    except OSError as error:
        raise click.ClickException("Cannot read output directory '{}': {}".format(output_dir, error))
    if foreign:
        shown = ", ".join(foreign[:5]) + (", ..." if len(foreign) > 5 else "")
        raise click.ClickException(
            "Output directory '{}' is not empty and holds files this tool did not write: {}. "
            "Choose another directory, or pass {} to delete everything in it first. "
            "A directory built by version 4.0.6 or earlier also has to be deleted or cleared "
            "this way once.".format(output_dir, shown, CLEAN_FLAG))


def clear_directory(output_dir):
    try:
        for entry in os.scandir(output_dir):
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)
    except OSError as error:
        raise click.ClickException("Cannot clear output directory '{}': {}".format(output_dir, error))


def remove_stale_files(output_dir, previous, written):
    """Delete files the last build wrote and this one did not, and folders left empty."""
    for stale in previous - written:
        path = os.path.join(output_dir, *stale.split("/"))
        # Anyone can edit the manifest, so never follow it out of the output directory
        if not _is_within(path, output_dir) or not os.path.isfile(path):
            continue
        os.unlink(path)
        parent = os.path.dirname(path)
        while os.path.realpath(parent) != os.path.realpath(output_dir):
            try:
                os.rmdir(parent)
            except OSError:
                break
            parent = os.path.dirname(parent)


def write_manifest(output_dir, written):
    with open(os.path.join(output_dir, MANIFEST_NAME), "w", encoding="utf-8") as manifest:
        manifest.writelines(path + "\n" for path in sorted(written))


@click.command()
@click.option('-p', '--port', default=5000, envvar='SEV_PORT', type=click.INT, help="""\b
    Host port to serve your content on
    Environment var: SEV_PORT (default: 5000)
    """)
@click.option("-z", "--archive", type=click.Path(exists=True), required=True, envvar='SEV_ARCHIVE', help="""\b
    Path to your Slack export archive (.zip file or directory)
    Environment var: SEV_ARCHIVE
    """)
@click.option('-I', '--ip', default='localhost', envvar='SEV_IP', type=click.STRING, help="""\b
    Host IP to serve your content on
    Environment var: SEV_IP (default: localhost)
    """)
@click.option('--no-browser', is_flag=True, default=False, envvar='SEV_NO_BROWSER', help="""\b
    If you do not want a browser to open automatically, set this.
    Environment var: SEV_NO_BROWSER (default: false)
    """)
@click.option('--channels', type=click.STRING, default=None, envvar='SEV_CHANNELS', help="""\b
    A comma separated list of channels to parse.
    Environment var: SEV_CHANNELS (default: None)
    """)
@click.option('--no-sidebar', is_flag=True, default=False, envvar='SEV_NO_SIDEBAR', help="""\b
    Removes the sidebar.
    Environment var: SEV_NO_SIDEBAR (default: false)
    """)
@click.option('--no-external-references', is_flag=True, default=False, envvar='SEV_NO_EXTERNAL_REFERENCES', help="""
    Removes all references to external css/js/images.
    Environment var: SEV_NO_EXTERNAL_REFERENCES (default: false)
    """)
@click.option('--test', is_flag=True, default=False, envvar='SEV_TEST', help="""\b
    Runs in 'test' mode, i.e., this will do an archive extract, but will not start the server, and immediately quit.
              Environment var: SEV_TEST (default: false
    """)
@click.option('--debug', is_flag=True, default=False, envvar='FLASK_DEBUG', help="""\b
    Enable debug mode
    Environment var: FLASK_DEBUG (default: false)
    """)
@click.option("-o", "--output-dir", default="html_output", type=click.Path(),
              envvar='SEV_OUTPUT_DIR', help="""\b
    Output directory for static HTML files.
    Environment var: SEV_OUTPUT_DIR (default: html_output)
    """)
@click.option("--html-only", is_flag=True, default=False, envvar='SEV_HTML_ONLY', help="""\b
    If you want static HTML only, set this.
    Environment var: SEV_HTML_ONLY (default: false)
    """)
@click.option("--delete-all-files-from-target-directory-before-generation", is_flag=True, default=False,
              envvar='SEV_DELETE_ALL_FILES_FROM_TARGET_DIRECTORY_BEFORE_GENERATION', help="""\b
    With --html-only, delete everything in the output directory, including files
    and folders this tool did not create, just before the HTML is written. Without
    it, an output directory holding files from anything but an earlier
    --html-only run is an error.
    Environment var: SEV_DELETE_ALL_FILES_FROM_TARGET_DIRECTORY_BEFORE_GENERATION (default: false)
    """)
@click.option("--since", default=None, type=click.DateTime(formats=["%Y-%m-%d"]), envvar='SEV_SINCE', help="""\b
    Only show messages since this date.
    Environment var: SEV_SINCE (default: None)
    """)
@click.option('--show-dms/--no-show-dms', default=True, envvar='SEV_SHOW_DMS', help="""\b
    Show/Hide direct messages
    Environment var: SEV_SHOW_DMS (default: false)
    """)
@click.option('--thread-note/--no-thread-note', default=True, envvar='SEV_THREAD_NOTE', help="""\b
    Add/don't add 'Thread Reply' to thread messages.
    Environment var: SEV_THREAD_NOTE (default: true)
    """)
@click.option('--skip-channel-member-change', is_flag=True, default=False, envvar='SEV_SKIP_CHANNEL_MEMBER_CHANGE', help="""\b
    Hide channel join/leave messages
    Environment var: SEV_SKIP_CHANNEL_MEMBER_CHANGE (default: false)
    """)
@click.option("--hide-channels", default=None, type=str, envvar="SEV_HIDE_CHANNELS", help="""\b
    Comma separated list of channels to hide.
    Environment var: SEV_HIDE_CHANNELS (default: None)
    """)
def main(**kwargs):
    config = Config(kwargs)
    if not config.archive:
        raise ValueError("Empty path provided for archive")

    clean_output_dir = config.delete_all_files_from_target_directory_before_generation
    if clean_output_dir and not config.html_only:
        raise click.UsageError("{} only applies with --html-only.".format(CLEAN_FLAG))
    if config.html_only:
        check_output_dir(config)
        previous = set() if clean_output_dir else _read_manifest(config.output_dir)

    configure_app(app, config)

    if config.html_only:
        # We need relative URLs, otherwise channel refs do not work
        app.config["FREEZER_RELATIVE_URLS"] = True
        # Frozen-Flask would delete every file it did not just write; stale pages are removed below
        app.config["FREEZER_REMOVE_EXTRA_FILES"] = False

        # Custom subclass of Freezer allows overwriting the output directory
        freezer = CustomFreezer(app)
        freezer.cf_output_dir = config.output_dir

        # This tells freezer about the channel URLs
        @freezer.register_generator
        def channel_name():
            for channel in app.channels:
                yield {"name": channel}

        if clean_output_dir and os.path.isdir(config.output_dir):
            clear_directory(config.output_dir)
        written = {page.path.as_posix() for page in freezer.freeze_yield()}
        remove_stale_files(config.output_dir, previous, written)
        write_manifest(config.output_dir, written)

        if not config.no_browser:
            webbrowser.open("file:///{}/index.html"
                            .format(os.path.abspath(config.output_dir)))

    elif not config.test:
        if not config.no_browser:
            webbrowser.open("http://{}:{}".format(config.ip, config.port))
        app.run(
            host=config.ip,
            port=config.port
        )
