"""Validate device days and derive the dashboard and file snapshots from SQLite."""

import csv
import io
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from threading import Lock

from .collector import FIELDS, LocalHtmlFixtureFetcher, parse_csv

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    date TEXT NOT NULL, device TEXT NOT NULL, site TEXT NOT NULL,
    online INTEGER NOT NULL CHECK(online IN (0, 1)),
    temp_c INTEGER NOT NULL, kwh INTEGER NOT NULL CHECK(kwh >= 0),
    status TEXT GENERATED ALWAYS AS (
        CASE WHEN online = 0 THEN 'offline' WHEN temp_c >= 75 THEN 'alert' ELSE 'normal' END
    ) STORED,
    PRIMARY KEY(date, device)
);
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, created_utc TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS audit (
    batch INTEGER REFERENCES batches(id), line INTEGER, device TEXT, date TEXT,
    result TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(batch, line)
);
CREATE VIEW IF NOT EXISTS by_site AS
    SELECT site, count(*) AS total, sum(kwh) AS kwh, sum(status='alert') AS alerts,
           round(100.0 * avg(status='alert'), 1) AS alert_rate FROM readings GROUP BY site;
CREATE VIEW IF NOT EXISTS by_status AS
    SELECT status, count(*) AS total FROM readings GROUP BY status;
CREATE VIEW IF NOT EXISTS exceptions AS
    SELECT * FROM readings WHERE status <> 'normal';
CREATE VIEW IF NOT EXISTS daily AS
    SELECT date, count(*) AS total, sum(kwh) AS kwh, sum(status='offline') AS offline,
           sum(status='alert') AS alerts, round(100.0 * avg(status='alert'), 1) AS alert_rate
    FROM readings GROUP BY date;
CREATE VIEW IF NOT EXISTS kpi AS
    SELECT count(*) AS total, count(DISTINCT device) AS devices, count(DISTINCT site) AS stations,
           min(date) AS first_day, max(date) AS last_day, coalesce(sum(kwh),0) AS kwh,
           count(*) FILTER (WHERE status='offline') AS offline,
           count(*) FILTER (WHERE status='alert') AS alerts,
           coalesce(round(100.0 * avg(status='alert'), 1),0) AS alert_rate FROM readings;
