import csv
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Thread
from urllib.parse import urlencode

import pytest

from app import MAX_BYTES, make_server
from src.collector import BaseSourceFetcher, DATA, FIELDS, LocalHtmlFixtureFetcher, parse_csv
from src.pipeline import Pipeline, validate

SAMPLE = (DATA / "batch_upload.csv").read_text(encoding="utf-8")
HEADER = ",".join(FIELDS) + "\n"
VALID = ["2026-12-09", "DT-100", "临港东站", "1", "75", "14"]


@pytest.fixture
def store(tmp_path):
    return Pipeline(tmp_path)


@pytest.fixture
def api(tmp_path):
    with make_server(tmp_path) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()

        def send(path, body=None, mime="text/csv", expected=200):
            conn = HTTPConnection(*server.server_address, timeout=5)
            try:
                if isinstance(body, str):
                    body = body.encode()
                conn.request("GET" if body is None else "POST", path, body, {"Content-Type": mime})
                response = conn.getresponse()
                raw = response.read()
                assert response.status == expected, raw[:200]
                if response.headers.get_content_type() == "application/json":
                    return json.loads(raw)
                return raw
            finally:
                conn.close()

        try:
            yield send
        finally:
            server.shutdown()
            thread.join()


def test_html_feed():
    rows = LocalHtmlFixtureFetcher().fetch()
    assert len(rows) == 56
    assert rows[0] == (2, ["2026-12-01", "DT-101", "临港东站", "1", "43", "79"])
    assert all(len(row) == 6 for _, row in rows)


def test_custom_source_uses_same_validation_and_views(tmp_path):
    class Fixture(BaseSourceFetcher):
        def fetch(self):
            return [(1, VALID), (2, VALID), (3, VALID[:-1])]

    with make_server(tmp_path, fetcher=Fixture()) as server:
        assert server.store.summary()["status"] == {"normal": 0, "alert": 1, "offline": 0}
        with server.store.connection() as db:
            results = db.execute("SELECT result FROM audit ORDER BY line")
            assert [row[0] for row in results] == ["inserted", "duplicates", "rejected"]


def test_html_ignores_other_table_and_handles_markup(tmp_path):
    page = tmp_path / "feed.html"
    page.write_text('<table><tr><td>skip</td></tr></table><table id="readings">'
                    + '<tr><th>' + '</th><th>'.join(FIELDS) + '</th></tr>'
                    + '<tr><td>A&amp;<b>B</b></td></tr></table>', encoding="utf-8")
    assert LocalHtmlFixtureFetcher(page).fetch() == [(2, ["A&B"])]


def test_missing_table(tmp_path):
    page = tmp_path / "feed.html"
    page.write_text("<p>empty</p>", encoding="utf-8")
    with pytest.raises(ValueError):
        LocalHtmlFixtureFetcher(page).fetch()


def test_csv_bom_and_line_numbers():
    rows = parse_csv("\ufeff" + SAMPLE.replace("\n", "\r\n"))
    assert len(rows) == 12
    assert rows[4][0] == 6
    assert rows[4][1][2] == ""


@pytest.mark.parametrize("text", ["", HEADER, "a,b\n1,2", HEADER + '"not closed', HEADER.replace('site', 'device') + SAMPLE])
def test_invalid_csv_aborts_batch(store, text):
    with pytest.raises(ValueError):
        store.import_csv(text)
    assert store.summary()["kpi"]["total"] == 56


@pytest.mark.parametrize("index,value", [
    (0, "2026-02-29"), (0, "20261209"), (1, ""), (1, "=ABC"), (2, " "),
    (3, "yes"), (3, "0"), (4, "151"), (4, "NaN"), (5, "-1"), (5, "2.5"),
])
def test_invalid_cell(index, value):
    row = VALID.copy()
    row[index] = value
    with pytest.raises(ValueError):
        validate(row)


def test_short_row_then_valid_row(store):
    result = store.import_csv(HEADER + 'a,b\n' + ','.join(VALID))
    assert result["inserted"] == 1
    assert result["rejected"][0]["line"] == 2
    assert store.records("alert", "DT-100")["total"] == 1


def test_aggregate_views(store):
    summary = store.summary()
    assert summary["status"] == {"normal": 44, "alert": 8, "offline": 4}
    assert summary["kpi"]["kwh"] == 5893
    assert summary["kpi"]["alert_rate"] == 14.3
    assert len(summary["alerts"]) == 8
    assert summary["sites"][0]["site"] == "北岸一站"
    assert sum(day["kwh"] for day in summary["daily"]) == 5893
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM exceptions").fetchone()[0] == 12


