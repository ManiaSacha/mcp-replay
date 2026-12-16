from mcp_replay.matching import Matcher, build_exchanges, canonical, normalize
from mcp_replay.recording import Entry


def req(t, i, method, params=None):
    msg = {"jsonrpc": "2.0", "id": i, "method": method}
    if params is not None:
        msg["params"] = params
    return Entry(t, "c2s", msg=msg)


def res(t, i, result):
    return Entry(t, "s2c", msg={"jsonrpc": "2.0", "id": i, "result": result})


def note(t, method):
    return Entry(t, "s2c", msg={"jsonrpc": "2.0", "method": method})


def test_normalize():
    assert normalize(None) == {} and normalize({}) == {}
    assert normalize({"a": 1, "_meta": {"progressToken": 5}}) == {"a": 1}
    assert normalize({"a": {"_meta": 1}}) == {"a": {"_meta": 1}}  # top level only
    assert canonical({"b": 1, "a": 2}) == canonical({"a": 2, "b": 1})


def test_pairs_interleaved_and_reused_ids():
    exs = build_exchanges([
        req(0, 1, "a"), req(1, 2, "b"), res(2, 2, "B"), res(3, 1, "A"),
        req(4, 1, "c"), note(5, "notifications/message"), res(6, 1, "C"),
        Entry(7, "s2c", raw="noise"), req(8, 1, "lost"),
    ])
    assert [(e.method, e.response and e.response["result"]) for e in exs] == [
        ("a", "A"), ("b", "B"), ("c", "C"), ("lost", None)]
    assert exs[0].response_t == 3 and len(exs[2].notifications) == 1


def test_string_and_int_ids_are_distinct():
    exs = build_exchanges([req(0, 1, "a"), req(0, "1", "b"), res(1, "1", "B"), res(2, 1, "A")])
    assert [e.response["result"] for e in exs] == ["A", "B"]


def test_consumes_first_unused_then_repeats_last():
    exs = build_exchanges([req(0, 1, "x", {"q": 1}), res(0, 1, "first"),
                           req(0, 2, "x", {"q": 1}), res(0, 2, "second")])
    m = Matcher(exs)
    got = [m.match("x", {"q": 1}).response["result"] for _ in range(4)]
    assert got == ["first", "second", "second", "second"]


def test_initialize_ignores_params():
    m = Matcher(build_exchanges([req(0, 0, "initialize", {"clientInfo": {"name": "a"}}),
                                 res(0, 0, "init")]))
    assert m.match("initialize", {"clientInfo": {"name": "other"}}).response["result"] == "init"


def test_candidates_same_method_first_then_similarity():
    m = Matcher(build_exchanges([
        req(0, 1, "tools/call", {"name": "weather", "arguments": {"city": "Berlin"}}),
        req(0, 2, "tools/call", {"name": "weather", "arguments": {"city": "Paris"}}),
        req(0, 3, "tools/list"),
        req(0, 4, "tools/call", {"name": "weather", "arguments": {"city": "Paris"}}),
    ]))
    cands = m.candidates("tools/call", {"name": "weather", "arguments": {"city": "Pariss"}})
    assert [c[0].params["arguments"]["city"] for c in cands[:2]] == ["Paris", "Berlin"]
    assert cands[2][0].method == "tools/list"
    assert len(cands) == 3  # duplicate Paris request listed once
    assert cands[0][1] > cands[1][1]
