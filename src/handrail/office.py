"""Static Word and Excel exchange. No Office automation, filesystem access or formula evaluation."""

from __future__ import annotations

import csv
import io
import posixpath
import re
import zipfile
import zlib
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from .domain import AppError

MAX_OFFICE_BYTES = 4 * 1024 * 1024
MAX_TITLE = 120
MAX_TEXT = 12_000
MAX_ROWS = 250
MAX_COLS = 32
MAX_CELL = 2_000
MAX_TABLE_TEXT = 32_000
_MAX_INFLATED = 16 * 1024 * 1024
_MAX_PARTS = 256
_MAX_NODES = 150_000

_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
_MIME = "application/vnd.openxmlformats-officedocument."
_MAIN = {"docx": ("word/document.xml", "wordprocessingml.document"),
         "xlsx": ("xl/workbook.xml", "spreadsheetml.sheet")}
_W = "{" + _WORD + "}"
_S = "{" + _SHEET + "}"
_INVALID = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_ACTIVE = re.compile(r"macroenabled|vbaproject|activex|oleobject|externallink|attachedtemplate|embeddings/", re.I)


def _invalid(message: str = "文件结构无效。请使用标准 DOCX 或 XLSX 文档。") -> AppError:
    return AppError("INVALID_OFFICE_DOCUMENT", message, status=422)


def _large() -> AppError:
    return AppError("OFFICE_LIMIT_EXCEEDED", "文档、表格或解压后的结构超过处理上限。", status=413)


def _unsafe() -> AppError:
    return AppError("OFFICE_UNSAFE_CONTENT", "仅支持静态文档。请移除宏、外部链接、动态域、公式和嵌入对象。", status=422)


class _Tree(ET.TreeBuilder):
    """Reject DTDs before entity expansion, including UTF-16 input."""

    def __init__(self, budget):
        super().__init__()
        self.budget = budget
        self.depth = 0

    def doctype(self, *args):
        raise _unsafe()

    def start(self, tag, attrs):
        self.depth += 1
        self.budget[0] -= 1
        if self.depth > 64 or self.budget[0] < 0 or len(attrs) > 128:
            raise _large()
        if tag in {_S + "f", _S + "formula", _S + "formula1", _S + "formula2", _S + "externalReferences",
                   _W + "instrText", _W + "fldSimple", _W + "fldChar", _W + "altChunk", _W + "object"}:
            raise _unsafe()
        if tag in {"{" + _CT + "}Override", "{" + _CT + "}Default"}:
            if _ACTIVE.search(attrs.get("ContentType", "")):
                raise _unsafe()
        if tag == "{" + _REL + "}Relationship":
            target = unquote(attrs.get("Target", ""))
            if (attrs.get("TargetMode", "Internal") != "Internal" or ":" in target or "\\" in target
                    or target.startswith("//") or _ACTIVE.search(attrs.get("Type", ""))):
                raise _unsafe()
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        node = super().end(tag)
        if tag == _S + "definedName":
            # Excel and openpyxl persist an auto-filter as a named, local
            # range. Reject other names, including computed expressions.
            if (node.get("name") != "_xlnm._FilterDatabase"
                    or not re.fullmatch(r"(?:'[^'\[\]]+'|[\w.]+)!\$[A-Z]{1,3}\$\d+:\$[A-Z]{1,3}\$\d+",
                                        node.text or "")):
                raise _unsafe()
        return node