def test_import_and_snapshots(store, tmp_path):
    result = store.import_csv(SAMPLE)
    assert (result["inserted"], result["duplicates"]) == (8, 2)
    assert [item["line"] for item in result["rejected"]] == [6, 10]
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert summary == store.summary()
    assert summary["status"] == {"normal": 48, "alert": 11, "offline": 5}
    assert summary["kpi"]["alert_rate"] == 17.2
    assert summary["kpi"]["kwh"] == 6982
    assert sum(site["kwh"] for site in summary["sites"]) == 6982
    assert summary["daily"][-1]["alerts"] == 3
    with (tmp_path / "rejected.csv").open(encoding="utf-8-sig") as file:
        assert [item["device"] for item in csv.DictReader(file)] == ["DT-104", "DT-106"]


def test_replay_and_restart_audit(store, tmp_path):
    store.import_csv(SAMPLE)
    again = Pipeline(tmp_path)
    before = again.summary()
    result = again.import_csv(SAMPLE)
    assert (result["inserted"], result["duplicates"]) == (0, 10)
    assert again.summary() == before
    with again.connection() as db:
        assert db.execute("SELECT count(*) FROM audit WHERE result='duplicates'").fetchone()[0] == 68
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_failure_rolls_back_rows_and_audit(store):
    with pytest.raises(sqlite3.IntegrityError):
        store.ingest([(2, VALID), (2, VALID)], "csv")
    assert store.records(q="DT-100")["total"] == 0
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM batches").fetchone()[0] == 1


def test_busy_port_uses_another_loopback_port(tmp_path):
    with make_server(tmp_path / "first") as first:
        with make_server(tmp_path / "second", first.server_port) as second:
            assert second.server_address[0] == "127.0.0.1"
            assert second.server_port != first.server_port


def test_health_and_files(api):
    assert api("/health") == {"ok": True}
    assert b"dashboard.js" in api("/")
    assert api("/sample.csv").decode() == SAMPLE
    assert api("/missing", expected=404)["error"]


def test_chinese_search_and_status(api):
    params = urlencode({"q": " 北岸 ", "status": "alert"})
    results = api("/api/records?" + params)
    assert results["total"] > 0
    assert all(row["site"] == "北岸一站" and row["status"] == "alert" for row in results["items"])


def test_literal_and_case_insensitive_search(api):
    assert api("/api/records?q=dt-106")["total"] == 7
    assert api("/api/records?q=%25")["total"] == 0
    assert api("/api/records?q=_")["total"] == 0


def test_page_clamping_and_empty_filters(api):
    result = api("/api/records?q=&status=&page=999&page_size=10")
    assert (result["page"], result["pages"], len(result["items"])) == (6, 6, 6)
    empty = api("/api/records?q=missing&page=2")
    assert empty["items"] == [] and empty["page"] == 1


@pytest.mark.parametrize("query", ["status=bad", "page=-1", "page_size=0", "page_size=101", "page=abc", "q=%ff"])
def test_bad_query(api, query):
    assert api("/api/records?" + query, expected=400)["error"]


def test_api_import_and_repeat(api):
    result = api("/api/import", "\ufeff" + SAMPLE)
    assert (result["inserted"], result["duplicates"], len(result["rejected"])) == (8, 2, 2)
    repeat = api("/api/import", json.dumps({"csv": SAMPLE}), "application/json")
    assert repeat["duplicates"] == 10
    assert api("/api/summary")["kpi"]["total"] == 64
    assert api("/api/records?status=alert&q=DT-105")["items"][0]["temp_c"] == 75


def test_simultaneous_uploads(api):
    with ThreadPoolExecutor(2) as pool:
        reports = list(pool.map(lambda text: api("/api/import", text), [SAMPLE, SAMPLE]))
    assert sorted(item["inserted"] for item in reports) == [0, 8]
    assert api("/api/summary")["kpi"]["total"] == 64


def test_bom_export_all_filtered_pages(api):
    query = urlencode({"q": "松湖", "status": "normal", "page_size": 1})
    raw = api("/api/export.csv?" + query)
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert len(rows) == api("/api/records?" + query)["total"] > 1
    assert all(row["site"] == "松湖西站" and row["status"] == "normal" for row in rows)


@pytest.mark.parametrize("raw,mime,code", [
    (b"\xff", "text/csv", 400), (b"", "text/csv", 400), (b"{}", "application/json", 400),
    (b"{", "application/json", 400), (b"x", "text/html", 415),
    (b"x" * (MAX_BYTES + 1), "text/csv", 413),
])
def test_bad_import(api, raw, mime, code):
    assert api("/api/import", raw, mime, code)["error"]
    assert api("/api/summary")["kpi"]["total"] == 56
