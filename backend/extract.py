import csv
import json
import os
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO, TextIOWrapper
from pathlib import Path
from zipfile import ZipFile

import pymupdf as fitz
import numpy as np
import pytesseract
from PIL import Image
from openpyxl import load_workbook

LIMIT = 15 * 1024 * 1024
MAX_ROWS = 10000
GSTIN = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][A-Z0-9]Z[A-Z0-9]")
UNGROUPED_AMOUNT = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
GROUPED_AMOUNT = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d*)?")
MONEY = ("taxable", "cgst", "sgst", "igst", "cess", "gst", "total")
FIELDS = ("supplier_name", "supplier_gstin", "recipient_gstin", "invoice_number", "invoice_date", "document_type", *MONEY)
EXTENSIONS = {"purchase": {".pdf", ".png", ".jpg", ".jpeg", ".xlsx", ".csv"}, "return": {".json", ".xlsx", ".csv"}}
ALIASES = {
    "data_source": (),
    "supplier_name": ("supplier", "trade legal name", "trade name", "vendor name", "trdnm", "trade legal name of supplier"),
    "supplier_gstin": ("gstin", "supplier gstin uin", "gstin of supplier", "vendor gstin", "ctin", "gstin of supplier uin"),
    "recipient_gstin": ("buyer gstin", "company gstin", "gstin of recipient"),
    "invoice_number": ("invoice no", "invoice n", "inum", "document number", "document no", "note number", "note no", "ntnum"),
    "invoice_date": ("idt", "document date", "note date", "ntdt"),
    "document_type": ("type", "note type"),
    "taxable": ("taxable value", "taxable amount", "txval", "taxable value rs"),
    "cgst": ("central tax", "camt", "cgst amount", "central tax rs"),
    "sgst": ("state ut tax", "state tax", "samt", "sgst amount", "state ut tax rs"),
    "igst": ("integrated tax", "iamt", "igst amount", "integrated tax rs"),
    "cess": ("cess amount", "csamt", "cess rs"),
    "gst": ("total gst", "total tax", "total gst amount"),
    "total": ("invoice value", "invoice amount", "total invoice value", "val", "invoice value rs", "note value", "note value rs"),
}
if os.getenv("TESSERACT_CMD"):
    pytesseract.pytesseract.tesseract_cmd = os.environ["TESSERACT_CMD"]
elif os.name == "nt":
    locations = (Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR" / "tesseract.exe",
                 Path(__file__).resolve().parents[1] / ".venv" / "Tesseract-OCR" / "tesseract.exe")
    for executable in locations:
        if executable.is_file():
            pytesseract.pytesseract.tesseract_cmd = str(executable)
            break


class ParseError(ValueError):
    pass


def amount(value):
    try:
        text = re.sub(r"^([+-]?)\s*₹\s*", r"\1", str(value).strip())
        pattern = GROUPED_AMOUNT if "," in text else UNGROUPED_AMOUNT
        if not pattern.fullmatch(text):
            raise InvalidOperation
        number = Decimal(text.replace(",", ""))
        if number.copy_abs() > Decimal("999999999999.99"):
            raise InvalidOperation
        rounded = number.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        return rounded.copy_abs() if rounded.is_zero() else rounded
    except (InvalidOperation, ValueError):
        raise ParseError("Enter a valid monetary amount.") from None


