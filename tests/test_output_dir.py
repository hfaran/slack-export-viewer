from click.testing import CliRunner

from slackviewer.main import main

ARCHIVE = "tests/testarchive.zip"


def freeze(output_dir, *extra_args):
    return CliRunner().invoke(main, [
        "-z", ARCHIVE, "--html-only", "--no-browser", "-o", str(output_dir), *extra_args,
    ])


def test_html_only_refuses_non_empty_output_dir(tmp_path):
    keep = tmp_path / "keep.txt"
    keep.write_text("not ours")

    result = freeze(tmp_path)

    assert result.exit_code != 0
    assert "not empty" in result.output
    assert keep.read_text() == "not ours"
    assert not (tmp_path / "index.html").exists()


def test_html_only_writes_to_new_output_dir(tmp_path):
    output_dir = tmp_path / "html_output"

    result = freeze(output_dir)

    assert result.exit_code == 0, result.output
    assert (output_dir / "index.html").exists()


def test_html_only_clears_output_dir_when_asked(tmp_path):
    (tmp_path / "keep.txt").write_text("not ours")

    result = freeze(tmp_path, "--delete-all-files-from-target-directory-before-generation")

    assert result.exit_code == 0, result.output
    assert not (tmp_path / "keep.txt").exists()
    assert (tmp_path / "index.html").exists()
