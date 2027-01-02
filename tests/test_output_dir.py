import json
import os
import sys
import zipfile

import pytest
from click.testing import CliRunner

from slackviewer.app import app
from slackviewer.freezer import CustomFreezer
from slackviewer.main import MANIFEST_NAME, STAGING_NAME, main

ARCHIVE = "tests/testarchive.zip"

# Unset every option's environment variable, so the shell running the tests can't change them
CLEAN_ENV = {param.envvar: None for param in main.params if param.envvar}


@pytest.fixture(autouse=True)
def restore_app():
    """Each run leaves its settings and archive on the module-global app; put them back."""
    config, attrs = dict(app.config), dict(vars(app))
    yield
    app.config.clear()
    app.config.update(config)
    for name in set(vars(app)) - set(attrs):
        delattr(app, name)
    vars(app).update(attrs)


def run(*args, archive=ARCHIVE):
    return CliRunner().invoke(main, ["-z", str(archive), "--no-browser", *args], env=CLEAN_ENV)


def freeze(output_dir, *extra_args, archive=ARCHIVE):
    return run("--html-only", "-o", str(output_dir), *extra_args, archive=archive)


def unpacked_archive(tmp_path):
    export = tmp_path / "export"
    with zipfile.ZipFile(ARCHIVE) as archive:
        archive.extractall(export)
    return export


def manifest(output_dir):
    return (output_dir / MANIFEST_NAME).read_text().splitlines()


def test_html_only_refuses_non_empty_output_dir(tmp_path):
    keep = tmp_path / "keep.txt"
    keep.write_text("not ours")

    result = freeze(tmp_path)

    assert result.exit_code != 0
    assert "not empty" in result.output
    assert "keep.txt" in result.output
    assert "4.0.6 or earlier" in result.output
    assert keep.read_text() == "not ours"
    assert not (tmp_path / "index.html").exists()


def test_html_only_writes_to_new_output_dir(tmp_path):
    output_dir = tmp_path / "html_output"

    result = freeze(output_dir)

    assert result.exit_code == 0, result.output
    assert (output_dir / "index.html").exists()
    assert "index.html" in (output_dir / MANIFEST_NAME).read_text().splitlines()


def test_html_only_rebuilds_over_its_own_output(tmp_path):
    output_dir = tmp_path / "html_output"
    assert freeze(output_dir).exit_code == 0
    assert (output_dir / "channel" / "enrique" / "index.html").exists()

    result = freeze(output_dir, "--hide-channels", "enrique")

    assert result.exit_code == 0, result.output
    assert (output_dir / "index.html").exists()
    assert (output_dir / "channel" / "traveling-sailor" / "index.html").exists()
    # The hidden channel's page from the first run is gone, and so is its empty folder
    assert not (output_dir / "channel" / "enrique").exists()
    assert "channel/enrique/index.html" not in (output_dir / MANIFEST_NAME).read_text().splitlines()


def test_html_only_refuses_a_file_added_after_a_build(tmp_path):
    output_dir = tmp_path / "html_output"
    assert freeze(output_dir).exit_code == 0
    (output_dir / "notes.txt").write_text("mine")

    result = freeze(output_dir)

    assert result.exit_code != 0
    assert "notes.txt" in result.output
    assert (output_dir / "notes.txt").read_text() == "mine"


def test_manifest_never_deletes_outside_the_output_dir(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    output_dir = tmp_path / "html_output"
    output_dir.mkdir()
    (output_dir / MANIFEST_NAME).write_text("../outside.txt\n")

    result = freeze(output_dir)

    assert result.exit_code == 0, result.output
    assert outside.read_text() == "keep"


def test_html_only_clears_output_dir_when_asked(tmp_path):
    (tmp_path / "keep.txt").write_text("not ours")
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c.txt").write_text("not ours")
    (tmp_path / "empty").mkdir()

    result = freeze(tmp_path, "--delete-all-files-from-target-directory-before-generation")

    assert result.exit_code == 0, result.output
    assert sorted(os.listdir(tmp_path)) == sorted(["index.html", "channel", "static", MANIFEST_NAME])
    # The next run without the flag is a plain rebuild
    assert freeze(tmp_path).exit_code == 0


def test_clean_flag_needs_html_only(tmp_path):
    result = run("--test", "--delete-all-files-from-target-directory-before-generation")

    assert result.exit_code == 2
    assert "only applies with --html-only" in result.output


def test_html_only_refuses_output_path_that_is_a_file(tmp_path):
    output_file = tmp_path / "out"
    output_file.write_text("a file")

    result = freeze(output_file)

    assert result.exit_code != 0
    assert "is not a directory" in result.output
    assert output_file.read_text() == "a file"


def test_html_only_refuses_empty_output_dir_option():
    result = freeze("")

    assert result.exit_code == 2
    assert "must not be empty" in result.output


@pytest.mark.parametrize("extra_args", [[], ["--delete-all-files-from-target-directory-before-generation"]])
def test_html_only_refuses_output_dir_holding_the_archive(tmp_path, extra_args):
    archive = tmp_path / "export.zip"
    archive.write_bytes(open(ARCHIVE, "rb").read())

    result = CliRunner().invoke(main, [
        "-z", str(archive), "--html-only", "--no-browser", "-o", str(tmp_path), *extra_args,
    ], env=CLEAN_ENV)

    assert result.exit_code != 0
    assert "is inside the output directory" in result.output
    assert archive.exists()


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="needs POSIX permissions as non-root")
def test_html_only_reports_unreadable_output_dir(tmp_path):
    # click itself rejects an unreadable -o, so lock a folder inside it
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        result = freeze(tmp_path)
    finally:
        locked.chmod(0o755)

    assert result.exit_code == 1
    assert "Cannot read output directory" in result.output


