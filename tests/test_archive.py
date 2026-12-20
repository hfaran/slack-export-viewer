import hashlib
import io
import zipfile
from os import path

import pytest

import slackviewer
from slackviewer import archive
from slackviewer.utils.six import to_bytes


def test_SHA1_file():
    filepath = path.join("tests", "testarchive.zip")
    version = to_bytes(slackviewer.__version__)

    def SHA1_file(filepath, extra=b''):
        """The original unoptimized method (reads whole file instead of chunks)"""
        with io.open(filepath, 'rb') as f:
            return hashlib.sha1(f.read() + extra).hexdigest()

    expected = SHA1_file(filepath, version)
    actual = archive.SHA1_file(filepath, version)
    assert actual == expected


def _write_zip(filepath, name, raw_name=None):
    """
    Writes a zip with one file named `name`. With `raw_name`, the name is
    stored as these exact bytes, without the UTF-8 flag.
    """
    placeholder = "x" * len(raw_name) if raw_name is not None else name
    with zipfile.ZipFile(filepath, "w") as zf:
        zf.writestr(placeholder + "/2020-01-01.json", "[]")
    if raw_name is not None:
        with io.open(filepath, "rb") as f:
            data = f.read()
        with io.open(filepath, "wb") as f:
            f.write(data.replace(placeholder.encode(), raw_name))


@pytest.mark.parametrize("name, raw_name, expected", [
    ("general", None, "general"),
    # Names with the UTF-8 flag are decoded correctly by zipfile.
    ("\u65e5\u672c\u8a9e", None, "\u65e5\u672c\u8a9e"),
    ("a\u202fb", None, "a\u202fb"),
    # UTF-8 bytes without the flag come out of zipfile as cp437.
    (None, "\u65e5\u672c\u8a9e".encode("utf-8"), "\u65e5\u672c\u8a9e"),
    (None, "caf\u00e9".encode("utf-8"), "caf\u00e9"),
    # A real cp437 name is not valid UTF-8 and stays as it is.
    (None, b"caf\x82", "caf\u00e9"),
])
def test_extract_archive_filenames(tmp_path, monkeypatch, name, raw_name, expected):
    monkeypatch.setattr(archive, "SLACKVIEWER_TEMP_PATH", str(tmp_path / "tmp"))
    filepath = str(tmp_path / "export.zip")
    _write_zip(filepath, name, raw_name)

    extracted = archive.extract_archive(filepath)

    assert path.isfile(path.join(extracted, expected, "2020-01-01.json"))
