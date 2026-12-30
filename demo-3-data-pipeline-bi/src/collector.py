"""Read the local fixtures and normalize their column layout."""

import csv
import io
from abc import ABC, abstractmethod
from html.parser import HTMLParser
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
FIELDS = ("date", "device", "site", "online", "temp_c", "kwh")


class BaseSourceFetcher(ABC):
    @abstractmethod
    def fetch(self) -> list[tuple[int, list[str]]]:
        """Return row numbers and cells in FIELDS order, without headers."""


def check_header(cells):
    if tuple(cells) != FIELDS:
        raise ValueError("表头需依次为 " + ",".join(FIELDS))


class ReadingTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.active = False
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self.active:
                raise ValueError("台账中存在嵌套表格")
            self.active = dict(attrs).get("id") == "readings"
        elif self.active and tag == "tr":
            self.row = []
        elif self.row is not None and tag in ("td", "th"):
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if not self.active:
            return
        if tag in ("th", "td") and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.cell is not None:
                raise ValueError("表格单元格缺少结束标签")
            self.rows.append(self.row)
            self.row = None
        elif tag == "table":
            self.active = False


class LocalHtmlFixtureFetcher(BaseSourceFetcher):
    def __init__(self, path: Path = DATA / "public_feed.html"):
        self.path = path

    def fetch(self):
        parser = ReadingTable()
        parser.feed(self.path.read_text(encoding="utf-8-sig"))
        parser.close()
        if parser.active or parser.row is not None or len(parser.rows) < 2:
            raise ValueError("缺少完整的设备台账")
        check_header(parser.rows[0])
        return list(enumerate(parser.rows[1:], 2))


def parse_csv(text: str):
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        check_header(next(reader, []))
        rows = []
        while True:
            line = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            rows.append((line, cells))
    except csv.Error as exc:
        raise ValueError(f"第 {reader.line_num} 行 CSV 格式错误") from exc
    if not rows:
        raise ValueError("CSV 缺少数据行")
    return rows
