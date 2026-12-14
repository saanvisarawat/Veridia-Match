import json
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest

from veridia_match import Requirement, match
from veridia_match.server import serve


@pytest.fixture(scope="module")
def url(ds):
    httpd = serve("127.0.0.1", 0, ds, client=None)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def call(url, path, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url + path, data=data, method="POST" if data is not None else "GET", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read()) if r.headers["Content-Type"].startswith("application/json") else r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


BUYER = {"materials": "aluminium", "processes": "CNC machining", "certifications": "ISO 9001", "quantity": 1000, "max_lead_weeks": 6}


def test_health_page_and_vocab(url):
    assert call(url, "/health")[1]["manufacturers"] == 1000
    status, html = call(url, "/")
    assert status == 200 and "Find manufacturers" in html
    assert "aluminium" in call(url, "/vocab")[1]["materials"]


def test_match_endpoint(url):
    status, body = call(url, "/match", BUYER)
    assert status == 200 and body["total_matching"] == 33 and body["provenance"]["as_of"] == "2026-12-12"


@pytest.mark.parametrize("raw", [b"{not json", b"\xff\xfe", b"null", b"[]", b'{"quantity": -1}'])
def test_garbage_gets_422_with_hints_never_500(url, raw):
    status, body = call(url, "/match", raw=raw)
    assert status == 422 and body["issues"]


def test_oversized_body_rejected(url):
    status, body = call(url, "/match", raw=b'{"x":"' + b"a" * 70000 + b'"}')
    assert status == 422


def test_unknown_route_404(url):
    assert call(url, "/nope")[0] == 404


def test_ask_in_plain_english_and_change_of_mind(url):
    s1, a = call(url, "/ask", {"text": "3000 aluminium CNC parts, ISO 9001, within 6 weeks"})
    s2, b = call(url, "/ask", {"text": "3000 aluminium CNC parts, ISO 9001, within 10 weeks", "previous": a["requirement"]})
    assert s1 == s2 == 200 and b["diff"]["requirement_changes"]["max_lead_weeks"] == [6, 10]
    assert b["result"]["total_matching"] > a["result"]["total_matching"]


def test_refine_endpoint(url):
    status, body = call(url, "/refine", {"requirement": BUYER, "changes": {"max_lead_weeks": 8}})
    assert status == 200 and body["diff"]["total_matching"][0] == 33 and body["diff"]["total_matching"][1] > 33


def test_match_many_endpoint(url):
    b = {"label": "B", "materials": "stainless steel", "processes": "sheet metal", "certifications": "ISO 9001", "quantity": 1500, "max_lead_weeks": 6}
    status, body = call(url, "/match-many", [{**BUYER, "label": "A"}, b])
    assert status == 200 and body["coordination"][0]["awarded_to"] == ["B"]


def test_many_buyers_at_once_each_get_their_own_correct_answer(url, ds):
    """60 simultaneous requests of 6 different kinds must equal the answers computed one by one."""
    kinds = [dict(BUYER, max_lead_weeks=w, quantity=q) for w in (4, 6, 9) for q in (500, 4000)]
    expected = [json.dumps(match(Requirement.from_dict(k), ds), sort_keys=True) for k in kinds]

    def one(i):
        s, body = call(url, "/match", kinds[i % 6])
        return s, json.dumps(body, sort_keys=True), i % 6

    with ThreadPoolExecutor(max_workers=30) as pool:
        results = list(pool.map(one, range(60)))
    assert all(s == 200 for s, _, _ in results)
    assert all(body == expected[k] for _, body, k in results)


# ---------------------------------------------------------------- dataset version + live coordination
def test_every_answer_names_the_dataset_version(url, ds):
    _, body = call(url, "/match", BUYER)
    assert body["provenance"]["dataset_sha"] == ds.sha == call(url, "/health")[1]["dataset"]


A = {**BUYER, "label": "live-A"}
B = {"label": "live-B", "materials": "stainless steel", "processes": "sheet metal", "certifications": "ISO 9001", "quantity": 1500, "max_lead_weeks": 6}