def _read_parts(data, kind):
    parts = {}
    budget = [_MAX_NODES]
    names = set()
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        entries = package.infolist()
        if len(entries) > _MAX_PARTS or sum(item.file_size for item in entries) > _MAX_INFLATED:
            raise _large()
        for item in entries:
            name = item.filename
            key = unquote(name).casefold()
            if (key in names or key.startswith("/") or "\\" in key or ":" in key or ".." in key.split("/")
                    or item.orig_filename != name or item.flag_bits & 1 or _ACTIVE.search(key)
                    or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise _unsafe()
            names.add(key)
            if item.file_size > MAX_OFFICE_BYTES:
                raise _large()
            if item.is_dir():
                continue
            if not key.endswith((".xml", ".rels")):
                # Passive images are never inflated or included in the output.
                if not key.endswith((".png", ".gif", ".jpg", ".jpeg", ".emf", ".wmf", ".bmp", ".tiff")):
                    raise _unsafe()
                continue
            root = ET.fromstring(package.read(item), parser=ET.XMLParser(target=_Tree(budget)))
            if key.endswith(".rels") and root.tag != "{" + _REL + "}Relationships":
                raise _invalid()
            parts[name] = root
    main, mime = _MAIN[kind]
    content = parts.get("[Content_Types].xml")
    if main not in parts or content is None or not any(
        part.get("PartName") == "/" + main and part.get("ContentType") == _MIME + mime + ".main+xml"
        for part in content.findall("{" + _CT + "}Override")
    ):
        raise _invalid()
    return parts


def _paragraph(p):
    result = []
    for run in p.findall(_W + "r"):
        if run.find(f"{_W}rPr/{_W}vanish") is not None:
            continue
        for node in run:
            if node.tag == _W + "t":
                result.append(node.text or "")
            elif node.tag in (_W + "br", _W + "cr", _W + "tab"):
                result.append("\t" if node.tag == _W + "tab" else "\n")
    return "".join(result)


def _read_word(parts, result):
    body = parts["word/document.xml"].find(_W + "body")
    if body is None:
        raise _invalid()
    lines = []
    for node in body:
        if node.tag == _W + "p":
            line = _paragraph(node)
            style = node.find(f"{_W}pPr/{_W}pStyle")
            if not lines and line and style is not None and style.get(_W + "val") == "Title":
                result["title"] = line
            else:
                lines.append(line)
        elif node.tag == _W + "tbl":
            for tr in node.findall(_W + "tr"):
                cells = ["\n".join(_paragraph(p) for p in cell.findall(_W + "p"))
                         for cell in tr.findall(_W + "tc")]
                result["rows"].append(cells)
        elif node.tag != _W + "sectPr":
            result["truncated"] = True
    result["text"] = "\n".join(lines)
    if any(body.find(".//" + _W + tag) is not None for tag in ("drawing", "vanish", "hyperlink", "sdt", "del", "ins")):
        result["truncated"] = True


def _rich_text(node):
    if node is None:
        return ""
    return "".join((item.text or "") if item.tag == _S + "t" else item.findtext(_S + "t", "")
                   for item in node if item.tag in (_S + "t", _S + "r"))


def _column(name):
    value = 0
    for letter in name:
        value = value * 26 + ord(letter) - 64
    return value


def _number(value, default):
    if value is None:
        return default
    if not re.fullmatch(r"[1-9][0-9]{0,6}", value):
        raise _invalid()
    return int(value)


def _sheet_rows(sheet, shared, result):
    rows = []
    hidden = set()
    for col in sheet.findall(f"{_S}cols/{_S}col"):
        if col.get("hidden") in ("1", "true"):
            hidden.update(range(_number(col.get("min"), 1), min(MAX_COLS, _number(col.get("max"), MAX_COLS)) + 1))
            result["truncated"] = True
    data = sheet.find(_S + "sheetData")
    if data is None:
        raise _invalid()
    # Keep positional gaps in sparse tables, without allocating unbounded grids.
    remaining = MAX_TABLE_TEXT + MAX_TEXT + MAX_TITLE
    for r in data.findall(_S + "row"):
        index = _number(r.get("r"), len(rows) + 1)
        if index > MAX_ROWS:
            result["truncated"] = True
            break
        if index <= len(rows):
            raise _invalid()
        rows.extend([] for _ in range(index - len(rows)))
        if r.get("hidden") in ("1", "true"):
            result["truncated"] = True
            continue
        row = rows[-1]
        for c in r.findall(_S + "c"):
            col = len(row) + 1
            if "r" in c.attrib:
                ref = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", c.get("r"))
                if not ref or int(ref[2]) != index:
                    raise _invalid()
                col = _column(ref[1])
            if col > MAX_COLS:
                result["truncated"] = True
                break
            if col <= len(row):
                raise _invalid()
            row.extend([""] * (col - len(row)))
            if col in hidden:
                continue
            value = c.findtext(_S + "v", "")
            if c.get("t") == "s":
                if not re.fullmatch(r"[0-9]{1,6}", value) or int(value) >= len(shared):
                    raise _invalid()
                value = shared[int(value)]
            elif c.get("t") == "inlineStr":
                value = _rich_text(c.find(_S + "is"))
            elif c.get("t") == "b":
                value = "TRUE" if value == "1" else "FALSE"
            if len(value) > remaining:
                result["truncated"] = True
                row[-1] = value[:remaining]
                return rows
            row[-1] = value
            remaining -= len(value)
    return rows


def _read_excel(parts, result):
    workbook = parts["xl/workbook.xml"]
    relations = parts["xl/_rels/workbook.xml.rels"]
    links = {r.get("Id"): r.get("Target", "") for r in relations if r.get("Type") == _OFFICE + "/worksheet"}
    shared = [_rich_text(item) for item in parts.get("xl/sharedStrings.xml", ()) if item.tag == _S + "si"]
    sheets = workbook.findall(f"{_S}sheets/{_S}sheet")
    visible = [sheet for sheet in sheets if sheet.get("state", "visible") == "visible"]
    if not visible:
        raise _invalid("未找到可见的工作表。")

    def read_sheet(index):
        target = links[visible[index].get("{" + _OFFICE + "}id")]
        path = posixpath.normpath(posixpath.join("xl", target)).lstrip("/")
        if not path.startswith("xl/worksheets/"):
            raise _invalid()
        return _sheet_rows(parts[path], shared, result)

    result["rows"] = read_sheet(0)
    # Recognize the two layout variants emitted below. Do not merge arbitrary
    # worksheet data into a single misleading table.
    names = [sheet.get("name") for sheet in visible]
    included = 1
    if names in (["说明"], ["数据", "说明"]):
        notes = result["rows"] if len(names) == 1 else read_sheet(1)
        if len(notes) == 2 and all(len(row) == 1 for row in notes):
            result["title"], result["text"] = notes[0][0], notes[1][0]
            included = len(names)
            if included == 1:
                result["rows"] = []
    if len(sheets) != included:
        result["truncated"] = True


def read_office(data: bytes, filename: str) -> dict:
    """Return bounded, untrusted text and table cells. Never return the package."""
    if not isinstance(data, bytes) or not isinstance(filename, str) or not data:
        raise _invalid()
    if len(data) > MAX_OFFICE_BYTES:
        raise _large()
    title, dot, kind = filename.replace("\\", "/").rsplit("/", 1)[-1].rpartition(".")
    kind = kind.lower()
    if not dot or kind not in _MAIN:
        raise _invalid("目前仅支持 .docx 和 .xlsx。")
    result = {"title": title, "text": "", "rows": [], "truncated": False}
    try:
        parts = _read_parts(data, kind)
        (_read_word if kind == "docx" else _read_excel)(parts, result)
    except (zipfile.BadZipFile, ET.ParseError, zlib.error, LookupError, ValueError, OverflowError, OSError,
            NotImplementedError, RuntimeError, EOFError) as exc:
        raise _invalid() from exc

    def limit(value, size):
        if len(value) > size:
            result["truncated"] = True
        return value[:size]

    result["title"] = limit(result["title"], MAX_TITLE)
    result["text"] = limit(result["text"], MAX_TEXT)
    remaining = MAX_TABLE_TEXT
    rows = []
    for row in limit(result["rows"], MAX_ROWS):
        fields = []
        for value in limit(row, MAX_COLS):
            fields.append(limit(value, min(MAX_CELL, remaining)))
            remaining -= len(fields[-1])
        rows.append(fields or [""])
    result["rows"] = rows
    return result


def _relationships(entries):
    body = "".join(f'<Relationship Id="rId{i}" Type="{_OFFICE}/{role}" Target="{target}"/>'
                   for i, (role, target) in enumerate(entries, 1))
    return f'<Relationships xmlns="{_REL}">{body}</Relationships>'


def _word_paragraph(text, style="Normal"):
    runs = []
    for line in text.split("\n"):
        if runs:
            runs.append("<w:br/>")
        runs.append(f'<w:t xml:space="preserve">{escape(line)}</w:t>')
    return (f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>'
            f'<w:r>{"".join(runs)}</w:r></w:p>')


def _word_parts(title, text, rows):
    styles = []
    for name, size, color, bold in (("Normal", 22, "203C43", False), ("Title", 38, "075B55", True),
                                    ("Header", 21, "FFFFFF", True), ("Cell", 21, "203C43", False)):
        styles.append(f'<w:style w:type="paragraph" w:styleId="{name}"><w:name w:val="{name}"/>'
                      f'<w:pPr><w:spacing w:before="60" w:after="100"/></w:pPr>'
                      f'<w:rPr><w:rFonts w:ascii="Calibri" w:eastAsia="Microsoft YaHei"/>'
                      f'{"<w:b/>" if bold else ""}<w:color w:val="{color}"/><w:sz w:val="{size}"/></w:rPr></w:style>')
    body = [_word_paragraph(title, "Title")]
    if text:
        body.append(_word_paragraph(text))
    if rows:
        count = max(len(row) for row in rows)
        width = 9300 // count
        body.append('<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/></w:tblPr><w:tblGrid>')
        body.extend([f'<w:gridCol w:w="{width}"/>'] * count)
        body.append("</w:tblGrid>")
        for i, row in enumerate(rows):
            body.append("<w:tr>" + ("<w:trPr><w:tblHeader/></w:trPr>" if not i else ""))
            fill = "075B55" if not i else ("EDF5F3" if i % 2 else "F8FAFB")
            for value in row + [""] * (count - len(row)):
                body.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>'
                            f'<w:shd w:val="clear" w:fill="{fill}"/></w:tcPr>'
                            + _word_paragraph(value, "Cell" if i else "Header") + "</w:tc>")
            body.append("</w:tr>")
        body.append("</w:tbl>")
    return {
        "word/document.xml": f'<w:document xmlns:w="{_WORD}"><w:body>{"".join(body)}</w:body></w:document>',
        "word/styles.xml": f'<w:styles xmlns:w="{_WORD}">{"".join(styles)}</w:styles>',
        "word/_rels/document.xml.rels": _relationships([("styles", "styles.xml")]),
    }


