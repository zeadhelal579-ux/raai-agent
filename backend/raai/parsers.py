# Extracts text and typed cells into location-aware evidence in an isolated process.
import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterable
from pathlib import Path

from raai.db import Problem

FORMATS = {
    ".md",
    ".txt",
    ".json",
    ".html",
    ".csv",
    ".pdf",
    ".xlsx",
    ".pptx",
    ".docx",
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
}
PARSER_VERSION = "4"
CHUNK_CHARS = 1700
MAX_ARCHIVE_BYTES = 300 * 1024 * 1024
MAX_CELLS = 300_000
MAX_UNITS = 5000


def piece(text: str, locator: str, typed: dict | None = None) -> dict:
    return {"text": text, "locator": locator, "typed": typed or {}}


def chunks(text: str, locator: str) -> list[dict]:
    output = []
    while text.strip():
        cut = len(text) if len(text) <= CHUNK_CHARS else text.rfind(" ", 900, CHUNK_CHARS)
        cut = CHUNK_CHARS if cut < 0 else cut
        output.append(piece(text[:cut].strip(), locator))
        if cut >= len(text):
            break
        text = text[max(1, cut - 110) :].lstrip()
    return output


def unit(
    kind: str, locator: str, items: list[dict], warning: str | None = None, *, section: str = ""
) -> dict:
    state = ("partial" if items else "failed") if warning else ("ok" if items else "blank_confirmed")
    return {
        "kind": kind,
        "locator": locator,
        "state": state,
        "warning": warning,
        "items": items,
        "section_key": " ".join(section.casefold().split()) or None,
    }


def verify_signature(path: Path, suffix: str) -> None:
    with path.open("rb") as stream:
        header = stream.read(1024)
    if suffix == ".pdf" and b"%PDF-" not in header:
        raise ValueError("INVALID_FILE_SIGNATURE")
    if suffix in {".xlsx", ".pptx", ".docx"}:
        required = {".xlsx": "xl/workbook.xml", ".pptx": "ppt/presentation.xml", ".docx": "word/document.xml"}
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if (
                len(entries) > 20_000
                or sum(entry.file_size for entry in entries) > MAX_ARCHIVE_BYTES
                or required[suffix] not in archive.namelist()
                or any(entry.flag_bits & 1 for entry in entries)
            ):
                raise ValueError("OFFICE_ARCHIVE_LIMIT_OR_SIGNATURE")


def read_text(path: Path) -> str:
    with path.open("rb") as stream:
        prefix = stream.read(4)
    encoding = "utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    with path.open(encoding=encoding, newline="") as stream:
        value = stream.read(12_000_001)
    if len(value) > 12_000_000 or "\0" in value:
        raise ValueError("TEXT_LIMIT_OR_ENCODING")
    return value


def text_units(path: Path) -> Iterable[dict]:
    lines = read_text(path).splitlines()
    for start in range(0, len(lines), 12):
        local = lines[start : start + 12]
        locator = f"Lines {start + 1}–{start + len(local)}"
        yield unit("lines", locator, chunks("\n".join(local), locator))


def markdown_units(path: Path) -> Iterable[dict]:
    lines = read_text(path).splitlines()
    headings: dict[int, str] = {}
    start, fenced = 0, False
    for index, line in enumerate(lines):
        if re.match(r"^\s{0,3}(?:\x60{3,}|~{3,})", line):
            fenced = not fenced
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line) if not fenced else None
        if match or index - start >= 12:
            if index > start:
                yield markdown_unit(lines[start:index], start, headings)
            start = index
        if match:
            level = len(match[1])
            headings = {depth: title for depth, title in headings.items() if depth < level}
            headings[level] = match[2][:250]
    if start < len(lines):
        yield markdown_unit(lines[start:], start, headings)


def markdown_unit(lines: list[str], start: int, headings: dict[int, str]) -> dict:
    locator = f"Lines {start + 1}–{start + len(lines)}"
    section = " / ".join(headings.values())
    evidence_location = f"{locator} · {section}" if section else locator
    return unit("lines", locator, chunks("\n".join(lines), evidence_location), section=section)