def test_html_only_works_with_archive_on_another_drive(tmp_path, monkeypatch):
    # What os.path.commonpath does on Windows for paths on different drives
    def different_drives(paths):
        raise ValueError("Paths don't have the same drive")
    monkeypatch.setattr(os.path, "commonpath", different_drives)

    result = freeze(tmp_path / "html_output")

    assert result.exit_code == 0, result.output
    assert (tmp_path / "html_output" / "index.html").exists()


def test_clean_flag_refused_inside_a_directory_archive(tmp_path):
    export = unpacked_archive(tmp_path)

    result = freeze(export / "enrique", "--delete-all-files-from-target-directory-before-generation",
                    archive=export)

    assert result.exit_code != 0
    assert "is inside the archive directory" in result.output
    assert (export / "enrique" / "2016-01-14.json").exists()
    # A plain build into a fresh folder inside the archive is still fine
    assert freeze(export / "site", archive=export).exit_code == 0


def test_rebuild_after_a_channel_rename_that_only_changes_case(tmp_path):
    export = unpacked_archive(tmp_path)
    output_dir = tmp_path / "html_output"
    assert freeze(output_dir, archive=export).exit_code == 0

    channels = json.loads((export / "channels.json").read_text())
    for channel in channels:
        if channel["name"] == "enrique":
            channel["name"] = "Enrique"
    (export / "channels.json").write_text(json.dumps(channels))
    os.rename(export / "enrique", export / "Enrique")

    result = freeze(output_dir, archive=export)

    assert result.exit_code == 0, result.output
    # On a case-insensitive filesystem the old page's name reaches the page just written
    assert (output_dir / "channel" / "Enrique" / "index.html").exists()
    assert "channel/Enrique/index.html" in manifest(output_dir)
    assert freeze(output_dir, archive=export).exit_code == 0


def test_retry_after_a_build_interrupted_while_writing(tmp_path, monkeypatch):
    build_one = CustomFreezer._build_one
    calls = []

    def interrupted(self, *args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return build_one(self, *args, **kwargs)
    monkeypatch.setattr(CustomFreezer, "_build_one", interrupted)
    output_dir = tmp_path / "html_output"

    assert freeze(output_dir).exit_code != 0
    assert os.listdir(output_dir) == []

    monkeypatch.setattr(CustomFreezer, "_build_one", build_one)
    result = freeze(output_dir)
    assert result.exit_code == 0, result.output
    assert (output_dir / "index.html").exists()


def test_retry_after_a_build_interrupted_while_moving_pages_in(tmp_path, monkeypatch):
    output_dir = tmp_path / "html_output"
    assert freeze(output_dir, "--hide-channels", "enrique").exit_code == 0
    replace = os.replace
    calls = []

    def interrupted(*args, **kwargs):
        calls.append(args)
        # The first call publishes the manifest; stop after one page has moved in
        if len(calls) == 3:
            raise KeyboardInterrupt
        return replace(*args, **kwargs)
    monkeypatch.setattr(os, "replace", interrupted)

    assert freeze(output_dir).exit_code != 0
    assert not (output_dir / STAGING_NAME).exists()

    monkeypatch.setattr(os, "replace", replace)
    result = freeze(output_dir)
    assert result.exit_code == 0, result.output
    assert (output_dir / "channel" / "enrique" / "index.html").exists()
    assert "channel/enrique/index.html" in manifest(output_dir)


def test_build_removes_staging_left_by_a_killed_build(tmp_path):
    output_dir = tmp_path / "html_output"
    assert freeze(output_dir).exit_code == 0
    (output_dir / STAGING_NAME / "channel").mkdir(parents=True)
    (output_dir / STAGING_NAME / "channel" / "index.html").write_text("half a build")

    result = freeze(output_dir)

    assert result.exit_code == 0, result.output
    assert not (output_dir / STAGING_NAME).exists()


@pytest.mark.skipif(sys.platform == "win32", reason="creating links needs extra rights on Windows")
@pytest.mark.parametrize("link", [MANIFEST_NAME, "channel/enrique"])
def test_html_only_refuses_links_in_output_dir(tmp_path, link):
    output_dir = tmp_path / "html_output"
    assert freeze(output_dir).exit_code == 0
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "index.html").write_text("mine")
    target = output_dir / link
    if target.is_dir():
        for page in target.iterdir():
            page.unlink()
        target.rmdir()
        target.symlink_to(elsewhere, target_is_directory=True)
    else:
        target.unlink()
        target.symlink_to(elsewhere / "index.html")

    result = freeze(output_dir)

    assert result.exit_code != 0
    assert link in result.output
    assert (elsewhere / "index.html").read_text() == "mine"