def period_valid(period):
    return bool(re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", str(period)))


def financial_year(period):
    year, month = map(int, period.split("-"))
    return year if month >= 4 else year - 1


def clean_row(row, recipient, period, source="purchase"):
    if not isinstance(row, dict):
        raise ParseError("Each record must be a structured row.")
    data = {field: str(row.get(field) if row.get(field) is not None else "").strip() for field in FIELDS}
    invoice_number = row.get("invoice_number")
    if invoice_number is not None and type(invoice_number) not in (str, int, float, Decimal):
        raise ParseError("Use text or a number for the invoice number.")
    data["invoice_number"] = "" if invoice_number is None else str(invoice_number)
    data["supplier_gstin"] = data["supplier_gstin"].upper()
    data["recipient_gstin"] = (data["recipient_gstin"] or recipient).upper()
    if not GSTIN.fullmatch(data["supplier_gstin"]):
        raise ParseError("Supplier GSTIN has an invalid format.")
    if data["recipient_gstin"] != recipient:
        raise ParseError("The recipient GSTIN differs from this workspace.")
    if not data["invoice_number"].strip() or len(data["invoice_number"]) > 80 or len(data["supplier_name"]) > 160:
        raise ParseError("Check the invoice number and supplier name lengths.")
    if data["invoice_date"]:
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y"):
            try:
                data["invoice_date"] = datetime.strptime(data["invoice_date"], fmt).date().isoformat()
                break
            except ValueError:
                continue
        else:
            raise ParseError("Use a valid invoice date such as YYYY-MM-DD.")
    dated_period = data["invoice_date"][:7]
    if dated_period and source == "purchase" and (dated_period > period or financial_year(dated_period) != financial_year(period)):
        raise ParseError("Use a purchase invoice date in the selected financial year, through the chosen period.")
    kind = re.sub(r"[ -]+", "_", data["document_type"].upper()) or "INVOICE"
    kind = {"C": "CREDIT_NOTE", "CR": "CREDIT_NOTE", "CREDIT": "CREDIT_NOTE", "D": "DEBIT_NOTE",
            "DR": "DEBIT_NOTE", "DEBIT": "DEBIT_NOTE", "R": "INVOICE", "REGULAR": "INVOICE", "INV": "INVOICE"}.get(kind, kind)
    if kind not in {"INVOICE", "CREDIT_NOTE", "DEBIT_NOTE", "AMENDMENT"}:
        raise ParseError("Unsupported document type.")
    data["document_type"] = kind
    for field in MONEY:
        data[field] = str(amount(data[field])) if data[field] != "" else None
    components = [data[x] for x in ("cgst", "sgst", "igst", "cess")]
    if data["gst"] is None and any(x is not None for x in components):
        data["gst"] = str(amount(sum((Decimal(x) for x in components if x is not None), Decimal("0.00"))))
    return data


def normalized(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


HEADERS = {normalized(name): field for field, names in ALIASES.items() for name in (field, *names)}
REQUIRED_HEADERS = {"supplier_gstin", "invoice_number"}
UNSUPPORTED_SECTIONS = {"isd", "isda", "impg", "impgsez", "impgamend", "impgsezamend", "ecom", "ecoma", "eco", "ecoa"}


def tabular(rows):
    result = []
    for row in rows:
        mapped = {HEADERS[normalized(key)]: value for key, value in row.items() if normalized(key) in HEADERS and value not in (None, "")}
        if mapped:
            result.append(mapped)
    return result


def recognized_columns(headers):
    return [field for key in headers if (field := HEADERS.get(normalized(key))) is not None]


def csv_rows(raw):
    with TextIOWrapper(BytesIO(raw), encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        headers = next(reader, [])
        columns = recognized_columns(headers)
        if not REQUIRED_HEADERS <= set(columns):
            raise ParseError("The CSV requires supplier GSTIN and invoice number columns.")
        if len(columns) != len(set(columns)):
            raise ParseError("The CSV contains multiple columns for the same invoice field.")
        result = []
        for row in reader:
            if not any(value.strip() for value in row):
                continue
            if len(row) != len(headers):
                raise ParseError(f"CSV line {reader.line_num} has a different number of fields than the header.")
            result.append(dict(zip(headers, row, strict=True)))
            if len(result) > MAX_ROWS:
                raise ParseError("Too many CSV records.")
        return tabular(result)


def json_rows(raw, period, recipient):
    payload = json.loads(raw, parse_float=Decimal)
    if isinstance(payload, list):
        return tabular(payload)
    root = payload.get("data", payload)
    for envelope in (payload, root):
        if envelope.get("gstin") and str(envelope["gstin"]).strip().upper() != recipient:
            raise ParseError("The JSON recipient GSTIN differs from this workspace.")
        if envelope.get("rtnprd") and str(envelope["rtnprd"]) != period[5:] + period[:4]:
            raise ParseError("The JSON return period differs from the selected period.")
    if "records" in root:
        return tabular(root["records"])
    doc = root.get("docdata", root)
    records = []
    unsupported = [key for key, value in doc.items() if key.lower() in UNSUPPORTED_SECTIONS and value]
    if unsupported:
        raise ParseError("The JSON includes unsupported sections. Export the supported B2B and registered note sections separately.")
    for section in ("b2b", "b2ba", "cdnr", "cdnra"):
        for supplier in doc.get(section, []):
            for item in supplier.get("inv", supplier.get("nt", [])):
                is_note = section.startswith("cdn")
                kind = "AMENDMENT" if section.endswith("a") else item.get("ntty") or item.get("typ") if is_note else "INVOICE"
                if not kind:
                    raise ParseError("The JSON contains a credit/debit note without a note type.")
                row = {
                    "supplier_gstin": supplier.get("ctin"),
                    "supplier_name": supplier.get("trdnm"),
                    "recipient_gstin": recipient,
                    "invoice_number": item.get("inum", item.get("ntnum")),
                    "invoice_date": item.get("dt", item.get("idt", item.get("ntdt"))),
                    "document_type": kind,
                    "total": item.get("val"),
                }
                lines = [line.get("itm_det", line) for line in item.get("itms", [])] or [item]
                for field, key in zip(MONEY, ("txval", "cgst", "sgst", "igst", "cess"), strict=False):
                    alias = {"cgst": "camt", "sgst": "samt", "igst": "iamt", "cess": "csamt"}.get(field, key)
                    amounts = [line.get(key, line.get(alias)) for line in lines]
                    if any(value is not None for value in amounts):
                        row[field] = sum(amount(value) for value in amounts if value is not None)
                records.append(row)
    return records


def spreadsheet(raw, source):
    with ZipFile(BytesIO(raw)) as archive:
        if len(archive.infolist()) > 500 or sum(item.file_size for item in archive.infolist()) > 80 * 1024 * 1024:
            raise ParseError("The spreadsheet exceeds the uncompressed size limit.")
    result = []
    book = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            if (sheet.max_column or 0) > 100 or (sheet.max_row or 0) > MAX_ROWS + 20:
                raise ParseError("The worksheet exceeds the row or column limit.")
            rows = iter(sheet.iter_rows(max_col=sheet.max_column or 100, max_row=MAX_ROWS + 20))
            previous = ()
            section = normalized(sheet.title).replace(" ", "")
            for _ in range(15):
                header = tuple(cell.value for cell in next(rows, ()))
                effective = tuple(key if key is not None else previous[i] if i < len(previous) else None
                                  for i, key in enumerate(header))
                previous = header
                columns = recognized_columns(effective)
                keys = set(columns)
                if REQUIRED_HEADERS <= keys:
                    if len(columns) != len(keys):
                        raise ParseError("The worksheet contains multiple columns for the same invoice field.")
                    items = tabular({key: spreadsheet_value(key, cell) for key, cell in zip(effective, row)}
                                    for row in rows if any(cell.value is not None for cell in row))
                    if source == "return" and items:
                        if section in UNSUPPORTED_SECTIONS:
                            raise ParseError("The workbook includes an unsupported GSTR-2B section.")
                        if section in {"b2ba", "cdnra", "b2bcdnra"}:
                            for item in items:
                                item["document_type"] = "AMENDMENT"
                        if section in {"cdnr", "b2bcdnr"} and any(not item.get("document_type") for item in items):
                            raise ParseError("The worksheet contains a credit/debit note without a note type.")
                    result.extend(items)
                    if len(result) > MAX_ROWS:
                        raise ParseError("Too many spreadsheet records.")
                    break
    finally:
        book.close()
    return result


def spreadsheet_value(header, cell):
    value = cell.value
    if HEADERS.get(normalized(header)) == "invoice_number" and type(value) in (int, float):
        number_format = cell.number_format or ""
        if int(value) == value and value >= 0 and re.fullmatch(r"0{2,80}", number_format):
            return str(int(value)).zfill(len(number_format))
    return value


def text_row(text, recipient):
    row = {}
    for line in text.splitlines():
        label, divider, value = line.partition(":")
        if divider:
            row[label] = value.strip()
        else:
            parts = re.split(r"\s{2,}", line.strip(), maxsplit=1)
            if len(parts) == 2:
                row[parts[0]] = parts[1]
    data = tabular([row])
    merged = data[0] if data else {}
    if "demonstration tax invoice" in text.casefold():
        merged["data_source"] = "Demonstration"
    identifiers = set(GSTIN.findall(text.upper()))
    candidates = identifiers - {recipient, merged.get("recipient_gstin")}
    if len(candidates) == 1 and not merged.get("supplier_gstin"):
        merged["supplier_gstin"] = candidates.pop()
    return merged


def ocr(image):
    if image.width * image.height > 20_000_000:
        raise ParseError("The image exceeds the pixel limit.")
    try:
        data = pytesseract.image_to_data(image.convert("RGB"), output_type=pytesseract.Output.DICT, timeout=30)
    except pytesseract.TesseractNotFoundError:
        raise ParseError("Tesseract is required for scanned invoices.") from None
    lines = {}
    confidence = []
    for i, token in enumerate(data["text"]):
        if token.strip():
            mark = tuple(data[k][i] for k in ("page_num", "block_num", "par_num", "line_num"))
            lines.setdefault(mark, []).append(token)
            if float(data["conf"][i]) >= 0:
                confidence.append(float(data["conf"][i]))
    return "\n".join(" ".join(words) for words in lines.values()), round(float(np.mean(confidence))) if confidence else 0


def document(ext, raw, recipient, cancelled):
    if ext != ".pdf":
        with Image.open(BytesIO(raw), formats=["JPEG", "PNG"]) as image:
            text, confidence = ocr(image)
        return [text_row(text, recipient)], "OCR", confidence
    parts, confidences = [], []
    with fitz.open(stream=raw, filetype="pdf") as pdf:
        if pdf.needs_pass or not 1 <= len(pdf) <= 10:
            raise ParseError("Use an unlocked PDF of one to ten pages.")
        for page in pdf:
            if cancelled and cancelled():
                raise ParseError("Extraction stopped.")
            text = page.get_text()
            if len(text.strip()) < 30 or (page.get_images() and not text_row(text, recipient).get("invoice_number")):
                if page.rect.width * page.rect.height * 4 > 20_000_000:
                    raise ParseError("The scanned page exceeds the pixel limit.")
                view = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                text, confidence = ocr(Image.frombytes("RGB", (view.width, view.height), view.samples))
                confidences.append(confidence)
            parts.append(text)
    return [text_row("\n".join(parts), recipient)], "OCR" if confidences else "PDF text", min(confidences) if confidences else None


def parse_file(name, raw, source, period, recipient, cancelled=None):
    ext = Path(name).suffix.lower()
    if ext not in EXTENSIONS.get(source, set()):
        raise ParseError("This file type is unsupported for the selected source.")
    if not raw or len(raw) > LIMIT:
        raise ParseError("Choose a nonempty file of at most 15 MB.")
    try:
        if ext in {".pdf", ".png", ".jpg", ".jpeg"}:
            rows, method, confidence = document(ext, raw, recipient, cancelled)
        elif ext == ".json":
            rows, method, confidence = json_rows(raw, period, recipient), "JSON", None
        elif ext == ".xlsx":
            rows, method, confidence = spreadsheet(raw, source), "Excel", None
        else:
            rows, method, confidence = csv_rows(raw), "CSV", None
    except ParseError:
        raise
    except Exception:
        raise ParseError("Unable to read this file. Check the format and try again.") from None
    if not rows or len(rows) > MAX_ROWS:
        raise ParseError("The file must contain between 1 and 10,000 recognizable records.")
    return [{key: str(value) for key, value in row.items() if value is not None} for row in rows], method, confidence