def csv_units(path: Path) -> Iterable[dict]:
    from io import StringIO

    text = read_text(path)
    if not text.strip():
        return
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(StringIO(text, newline=""), dialect, strict=True)
    header = next(reader, [])
    if path.stat().st_size > 5 * 1024**2:
        yield from profile_large_csv(reader, header, dialect.delimiter)
        return
    items = []
    warnings = False
    first = reader.line_num + 1
    for row in reader:
        locator = f"CSV line {reader.line_num}"
        if len(row) != len(header):
            warnings = True
        elif any(row):
            items.append(
                piece(
                    " | ".join(f"{key}: {value}" for key, value in zip(header, row)),
                    locator,
                    {"record": dict(zip(header, row)), "delimiter": dialect.delimiter},
                )
            )
        if len(items) >= 60 or reader.line_num - first >= 60:
            yield unit(
                "csv", f"Lines {first}–{reader.line_num}", items, "CSV_INVALID_ROWS" if warnings else None
            )
            first, items, warnings = reader.line_num + 1, [], False
    if items or warnings:
        yield unit("csv", f"Lines {first}–{reader.line_num}", items, "CSV_INVALID_ROWS" if warnings else None)


def profile_large_csv(reader, headers: list[str], delimiter: str) -> Iterable[dict]:
    from collections import deque

    sample = []
    tail = deque(maxlen=120)
    valid = invalid = 0
    for row in reader:
        if len(row) != len(headers):
            invalid += 1
        elif any(row):
            valid += 1
            record = (reader.line_num, row)
            if len(sample) < 120:
                sample.append(record)
            else:
                tail.append(record)
    label = "CSV profile · full file"
    profile = (
        f"CSV columns: {', '.join(headers)}. "
        f"Non-empty valid records: {valid}. Records with a column count mismatch: {invalid}. "
        "Search also includes a sample of first and last rows. Use the original CSV for row-level audit."
    )
    yield unit(
        "csv_profile",
        label,
        [
            piece(
                profile,
                label,
                {
                    "columns": headers,
                    "valid_records": valid,
                    "invalid_records": invalid,
                    "delimiter": delimiter,
                },
            )
        ],
    )
    for position, row in [*sample, *tail]:
        label = f"CSV line {position} · sampled"
        evidence = piece(" | ".join(f"{key}: {value}" for key, value in zip(headers, row)), label)
        yield unit("csv_sample", label, [evidence], "CSV_SAMPLE_ONLY")


def pdf_image(path: Path, page_index: int, destination: Path) -> None:
    import pypdfium2

    pdf = pypdfium2.PdfDocument(path)
    try:
        page = pdf[page_index]
        try:
            bitmap = page.render(scale=min(2, 2200 / max(page.get_size())))
            try:
                bitmap.to_pil().save(destination)
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        pdf.close()


def ocr(path: Path, language: str, locator: str) -> tuple[list[dict], str]:
    command = shutil.which("tesseract")
    if not command:
        return [], "OCR_RUNTIME_MISSING"
    process = subprocess.run(
        [command, str(path), "stdout", "-l", language, "tsv"], capture_output=True, timeout=45, check=False
    )
    if process.returncode:
        return [], "OCR_FAILED_OR_LANGUAGE_MISSING"
    words = list(
        csv.DictReader(process.stdout.decode("utf-8", errors="replace").splitlines(), delimiter="\t")
    )
    text = " ".join(word["text"] for word in words if word.get("text"))
    confidences = [float(word["conf"]) for word in words if word.get("text") and word.get("conf")]
    items = chunks(text, locator)
    for item in items:
        item["typed"]["ocr_confidence"] = round(sum(confidences) / len(confidences), 1) if confidences else 0
    return items, "OCR_REVIEW_REQUIRED"


