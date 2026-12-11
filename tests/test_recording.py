import io
import json

import pytest

from mcp_replay.recording import (
    FORMAT_VERSION,
    Entry,
    Header,
    RecordingError,
    RecordingWriter,
    entry_from_wire,
    read_recording,
    write_recording,
)

HEADER = '{"mcp_replay": 1, "command": ["srv"], "recorded_at": "2026-01-01T00:00:00Z"}\n'


def write(tmp_path, text):
    p = tmp_path / "rec.jsonl"
    p.write_text(text, encoding="utf-8")
    return p


def test_round_trip(tmp_path):
    header = Header(command=["python", "server.py", "--flag"])
    entries = [
        Entry(0.001, "c2s", msg={"jsonrpc": "2.0", "id": 1, "method": "ping"}),
        Entry(0.002, "s2c", msg={"jsonrpc": "2.0", "id": 1, "result": {"é": "ünïcode"}}),
        Entry(0.003, "s2c", raw="server log line"),
    ]
    p = tmp_path / "rec.jsonl"
    write_recording(p, header, entries)
    got_header, got_entries = read_recording(p)
    assert got_header == header
    assert got_entries == entries


def test_file_is_one_json_object_per_line(tmp_path):
    p = tmp_path / "rec.jsonl"
    write_recording(p, Header(["srv"]), [Entry(0.5, "c2s", msg={"a": [1, 2]})])
    lines = p.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["mcp_replay"] == FORMAT_VERSION
    assert json.loads(lines[1]) == {"t": 0.5, "dir": "c2s", "msg": {"a": [1, 2]}}


def test_writer_flushes_each_line():
    stream = io.StringIO()
    writer = RecordingWriter(stream, Header(["srv"]))
    writer.write(Entry(0.1, "c2s", msg={}))
    assert stream.getvalue().count("\n") == 2


def test_entry_from_wire_parses_json_and_keeps_key_order():
    e = entry_from_wire(1.23456789, "s2c", b'{"z": 1, "a": 2}\r\n')
    assert e.msg == {"z": 1, "a": 2} and list(e.msg) == ["z", "a"]
    assert e.raw is None and e.t == 1.234568


def test_entry_from_wire_keeps_non_json_as_raw():
    e = entry_from_wire(0.0, "s2c", b"Starting server...\n")
    assert e.msg is None and e.raw == "Starting server..."


def test_entry_from_wire_survives_invalid_utf8():
    e = entry_from_wire(0.0, "s2c", b"\xff\xfe oops\n")
    assert e.raw is not None and "oops" in e.raw


def test_blank_lines_and_missing_trailing_newline(tmp_path):
    p = write(tmp_path, HEADER + "\n" + '{"t": 0, "dir": "c2s", "msg": null}')
    _, entries = read_recording(p)
    assert entries == [Entry(0.0, "c2s", msg=None)]


@pytest.mark.parametrize(
    ("body", "error"),
    [
        ("{not json\n", "rec.jsonl:2: invalid JSON"),
        ("[1, 2]\n", "rec.jsonl:2: expected a JSON object"),
        ('{"t": "x", "dir": "c2s", "msg": {}}\n', "'t' must be a number"),
        ('{"t": 0, "dir": "up", "msg": {}}\n', "'dir' must be 'c2s' or 's2c'"),
        ('{"t": 0, "dir": "c2s"}\n', "exactly one of 'msg' or 'raw'"),
        ('{"t": 0, "dir": "c2s", "msg": {}, "raw": "x"}\n', "exactly one of 'msg' or 'raw'"),
        ('{"t": 0, "dir": "c2s", "raw": 5}\n', "'raw' must be a string"),
    ],
)
def test_malformed_entries(tmp_path, body, error):
    p = write(tmp_path, HEADER + body)
    with pytest.raises(RecordingError, match=error):
        read_recording(p)


def test_error_reports_correct_line_number(tmp_path):
    good = '{"t": 0, "dir": "c2s", "msg": {}}\n'
    p = write(tmp_path, HEADER + good + good + "garbage\n")
    with pytest.raises(RecordingError, match=r"rec\.jsonl:4: invalid JSON"):
        read_recording(p)


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("", "empty file"),
        ('{"t": 0, "dir": "c2s", "msg": {}}\n', "missing mcp-replay header"),
        ('{"mcp_replay": 99, "command": []}\n', "unsupported recording format version 99"),
        ('{"mcp_replay": 1, "command": "srv"}\n', "'command' must be a list"),
    ],
)
def test_bad_headers(tmp_path, text, error):
    with pytest.raises(RecordingError, match=error):
        read_recording(write(tmp_path, text))


def test_missing_file(tmp_path):
    with pytest.raises(RecordingError, match="cannot open recording"):
        read_recording(tmp_path / "nope.jsonl")
