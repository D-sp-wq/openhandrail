"""Static Office exchange tests. All inputs are in memory and no viewer is launched."""

from io import BytesIO
import unittest
from xml.etree import ElementTree as ET
import zipfile
import zlib

from handrail.domain import AppError
from handrail.office import (
    CSV_MAX_BYTES, CsvDocument, MAX_CELL, MAX_COLS, MAX_OFFICE_BYTES, MAX_ROWS, MAX_TABLE_TEXT, MAX_TEXT,
    MAX_TITLE, PDF_PARSE_UNAVAILABLE, PdfDocument, read_document, read_office, write_document, write_office,
)


S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
ROWS = [["部门", "预算", "编码"], ["研发", "12.50", "0012"], ["甲 & 乙", "-45", "🙂"]]


def parts(data):
    with zipfile.ZipFile(BytesIO(data)) as package:
        return {name: package.read(name).decode() for name in package.namelist()}


def pack(entries):
    output = BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as package:
        for name, content in entries.items():
            package.writestr(name, content)
    return output.getvalue()


class OfficeTests(unittest.TestCase):
    def setUp(self):
        self.doc = write_office("docx", "报告", "第一段", ROWS)
        self.book = write_office("xlsx", "报告", "第一段", ROWS)

    def test_word_and_excel_round_trip_with_unicode_and_literal_xml(self):
        for kind in ("docx", "xlsx"):
            for rows in ([], ROWS):
                with self.subTest(kind=kind, table=bool(rows)):
                    title = "报告 & 计划"
                    text = "第一段\n\n  保留空格 \n<field> & 中文"
                    data = write_office(kind, title, text, rows)
                    self.assertEqual(read_office(data, f"报告.{kind.upper()}"),
                                     {"title": title, "text": text, "rows": rows, "truncated": False})
                    for entry in parts(data).values():
                        ET.fromstring(entry)

    def test_literal_formulas_are_not_executable_and_numbers_stay_numeric(self):
        values = ["=1+1", "+123", "@SUM(A1)", "-test", "  =A1", "001", "20000000000000001", "-46.32"]
        book = write_office("xlsx", "安全", "", [["表头"], values])
        sheet = ET.fromstring(parts(book)["xl/worksheets/sheet1.xml"])
        cells = sheet.findall(f".//{{{S}}}row")[1]
        self.assertEqual([c.get("t") for c in cells], ["inlineStr"] * 7 + ["n"])
        self.assertIsNone(sheet.find(f".//{{{S}}}f"))
        self.assertEqual(sheet.find(f"{{{S}}}autoFilter").get("ref"), "A1:H2")
        self.assertEqual(read_office(book, "safe.xlsx")["rows"][1], values)

    def test_regular_workbook_with_shared_rich_text_sparse_cells_and_hidden_fields(self):
        entries = parts(self.book)
        entries["xl/workbook.xml"] = entries["xl/workbook.xml"].replace('name="数据"', 'name="测试"')
        entries["xl/sharedStrings.xml"] = (
            f'<sst xmlns="{S}"><si><r><t>姓</t></r><r><t>名</t></r></si></sst>'
        )
        entries["xl/worksheets/sheet1.xml"] = f"""<worksheet xmlns="{S}">
            <cols><col min="2" max="2" hidden="1"/></cols>
            <sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>
            <c r="B1"><v>private</v></c><c r="D1" t="b"><v>1</v></c></row>
            <row r="2" hidden="true"><c r="A2"><v>private</v></c></row>
            <row r="4"><c r="A4"><v>10</v></c></row>
            <row r="1048576"><c r="XFD1048576"><v>unbounded</v></c></row>
            </sheetData></worksheet>"""
        parsed = read_office(pack(entries), "folder/工作簿.xlsx")
        self.assertEqual(parsed, {"title": "工作簿", "text": "", "truncated": True,
                                  "rows": [["姓名", "", "", "TRUE"], [""], [""], ["10"]]})

    def test_hidden_first_sheet_is_not_copied(self):
        entries = parts(self.book)
        entries["xl/workbook.xml"] = entries["xl/workbook.xml"].replace('name="数据"', 'name="数据" state="hidden"')
        result = read_office(pack(entries), "report.xlsx")
        self.assertNotIn("研发", str(result))
        self.assertTrue(result["truncated"])

    def test_large_input_fields_truncated_but_writes_refused(self):
        entries = parts(self.doc)
        entries["word/document.xml"] = (entries["word/document.xml"].replace("第一段", "长" * (MAX_TEXT + 1))
                                        .replace("研发", "字" * (MAX_CELL + 1)))
        value = read_office(pack(entries), "in.docx")
        self.assertEqual(len(value["text"]), MAX_TEXT)
        self.assertEqual(len(value["rows"][1][0]), MAX_CELL)
        self.assertTrue(value["truncated"])
        for title, text, rows in (
            ("x" * (MAX_TITLE + 1), "ok", []), ("ok", "x" * (MAX_TEXT + 1), []),
            ("ok", "", [["x"]] * (MAX_ROWS + 1)), ("ok", "", [["x"] * (MAX_COLS + 1)]),
            ("ok", "", [["x" * (MAX_CELL + 1)]]),
            ("ok", "", [["x" * MAX_CELL]] * (MAX_TABLE_TEXT // MAX_CELL + 1)),
        ):
            with self.assertRaises(AppError) as exc:
                write_office("xlsx", title, text, rows)
            self.assertEqual(exc.exception.status, 413)

    def test_invalid_documents_and_write_arguments(self):
        for data, filename in ((self.doc, "in.xlsx"), (self.book, "in.docx"), (b"bad", "in.docx"),
                               (self.doc, "in.docm"), (b"", "in.xlsx"), (None, "in.docx")):
            with self.assertRaises(AppError):
                read_office(data, filename)
        for args in (("pdf", "Title", "body", []), ("xlsx", None, "text", []),
                     ("xlsx", "题", "", []), ("docx", "题", "\0", ROWS), ("docx", "题", "", [[False]]),
                     ("docx", "题", "", [["\ud800"]]), ("docx", "题", "", ["x"])):
            with self.assertRaises(AppError):
                write_office(*args)

    def test_reject_macros_external_links_dtd_word_fields_and_formulas(self):
        doc = parts(self.doc)
        book = parts(self.book)
        sheet = "xl/worksheets/sheet1.xml"
        dtd = '<!DOCTYPE root [<!ENTITY ent "do not expand">]><root>&ent;</root>'
        for original, name, changed in (
            (doc, "word/vbaProject.bin", b"macro"),
            (doc, "word/document.xml", doc["word/document.xml"].replace("<w:r>", "<w:r><w:instrText/>")),
            (doc, "word/untrusted.xml", dtd),
            (doc, "word/untrusted.xml", dtd.encode("utf-16")),
            (doc, "_rels/.rels", doc["_rels/.rels"].replace('Target="', 'TargetMode="External" Target="')),
            (doc, "_rels/.rels", doc["_rels/.rels"].replace('Target="', 'Target="https://example.invalid/')),
            (book, sheet, book[sheet].replace("<v>", "<f>1+2</f><v>")),
            (book, "xl/externalLinks/externalLink1.xml", "<links/>"),
            (book, "../unsafe.xml", "<xml/>"),
            (book, "XL/WORKBOOK.xml", "<xml/>"),
        ):
            with self.subTest(part=name), self.assertRaises(AppError) as exc:
                read_office(pack({**original, name: changed}), "in.docx" if original is doc else "in.xlsx")
            self.assertEqual(exc.exception.code, "OFFICE_UNSAFE_CONTENT")

    def test_limit_zip_expansion_and_xml_complexity(self):
        doc = parts(self.doc)
        for data in (b"x" * (MAX_OFFICE_BYTES + 1),
                     pack({**doc, "word/large.xml": b"a" * (MAX_OFFICE_BYTES + 1)}),
                     pack({**doc, "word/deep.xml": "<a>" * 70 + "</a>" * 70}),
                     pack({**doc, **{f"item{i}.xml": "<a/>" for i in range(256)}})):
            with self.assertRaises(AppError) as exc:
                read_office(data, "in.docx")
            self.assertEqual(exc.exception.code, "OFFICE_LIMIT_EXCEEDED")

class CsvPdfDocumentTests(unittest.TestCase):
    def _pdf(self, text: str, *, compress: bool) -> bytes:
        content = f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET".encode("utf-8")
        if compress:
            stream = zlib.compress(content)
            dictionary = f"<< /Length {len(stream)} /Filter /FlateDecode >>".encode()
        else:
            stream = content
            dictionary = f"<< /Length {len(stream)} >>".encode()
        return (b"%PDF-1.4\n1 0 obj\n" + dictionary + b"\nstream\n"
                + stream + b"\nendstream\nendobj\n%%EOF")

    def test_csv_read_round_trip_encoding_and_limits(self):
        data = "部门,预算\n研发,12.50\n甲 & 乙,-45\n".encode("utf-8")
        parsed = read_document(data, "预算.CSV")
        self.assertEqual(parsed["rows"], [["部门", "预算"], ["研发", "12.50"], ["甲 & 乙", "-45"]])
        self.assertFalse(parsed["truncated"])
        self.assertEqual(parsed["title"], "预算")
        self.assertEqual(CsvDocument.read("姓名,值\n张三,1\n".encode("gbk"), "a.csv")["rows"],
                         [["姓名", "值"], ["张三", "1"]])
        # 受限另存
        out = write_document("csv", {"title": "t", "text": "", "rows": [["a", "b"], ["1", "2"]]})
        self.assertTrue(out.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(CsvDocument.read(out, "t.csv")["rows"], [["a", "b"], ["1", "2"]])
        # 行/列截断
        many = "a\n" * (MAX_ROWS + 5)
        self.assertTrue(CsvDocument.read(many.encode(), "many.csv")["truncated"])
        wide = ",".join("c" * MAX_CELL for _ in range(MAX_COLS + 2)).encode()
        self.assertTrue(CsvDocument.read(wide, "wide.csv")["truncated"])
        with self.assertRaises(AppError) as exc:
            read_document(b"x" * (CSV_MAX_BYTES + 1), "big.csv")
        self.assertEqual(exc.exception.status, 413)

    def test_csv_write_rejects_invalid_rows(self):
        for rows in ([], [[]], [[1]], [["\ud800"]], [["x" * (MAX_CELL + 1)]]):
            with self.subTest(rows=rows), self.assertRaises(AppError):
                CsvDocument.save(rows, "t")

    def test_pdf_extracts_text_and_degrades_explicitly(self):
        self.assertEqual(read_document(self._pdf("Hello PDF", compress=False), "a.pdf")["text"], "Hello PDF")
        self.assertIn("压缩文本", read_document(self._pdf("压缩文本", compress=True), "b.pdf")["text"])
        for bad in (b"%PDF-1.4 nothing", b"%PDF-1.4\n1 0 obj\n<< /Encrypt 1 >>\nstream\nBT (x) Tj ET\nendstream"):
            with self.subTest(bad=bad[:12]), self.assertRaises(AppError) as exc:
                read_document(bad, "c.pdf")
            self.assertEqual(exc.exception.code, PDF_PARSE_UNAVAILABLE)
        with self.assertRaises(AppError) as exc:
            read_document(b"not a pdf", "d.pdf")
        self.assertEqual(exc.exception.code, "INVALID_OFFICE_DOCUMENT")

    def test_read_document_dispatch_keeps_ooxml_contract(self):
        doc = write_office("docx", "报告", "第一段", ROWS)
        self.assertEqual(read_document(doc, "x.docx")["text"], "第一段")
        as_generic = read_document(write_office("xlsx", "报告", "第一段", ROWS), "x.xlsx")
        self.assertEqual(as_generic["rows"], ROWS)
        for filename in ("a.exe", "noext", "a.docm"):
            with self.subTest(filename=filename), self.assertRaises(AppError) as exc:
                read_document(b"x", filename)
            self.assertEqual(exc.exception.code, "DOC_UNSUPPORTED_FORMAT")
