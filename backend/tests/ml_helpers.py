"""Test doubles for matching: a deterministic embedder and resume file builders."""
import io
import re
import zlib

import numpy as np

RESUME_TEXT = """Asha Example
Python Backend Developer
Skills: Python, FastAPI, SQLAlchemy, PostgreSQL, Redis, Docker, AWS, LangChain, RAG, LLMs
Experience
Software Engineer, Acme Tech, Noida   Jan 2023 - Present
Built REST APIs with FastAPI and PostgreSQL; shipped a RAG assistant using LangChain.
Junior Developer, Beta Labs   Jun 2022 - Dec 2022
Wrote Python services and Docker deployments on AWS.
Education
B.Tech Computer Science, Some University   2018 - 2022
"""


class FakeEmbedder:
    """Bag-of-words hashed into 384 dims: texts sharing words get high cosine."""
    name = "fake-bow"

    def embed(self, texts):
        out = np.zeros((len(texts), 384), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in re.findall(r"[a-z0-9+#]+", t.lower()):
                out[i, zlib.crc32(w.encode()) % 384] += 1
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)


def make_docx(text: str = RESUME_TEXT) -> bytes:
    from docx import Document
    doc = Document()
    for line in text.splitlines():
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make_pdf(text: str = RESUME_TEXT) -> bytes:
    """Minimal valid one-page PDF with real (extractable) text."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    lines = " T* ".join(f"({esc(line)}) Tj" for line in text.splitlines())
    stream = f"BT /F1 10 Tf 40 760 Td 14 TL {lines} ET".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)