def fresh_server(ds, book):
    httpd = serve("127.0.0.1", 0, ds, client=None, book=book)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def test_separate_calls_are_coordinated_when_labelled(ds):
    from veridia_match.active import ActiveBook
    httpd, u = fresh_server(ds, ActiveBook())
    try:
        first = call(u, "/match", A)[1]
        assert first["provenance"]["coordinated_with"] == [] and "coordination" not in first
        second = call(u, "/match", B)[1]                       # B arrives later, in a separate request
        assert second["provenance"]["coordinated_with"] == ["live-A"]
        assert second["coordination"][0]["manufacturer_id"] == "VM1006" and second["coordination"][0]["awarded_to"] == ["live-B"]
        again = call(u, "/match", A)[1]                         # A asks again: sees the same conflict, and B is still protected
        assert again["provenance"]["coordinated_with"] == ["live-B"] and again["coordination"][0]["deferred"] == ["live-A"]
        assert [m["id"] for m in second["matches"]] == ["VM1006"]
        assert call(u, "/active")[1]["active_labels"] == ["live-A", "live-B"]
    finally:
        httpd.shutdown()


def test_unlabelled_requests_stay_pure_and_unaffected(ds):
    from veridia_match.active import ActiveBook
    httpd, u = fresh_server(ds, ActiveBook())
    try:
        call(u, "/match", B)
        pure = call(u, "/match", BUYER)[1]
        assert pure["provenance"]["coordinated_with"] == [] and pure["total_matching"] == 33
    finally:
        httpd.shutdown()


def test_active_requests_expire_and_can_be_replaced():
    from veridia_match.active import ActiveBook
    now = [0.0]
    book = ActiveBook(ttl=10, cap=3, clock=lambda: now[0])
    r = lambda label, q=1000: Requirement.from_dict({**BUYER, "label": label, "quantity": q})
    assert [x.label for x in book.submit(r("a"))] == ["a"]
    now[0] = 5
    assert sorted(x.label for x in book.submit(r("b"))) == ["a", "b"]
    now[0] = 11                                                 # "a" has expired, "b" has not
    assert [x.label for x in book.submit(r("c"))] == ["b", "c"]
    assert [x.quantity for x in book.submit(r("c", 2000)) if x.label == "c"] == [2000]   # same label replaces
    for i in range(5):
        book.submit(r(f"x{i}"))
    assert len(book.labels()) == 3                              # capped: oldest dropped


def test_many_labelled_buyers_at_once_never_crash_and_stay_consistent(ds):
    from veridia_match.active import ActiveBook
    httpd, u = fresh_server(ds, ActiveBook())
    try:
        def one(i):
            body = A if i % 2 == 0 else B
            s, r = call(u, "/match", body)
            return s, r["matches"][0]["id"] if "matches" in r else None, body["label"]
        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(one, range(60)))
        assert all(s == 200 for s, _, _ in results)
        assert {top for _, top, lab in results if lab == "live-B"} == {"VM1006"}      # B always keeps its only option
        final = call(u, "/match", A)[1]
        assert final["coordination"][0]["manufacturer_id"] == "VM1006" and final["coordination"][0]["deferred"] == ["live-A"]
    finally:
        httpd.shutdown()


# ---------------------------------------------------------------- review findings: web page path, crashes
@pytest.mark.parametrize("field", ["priority", "quantity", "materials", "as_of", "top_n", "label", "max_lead_weeks"])
def test_odd_json_values_never_give_http_500(url, field):
    for v in [[], {}, None, True, "x" * 300, [[]], {"a": [1]}, 1e308]:
        status, body = call(url, "/match", {**BUYER, field: v})
        assert status in (200, 422), (field, v, status, body)


def test_the_web_page_path_ask_is_coordinated_too(ds):
    from veridia_match.active import ActiveBook
    httpd, u = fresh_server(ds, ActiveBook())
    try:
        a = call(u, "/ask", {"text": "1000 aluminium CNC parts, ISO 9001, within 6 weeks", "label": "tab-A"})[1]
        b = call(u, "/ask", {"text": "1500 stainless steel sheet metal parts, ISO 9001, within 6 weeks", "label": "tab-B"})[1]
        assert a["result"]["provenance"]["coordinated_with"] == []
        assert b["result"]["provenance"]["coordinated_with"] == ["tab-A"]
        assert b["result"]["coordination"][0]["manufacturer_id"] == "VM1006" and b["result"]["coordination"][0]["awarded_to"] == ["tab-B"]
        pure = call(u, "/ask", {"text": "1500 stainless steel sheet metal parts, ISO 9001, within 6 weeks"})[1]
        assert pure["result"]["provenance"]["coordinated_with"] == []                 # no label: pure
    finally:
        httpd.shutdown()


def test_the_web_page_shows_the_score_breakdown_confirmations_misses_and_coordination():
    from veridia_match.server import PAGE
    for needle in ("score_breakdown", "needs_confirmation", "near_misses", "coordination", "dataset_sha", "label:label"):
        assert needle in PAGE