"""
DEVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
SITE = re.compile(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff _-]{0,31}")
LABELS = {"normal": "正常", "alert": "告警", "offline": "离线"}


def integer(value, label, low, high):
    number = int(value) if re.fullmatch(r"-?[0-9]{1,7}", value) else None
    if low == 0 and number is not None and number < 0:
        raise ValueError(f"{label}不能为负数")
    if number is None or not low <= number <= high:
        raise ValueError(f"{label}需为 {low} 至 {high} 的整数")
    return number


def validate(cells):
    if len(cells) != len(FIELDS):
        raise ValueError("需要 6 列，请核对分隔符")
    day, device, site, online, temp, energy = (c.strip() for c in cells)
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except ValueError:
        raise ValueError("日期需为有效的 YYYY-MM-DD") from None
    if not DEVICE.fullmatch(device):
        raise ValueError("设备编号缺失或格式错误")
    if not SITE.fullmatch(site):
        raise ValueError("站点名称缺失或格式错误")
    if online not in ("0", "1"):
        raise ValueError("在线标记需为 0 或 1")
    temp = integer(temp, "温度", -50, 150)
    energy = integer(energy, "用电量", 0, 1000000)
    if online == "0" and (temp or energy):
        raise ValueError("离线时温度和用电量均需填 0")
    return day, device, site, int(online), temp, energy


def query(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]


def summary(db):
    counts = dict(db.execute("SELECT status, total FROM by_status"))
    return {
        "kpi": dict(db.execute("SELECT * FROM kpi").fetchone()),
        "status": {key: counts.get(key, 0) for key in LABELS},
        "sites": query(db, "SELECT * FROM by_site ORDER BY kwh DESC, site"),
        "alerts": query(db, "SELECT * FROM exceptions WHERE status='alert' ORDER BY date DESC, device"),
        "daily": query(db, "SELECT * FROM daily ORDER BY date"),
    }


def csv_bytes(header, rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(header)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def replace_file(path, body):
    stage = path.with_suffix(path.suffix + ".tmp")
    stage.write_bytes(body)
    stage.replace(path)


def snapshot(db, folder):
    rejected = db.execute("""
        SELECT line, device, reason, source FROM audit JOIN batches ON audit.batch=batches.id
        WHERE result='rejected' AND batch IN (SELECT max(id) FROM batches GROUP BY source)
        ORDER BY batch, line
    """)
    replace_file(folder / "rejected.csv", csv_bytes(("line", "device", "reason", "source"), rejected))
    payload = json.dumps(summary(db), indent=2, ensure_ascii=False) + "\n"
    replace_file(folder / "summary.json", payload.encode())


class Pipeline:
    def __init__(self, folder: Path, fetcher=None):
        folder.mkdir(exist_ok=True, parents=True)
        self.folder = folder
        self.path = folder / "readings.sqlite3"
        self.lock = Lock()
        with self.connection() as db:
            db.executescript(SCHEMA)
        source = fetcher if fetcher is not None else LocalHtmlFixtureFetcher()
        self.ingest(source.fetch(), type(source).__name__)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                db.execute("BEGIN")
                yield db
        finally:
            db.close()

    def import_csv(self, text):
        return self.ingest(parse_csv(text), "csv")

    def ingest(self, rows, source):
        report = {"inserted": 0, "duplicates": 0, "rejected": []}
        with self.lock, self.connection() as db:
            batch = db.execute("INSERT INTO batches(source) VALUES (?)", (source,)).lastrowid
            for line, cells in rows:
                try:
                    record = validate(cells)
                except ValueError as error:
                    device = cells[1].strip() if len(cells) >= 2 else ""
                    if not DEVICE.fullmatch(device):
                        device = ""
                    day, result, reason = "", "rejected", str(error)
                    report["rejected"].append({"line": line, "device": device, "reason": reason})
                else:
                    day, device = record[:2]
                    cursor = db.execute("""
                        INSERT INTO readings(date, device, site, online, temp_c, kwh)
                        VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(date, device) DO NOTHING
                    """, record)
                    result = "inserted" if cursor.rowcount else "duplicates"
                    report[result] += 1
                    reason = "" if cursor.rowcount else "同日设备记录已存在"
                db.execute("INSERT INTO audit VALUES (?, ?, ?, ?, ?, ?)",
                           (batch, line, device, day, result, reason))
            db.commit()
            snapshot(db, self.folder)
        return report

    def summary(self):
        with self.connection() as db:
            return summary(db)

    def records(self, status="", q="", page=1, page_size=8, export=False):
        if status and status not in LABELS:
            raise ValueError("未知设备状态")
        if page < 1 or not 1 <= page_size <= 100:
            raise ValueError("页码需为正整数，每页 1 至 100 条")
        where = """WHERE (?='' OR status=?) AND
                   (instr(site, ?) OR instr(lower(device), lower(?)) OR instr(date, ?))"""
        args = (status, status, q, q, q)
        sql = f"SELECT * FROM readings {where} ORDER BY date DESC, device"
        with self.connection() as db:
            if export:
                return csv_bytes((*FIELDS, "status"), db.execute(sql, args))
            total = db.execute(f"SELECT count(*) FROM readings {where}", args).fetchone()[0]
            pages = max(1, (total + page_size - 1) // page_size)
            page = min(page, pages)
            items = query(db, sql + " LIMIT ? OFFSET ?", (*args, page_size, (page - 1) * page_size))
        return {"items": items, "total": total, "page": page, "pages": pages, "page_size": page_size}