def _letters(number):
    name = ""
    while number:
        number, digit = divmod(number - 1, 26)
        name = chr(65 + digit) + name
    return name


_XL_STYLES = f"""<styleSheet xmlns="{_SHEET}">
<fonts count="2"><font><name val="Calibri"/><sz val="11"/></font>
<font><name val="Calibri"/><b/><color rgb="FFFFFFFF"/><sz val="12"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF075B55"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFEDF5F3"/></patternFill></fill></fills>
<borders count="1"><border/></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="3">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment wrapText="1"/></xf>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFill="1" applyFont="1" applyAlignment="1">
<alignment vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="0" fillId="3" borderId="0" xfId="0" applyFill="1" applyAlignment="1">
<alignment wrapText="1"/></xf></cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""


def _worksheet(rows, *, table):
    columns = max(len(row) for row in rows)
    width = 24 if table else 90
    xml = [f'<worksheet xmlns="{_SHEET}"><sheetViews><sheetView workbookViewId="0">',
           '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>',
           f'<cols><col min="1" max="{columns}" width="{width}" customWidth="1"/></cols><sheetData>']
    for i, row in enumerate(rows, 1):
        style = 1 if i == 1 else 2 if i % 2 == 0 else 0
        xml.append(f'<row r="{i}"' + (' ht="26" customHeight="1"' if i == 1 else "") + ">")
        for j, value in enumerate(row, 1):
            cell = f'<c r="{_letters(j)}{i}" s="{style}"'
            # Only plain decimal values become numbers. Everything else,
            # including formula-like user/model text, is a literal inline string.
            if table and i > 1 and re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", value) and len(value) <= 15:
                xml.append(f'{cell} t="n"><v>{value}</v></c>')
            else:
                xml.append(f'{cell} t="inlineStr"><is><t xml:space="preserve">{escape(value)}</t></is></c>')
        xml.append("</row>")
    xml.append("</sheetData>")
    if table and len(rows) > 1:
        xml.append(f'<autoFilter ref="A1:{_letters(columns)}{len(rows)}"/>')
    return "".join(xml) + "</worksheet>"


def _excel_parts(title, text, rows):
    notes = [[title], [text]]
    sheets = ([("数据", rows)] if rows else []) + [("说明", notes)]
    entries = []
    tags = []
    parts = {"xl/styles.xml": _XL_STYLES}
    for i, (name, data) in enumerate(sheets, 1):
        path = f"worksheets/sheet{i}.xml"
        parts["xl/" + path] = _worksheet(data, table=name == "数据")
        entries.append(("worksheet", path))
        tags.append(f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>')
    parts["xl/_rels/workbook.xml.rels"] = _relationships(entries + [("styles", "styles.xml")])
    parts["xl/workbook.xml"] = (f'<workbook xmlns="{_SHEET}" xmlns:r="{_OFFICE}">'
                                f'<sheets>{"".join(tags)}</sheets></workbook>')
    return parts


def write_office(kind: str, title: str, text: str, rows: list[list[str]]) -> bytes:
    """Create a new, static document using only explicit text and table values."""
    if (kind not in ("docx", "xlsx") or not isinstance(title, str) or not isinstance(text, str)
            or not isinstance(rows, list) or not (rows or text.strip())):
        raise _invalid("请提供文档类型、标题和非空正文或表格。")
    if len(rows) > MAX_ROWS or len(title) > MAX_TITLE or len(text) > MAX_TEXT:
        raise _large()
    if _INVALID.search(title) or _INVALID.search(text):
        raise _invalid("正文或标题含有非法字符。")
    remaining = MAX_TABLE_TEXT
    for row in rows:
        if not isinstance(row, list) or not row:
            raise _invalid("每行至少需要一个文本单元格。")
        if len(row) > MAX_COLS:
            raise _large()
        for value in row:
            if not isinstance(value, str) or _INVALID.search(value):
                raise _invalid("单元格必须是有效文本。")
            remaining -= len(value)
            if remaining < 0 or len(value) > MAX_CELL:
                raise _large()
    title = title.strip() or "报告"
    parts = (_word_parts if kind == "docx" else _excel_parts)(title, text, rows)
    main, mime = _MAIN[kind]
    parts["_rels/.rels"] = _relationships([("officeDocument", main)])
    types = [f'<Types xmlns="{_CT}">', '<Default Extension="xml" ContentType="application/xml"/>',
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>']
    for part in parts:
        if part.endswith(".xml"):
            role = "main" if part == main else "styles" if part.endswith("styles.xml") else "worksheet"
            category = mime if part == main else mime.split(".")[0]
            types.append(f'<Override PartName="/{part}" ContentType="{_MIME}{category}.{role}+xml"/>')
    parts["[Content_Types].xml"] = "".join(types) + "</Types>"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for name, xml in parts.items():
            package.writestr(name, xml.encode("utf-8"))
    return buffer.getvalue()

# ---------------------------------------------------------------------------
# CSV / PDF 只读抽取与受限另存
#
# 仅使用标准库：CSV 用 csv 模块、PDF 用极简文本抽取（zlib 解压 FlateDecode
# 后读取 BT/ET 文本块）。既有 read_office/write_office 纯函数契约保持不变，
# 此处新增格式通过独立白名单 _DOCUMENT_FORMATS 与 read_document/write_document
# 分发，不改变 _MAIN（仍仅承载 OOXML 主部件映射）。
# ---------------------------------------------------------------------------

CSV_MAX_BYTES = 8 * 1024 * 1024
PDF_MAX_BYTES = 64 * 1024 * 1024
PDF_PARSE_UNAVAILABLE = "PDF_PARSE_UNAVAILABLE"
_CSV_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")


def _unsupported(message: str = "仅支持 DOCX、XLSX、CSV、TSV 或 PDF 文档。") -> AppError:
    return AppError("DOC_UNSUPPORTED_FORMAT", message, status=422)


def _pdf_unavailable(
    message: str = "无法从该 PDF 提取文本，请改用可复制文本的 PDF 或 Office 文档。",
) -> AppError:
    return AppError(PDF_PARSE_UNAVAILABLE, message, status=422)


def _suffix(filename: str) -> str:
    if not isinstance(filename, str) or not filename:
        raise _unsupported()
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    _, dot, ext = name.rpartition(".")
    if not dot or not ext:
        raise _unsupported()
    return ext.lower()


def _document_title(filename: str) -> str:
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    stem, dot, _ = name.rpartition(".")
    return (stem if dot else name)[:MAX_TITLE]


class CsvDocument:
    """CSV/TSV 只读解析与受限另存：不做公式求值，仅处理纯文本单元格。"""

    SUFFIXES = ("csv", "tsv")

    @staticmethod
    def _decode(data: bytes) -> str:
        for encoding in _CSV_ENCODINGS:
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise _invalid("无法识别 CSV 文本编码。")

    @classmethod
    def read(cls, data: bytes, filename: str = "") -> dict:
        if not isinstance(data, bytes) or not data:
            raise _invalid("CSV 内容为空。")
        if len(data) > CSV_MAX_BYTES:
            raise _large()
        text = cls._decode(data)
        delimiter = "\t" if _suffix(filename) == "tsv" else ","
        rows: list[list[str]] = []
        truncated = False
        remaining = MAX_TABLE_TEXT
        try:
            reader = csv.reader(io.StringIO(text), delimiter=delimiter)
            for index, fields in enumerate(reader):
                if index >= MAX_ROWS:
                    truncated = True
                    break
                if len(fields) > MAX_COLS:
                    truncated = True
                row: list[str] = []
                for value in fields[:MAX_COLS]:
                    if len(value) > MAX_CELL:
                        truncated = True
                        value = value[:MAX_CELL]
                    if len(value) > remaining:
                        truncated = True
                        value = value[:remaining]
                    remaining -= len(value)
                    row.append(value)
                rows.append(row or [""])
                if remaining <= 0:
                    truncated = True
                    break
        except csv.Error as exc:
            raise _invalid("CSV 结构无效。") from exc
        return {"title": _document_title(filename), "text": "", "rows": rows, "truncated": truncated}

    @staticmethod
    def save(rows: list[list[str]], title: str = "") -> bytes:
        if not isinstance(rows, list) or not rows:
            raise _invalid("CSV 另存需要至少一行内容。")
        if not isinstance(title, str):
            raise _invalid("标题必须是文本。")
        if len(rows) > MAX_ROWS:
            raise _large()
        remaining = MAX_TABLE_TEXT
        normalized: list[list[str]] = []
        for row in rows:
            if not isinstance(row, list) or not row:
                raise _invalid("CSV 每行至少需要一个文本单元格。")
            if len(row) > MAX_COLS:
                raise _large()
            cells: list[str] = []
            for value in row:
                if not isinstance(value, str) or _INVALID.search(value):
                    raise _invalid("单元格必须是有效文本。")
                remaining -= len(value)
                if remaining < 0 or len(value) > MAX_CELL:
                    raise _large()
                cells.append(value)
            normalized.append(cells)
        buffer = io.StringIO()
        csv.writer(buffer, lineterminator="\n").writerows(normalized)
        return buffer.getvalue().encode("utf-8-sig")


class PdfDocument:
    """PDF 只读文本抽取（标准库极简实现），无法抽取时明确降级 PDF_PARSE_UNAVAILABLE。"""

    SUFFIXES = ("pdf",)
    _ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
                b"(": b"(", b")": b")", b"\\": b"\\"}

    @classmethod
    def read(cls, data: bytes, filename: str = "") -> dict:
        if not isinstance(data, bytes) or len(data) < 8 or not data.startswith(b"%PDF-"):
            raise _invalid("不是有效的 PDF 文件。")
        if len(data) > PDF_MAX_BYTES:
            raise _large()
        if b"/Encrypt" in data:
            raise _pdf_unavailable(
                "加密或受保护的 PDF 暂不支持提取文本，请另存为未加密格式。"
            )
        text = cls._extract_text(data)
        if not text.strip():
            raise _pdf_unavailable(
                "无法从该 PDF 提取文本（可能为扫描件或压缩方式不受支持），"
                "请改用可复制文本的 PDF 或 Office 文档。"
            )
        return {"title": _document_title(filename), "text": text[:MAX_TEXT], "rows": [],
                "truncated": len(text) > MAX_TEXT}

    @classmethod
    def _unescape(cls, raw: bytes) -> str:
        out = bytearray()
        index = 0
        while index < len(raw):
            char = raw[index:index + 1]
            if char == b"\\" and index + 1 < len(raw):
                nxt = raw[index + 1:index + 2]
                if nxt in cls._ESCAPES:
                    out += cls._ESCAPES[nxt]
                    index += 2
                    continue
                octal = re.match(rb"[0-7]{1,3}", raw[index + 1:index + 4])
                if octal:
                    out.append(int(octal.group(0), 8) & 0xFF)
                    index += 1 + len(octal.group(0))
                    continue
                out += nxt
                index += 2
                continue
            out += char
            index += 1
        try:
            return out.decode("utf-8")
        except UnicodeDecodeError:
            return out.decode("latin-1")

    @classmethod
    def _strings(cls, content: bytes) -> str:
        parts = [cls._unescape(match.group(0)[1:-1])
                 for match in re.finditer(rb"\((?:\\.|[^\\()])*\)", content, re.S)]
        return "".join(parts)

    @classmethod
    def _extract_text(cls, data: bytes) -> str:
        collected: list[str] = []
        for match in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
            raw = match.group(1)
            content = raw
            try:
                content = zlib.decompress(raw)
            except zlib.error:
                try:
                    content = zlib.decompress(raw.rstrip(b"\r\n"))
                except zlib.error:
                    content = raw
            if b"BT" not in content:
                continue
            for block in re.findall(rb"BT(.*?)ET", content, re.S):
                collected.append(cls._strings(block))
        return "".join(collected)


_DOCUMENT_FORMATS = {
    "docx": read_office,
    "xlsx": read_office,
    "csv": CsvDocument.read,
    "tsv": CsvDocument.read,
    "pdf": PdfDocument.read,
}


def read_document(data: bytes, filename: str) -> dict:
    """按扩展名分派只读解析，返回有界 text/rows + truncated；不修改既有 read_office。"""
    suffix = _suffix(filename)
    reader = _DOCUMENT_FORMATS.get(suffix)
    if reader is None:
        raise _unsupported(f"暂不支持 .{suffix} 格式。")
    return reader(data, filename)


def write_document(kind: str, model: dict) -> bytes:
    """按类型生成另存副本（PDF 只读，另存由调用方复制原件实现）。"""
    if not isinstance(model, dict):
        raise _invalid()
    title = model.get("title", "")
    text = model.get("text", "")
    rows = model.get("rows", [])
    if kind in ("docx", "xlsx"):
        return write_office(kind, title, text, rows)
    if kind in ("csv", "tsv"):
        return CsvDocument.save(rows, title)
    raise _unsupported(f"暂不支持写入 .{kind} 格式。")