def pdf_units(path: Path, language: str) -> Iterable[dict]:
    from pypdf import PdfReader

    with path.open("rb") as source, tempfile.TemporaryDirectory(dir=path.parents[2] / "staging") as temp:
        reader = PdfReader(source)
        if reader.is_encrypted:
            raise ValueError("ENCRYPTED_PDF")
        for index, page in enumerate(reader.pages):
            locator = f"PDF page {index + 1}"
            try:
                text = page.extract_text() or ""
                if text.strip():
                    yield unit("pdf", locator, chunks(text, locator))
                else:
                    image = Path(temp) / "page.png"
                    pdf_image(path, index, image)
                    items, warning = ocr(image, language, locator)
                    yield unit("pdf", locator, items, warning)
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
                yield unit("pdf", locator, [], "PAGE_READ_FAILED")


def spreadsheet_units(path: Path) -> Iterable[dict]:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    with path.open("rb") as formulas_source, path.open("rb") as values_source:
        book = load_workbook(formulas_source, read_only=True, data_only=False, keep_links=False)
        cached = load_workbook(values_source, read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book:
                if (sheet.max_row or 0) * (sheet.max_column or 0) > MAX_CELLS:
                    yield unit("sheet", sheet.title, [], "SHEET_CELL_LIMIT")
                    continue
                items, missing, headers = [], False, {}
                for row_number, (formulas, values) in enumerate(zip(sheet.rows, cached[sheet.title].rows), 1):
                    for col, (cell, cached_cell) in enumerate(zip(formulas, values), 1):
                        if cell.value is None:
                            continue
                        coordinate = f"{get_column_letter(col)}{row_number}"
                        if row_number == 1 and isinstance(cell.value, str) and cell.data_type != "f":
                            headers[col] = cell.value
                        formula = str(cell.value) if cell.data_type == "f" else None
                        value = cached_cell.value if formula else cell.value
                        missing |= value is None
                        locator = f"{sheet.title}!{coordinate}"
                        header = headers.get(col, "")
                        number_format = cell.number_format or ""
                        display = str(value) if value is not None else "No cached result"
                        if (
                            isinstance(value, (int, float))
                            and not isinstance(value, bool)
                            and "%" in number_format
                        ):
                            from decimal import Decimal

                            display = f"{Decimal(str(value)) * 100}%"
                        line = f"{header + ': ' if header else ''}{display}"
                        items.append(
                            piece(
                                line,
                                locator,
                                {
                                    "value": str(value) if value is not None else None,
                                    "formula": formula,
                                    "number_format": number_format,
                                    "hidden": sheet.sheet_state != "visible",
                                    "header": header,
                                    "row": row_number,
                                    "column": col,
                                },
                            )
                        )
                yield unit("sheet", sheet.title, items, "FORMULA_CACHE_MISSING" if missing else None)
        finally:
            cached.close()
            book.close()


def slide_units(path: Path, language: str) -> Iterable[dict]:
    from io import BytesIO

    from PIL import Image
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    with path.open("rb") as stream:
        presentation = Presentation(stream)
    with tempfile.TemporaryDirectory(dir=path.parents[2] / "staging") as temp:
        for ordinal, slide in enumerate(presentation.slides, 1):
            locator = f"Slide {ordinal}"
            texts = [shape.text for shape in slide.shapes if shape.has_text_frame]
            for shape in slide.shapes:
                if shape.has_table:
                    texts.extend(" | ".join(cell.text for cell in row.cells) for row in shape.table.rows)
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                texts.append(slide.notes_slide.notes_text_frame.text)
            items = chunks("\n".join(texts), locator)
            pictures = [shape for shape in slide.shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
            warning = (
                "VISUAL_REVIEW_REQUIRED"
                if pictures or any(shape.has_chart for shape in slide.shapes)
                else None
            )
            if not items and pictures:
                image_path = Path(temp) / "slide.png"
                for number, shape in enumerate(pictures[:3], 1):
                    try:
                        with Image.open(BytesIO(shape.image.blob)) as image:
                            if min(image.size) < 180 or image.width * image.height > 25_000_000:
                                continue
                            image.thumbnail((1800, 1800))
                            image.convert("RGB").save(image_path)
                        found, _ = ocr(image_path, language, f"{locator} · Image {number}")
                        items.extend(found)
                    except (ValueError, OSError, subprocess.TimeoutExpired):
                        continue
                if items:
                    warning = "OCR_REVIEW_REQUIRED"
            yield unit("slide", locator, items, warning)


def document_units(path: Path) -> Iterable[dict]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    with path.open("rb") as stream:
        document = Document(stream)
    headings: dict[int, str] = {}
    for ordinal, block in enumerate(document.iter_inner_content(), 1):
        if isinstance(block, Paragraph):
            style = block.style.name if block.style else ""
            match = re.fullmatch(r"Heading (\d+)", style)
            if match:
                level = int(match[1])
                headings = {depth: title for depth, title in headings.items() if depth < level}
                headings[level] = block.text
            locator = f"{' / '.join(headings.values()) or 'Document'} · Block {ordinal}"
            yield unit(
                "paragraph", locator, chunks(block.text, locator), section=" / ".join(headings.values())
            )
        elif isinstance(block, Table):
            locator = f"{' / '.join(headings.values()) or 'Document'} · Table block {ordinal}"
            items = [
                piece(" | ".join(cell.text for cell in row.cells), f"{locator}, row {index}")
                for index, row in enumerate(block.rows, 1)
            ]
            yield unit("table", locator, items, section=" / ".join(headings.values()))


def parse(path: Path, suffix: str, language: str) -> dict:
    if suffix not in FORMATS:
        return {"status": "unsupported", "units": [], "warning": "UNSUPPORTED_FORMAT"}
    verify_signature(path, suffix)
    readers = {
        ".md": markdown_units,
        ".txt": text_units,
        ".json": text_units,
        ".html": text_units,
        ".csv": csv_units,
        ".xlsx": spreadsheet_units,
        ".docx": document_units,
    }
    if suffix == ".pdf":
        sequence = pdf_units(path, language)
    elif suffix == ".pptx":
        sequence = slide_units(path, language)
    elif suffix in readers:
        sequence = readers[suffix](path)
    else:
        from PIL import Image

        with Image.open(path) as image:
            image.verify()
        items, warning = ocr(path, language, "Image")
        sequence = [unit("image", "Image", items, warning)]
    units = []
    evidence_count = 0
    for entry in sequence:
        evidence_count += len(entry["items"])
        if len(units) >= MAX_UNITS or evidence_count > 80_000:
            raise ValueError("PARSE_OUTPUT_LIMIT")
        units.append(entry)
    warnings = any(item["warning"] for item in units)
    has_text = any(item["items"] for item in units)
    status = ("partial" if has_text else "failed") if warnings else "parsed"
    return {"status": status, "units": units, "warning": None}


def read_isolated(path: Path, suffix: str, language: str) -> dict:
    try:
        process = subprocess.run(
            [sys.executable, "-m", "raai.parsers", str(path), suffix, language],
            capture_output=True,
            timeout=180,
            check=False,
        )
        if process.returncode:
            raise Problem("PARSE_FAILED", "The file could not be read.")
        if len(process.stdout) > 55_000_000:
            raise Problem("PARSE_OUTPUT_LIMIT", "The extracted content exceeds the processing limit.")
        return json.loads(process.stdout)
    except subprocess.TimeoutExpired as error:
        raise Problem("PARSE_TIMEOUT", "File extraction timed out.") from error


def render_pdf_isolated(path: Path, page_index: int, destination: Path) -> None:
    try:
        process = subprocess.run(
            [sys.executable, "-m", "raai.parsers", "--preview", str(path), str(page_index), str(destination)],
            capture_output=True,
            timeout=40,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise Problem("PREVIEW_TIMEOUT", "The page took too long to render.", 503) from error
    if process.returncode or not destination.is_file():
        raise Problem("PREVIEW_UNAVAILABLE", "The selected page could not be rendered.", 422)


if __name__ == "__main__":
    if sys.argv[1] == "--preview":
        pdf_image(Path(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4]))
        sys.exit(0)
    try:
        result = parse(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
    except Exception as error:
        code = str(error) if str(error).isupper() and len(str(error)) < 80 else "PARSE_FAILED"
        result = {"status": "failed", "units": [], "warning": code}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
