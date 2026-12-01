"""Resume file validation and text extraction (PDF, DOCX).

Validation is by content, not just the file name: a renamed .exe or a
macro-enabled Word file is rejected.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.ml.skills import extract_skills

MAX_DOCX_UNCOMPRESSED = 50 * 1024 * 1024   # zip-bomb guard
MAX_PDF_PAGES = 30
CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class InvalidResume(ValueError):
    pass


def detect_kind(filename: str, data: bytes, max_bytes: int) -> str:
    """Return 'pdf' or 'docx', or raise InvalidResume."""
    if not data:
        raise InvalidResume("File is empty")
    if len(data) > max_bytes:
        raise InvalidResume(f"File is larger than {max_bytes // (1024 * 1024)} MB")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise InvalidResume("Not a real PDF file")
        return "pdf"
    if ext == "docx":
        if not data.startswith(b"PK\x03\x04"):
            raise InvalidResume("Not a real DOCX file")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist())
                if "word/document.xml" not in names:
                    raise InvalidResume("Not a Word document")
                if sum(i.file_size for i in z.infolist()) > MAX_DOCX_UNCOMPRESSED:
                    raise InvalidResume("Document is too large when unpacked")
                if "word/vbaProject.bin" in names or \
                        b"macroEnabled" in z.read("[Content_Types].xml"):
                    raise InvalidResume("Macro-enabled documents are not accepted")
        except zipfile.BadZipFile:
            raise InvalidResume("Corrupt DOCX file")
        return "docx"
    raise InvalidResume("Only PDF and DOCX resumes are accepted")


def extract_text(kind: str, data: bytes) -> str:
    if kind == "pdf":
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise InvalidResume("Password-protected PDFs are not supported")
            pages = reader.pages[:MAX_PDF_PAGES]
            text = "\n".join((p.extract_text() or "") for p in pages)
        except PdfReadError:
            raise InvalidResume("Corrupt PDF file")
    else:
        from docx import Document
        doc = Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        text = "\n".join(parts)
    text = text.replace("\x00", "")
    return re.sub(r"[ \t]+", " ", text).strip()


# ---------------------------------------------------------------- experience

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_POINT = rf"(?:{_MONTH}\s*'?(\d{{4}})|(\d{{1,2}})/(\d{{4}})|(\d{{4}}))"
_END = rf"(?:{_POINT}|(present|current|now|till date|to date|ongoing))"
_RANGE = re.compile(_POINT + r"\s*(?:-|–|—|to)\s*" + _END, re.I)
_EDUCATION = re.compile(r"b\.?\s?tech|m\.?\s?tech|bachelor|master|university|college|"
                        r"school|cgpa|gpa|degree|b\.?e\b|b\.?sc|m\.?sc|mca|bca|class x",
                        re.I)


def _to_month(groups: tuple, today: date) -> int | None:
    mon, year, num_mon, num_year, bare_year = groups[:5]
    if mon and year:
        y, m = int(year), _MONTHS[mon[:3].lower()]
    elif num_mon and num_year:
        y, m = int(num_year), int(num_mon)
    elif bare_year:
        y, m = int(bare_year), 1
    else:
        return None
    if not (1970 <= y <= today.year + 1 and 1 <= m <= 12):
        return None
    return y * 12 + m - 1


def estimate_experience_years(text: str, today: date | None = None) -> Decimal | None:
    """Total years covered by date ranges in work history (overlaps merged,
    education lines ignored). An estimate; your profile's experience is
    what matching uses."""
    today = today or date.today()
    now = today.year * 12 + today.month - 1
    spans: list[tuple[int, int]] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        context = " ".join(lines[max(0, i - 1):i + 2])
        if _EDUCATION.search(context):
            continue
        for m in _RANGE.finditer(line):
            start = _to_month(m.groups()[:5], today)
            end_groups = m.groups()[5:10]
            end = now if m.group(11) else _to_month(end_groups, today)
            if start is None or end is None or end < start or end > now + 1:
                continue
            spans.append((start, end))
    if not spans:
        return None
    spans.sort()
    total, (cur_s, cur_e) = 0, spans[0]
    for s, e in spans[1:]:
        if s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    total += cur_e - cur_s
    years = Decimal(total) / 12
    return (years * 2).quantize(Decimal(1)) / 2 if years <= 50 else None


@dataclass
class ParsedResume:
    text: str
    skills: list[str]
    experience_years: Decimal | None
    warning: str | None


def parse_resume(kind: str, data: bytes) -> ParsedResume:
    text = extract_text(kind, data)
    if len(text.split()) < 30:
        return ParsedResume(text, [], None,
                            "Little or no text found. Is this a scanned image? "
                            "Upload a text-based PDF or DOCX for matching to work.")
    return ParsedResume(text, sorted(extract_skills(text)),
                        estimate_experience_years(text), None)
