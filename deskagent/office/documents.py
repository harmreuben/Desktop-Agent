"""Word, PowerPoint and PDF files: read text, create new documents, merge PDFs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from deskagent.core.errors import EnvironmentProblem

MAX_TEXT = 30_000


def _cap(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + f"\n[truncated: {len(text)} characters in total]"


# ───────────── Word ─────────────

def read_docx(path: Path) -> dict[str, Any]:
    from docx import Document

    try:
        doc = Document(path)
    except Exception as exc:
        raise EnvironmentProblem(f"Could not open {path.name}: {exc}") from exc
    lines, headings = [], []
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style = (para.style.name or "").lower()
        if style.startswith("heading") or style == "title":
            headings.append(text)
            lines.append(f"\n# {text}")
        elif "list" in style:
            lines.append(f"• {text}")
        else:
            lines.append(text)
    for t, table in enumerate(doc.tables, start=1):
        lines.append(f"\n[Table {t}]")
        for row in table.rows:
            lines.append(" | ".join(cell.text.strip() for cell in row.cells))
    return {"text": _cap("\n".join(lines).strip()), "headings": headings, "tables": len(doc.tables),
            "paragraphs": len(doc.paragraphs)}


def create_docx(target: Path, title: str, sections: list[dict[str, Any]]) -> dict[str, Any]:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)
    doc.add_heading(title, level=0)
    headings = 0
    for section in sections:
        if section.get("heading"):
            doc.add_heading(section["heading"], level=1)
            headings += 1
        for paragraph in section.get("paragraphs") or []:
            doc.add_paragraph(str(paragraph))
        for bullet in section.get("bullets") or []:
            doc.add_paragraph(str(bullet), style="List Bullet")
        table = section.get("table")
        if table and table.get("header"):
            header = [str(h) for h in table["header"]]
            rows = table.get("rows") or []
            grid = doc.add_table(rows=1, cols=len(header))
            grid.style = "Light Grid Accent 1"
            for cell, text in zip(grid.rows[0].cells, header):
                cell.text = text
            for row in rows:
                cells = grid.add_row().cells
                for cell, value in zip(cells, row):
                    cell.text = "" if value is None else str(value)
    doc.save(target)
    return {"headings": headings, "sections": len(sections)}


# ───────────── PowerPoint ─────────────

def read_pptx(path: Path) -> dict[str, Any]:
    from pptx import Presentation

    try:
        deck = Presentation(path)
    except Exception as exc:
        raise EnvironmentProblem(f"Could not open {path.name}: {exc}") from exc
    lines = []
    for number, slide in enumerate(deck.slides, start=1):
        lines.append(f"\n[Slide {number}]")
        for shape in slide.shapes:
            if shape.has_text_frame:
                for para in shape.text_frame.paragraphs:
                    text = "".join(run.text for run in para.runs).strip()
                    if text:
                        lines.append(("  " * para.level) + text)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            lines.append(f"  (notes) {slide.notes_slide.notes_text_frame.text.strip()}")
    return {"text": _cap("\n".join(lines).strip()), "slides": len(deck.slides)}


def create_pptx(target: Path, title: str, subtitle: str | None, slides: list[dict[str, Any]]) -> dict[str, Any]:
    from pptx import Presentation
    from pptx.util import Pt

    deck = Presentation()
    first = deck.slides.add_slide(deck.slide_layouts[0])
    first.shapes.title.text = title
    if subtitle and len(first.placeholders) > 1:
        first.placeholders[1].text = subtitle
    for spec in slides:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = str(spec.get("title", ""))
        body = slide.placeholders[1].text_frame
        bullets = [str(b) for b in spec.get("bullets") or []]
        body.text = bullets[0] if bullets else ""
        for bullet in bullets[1:]:
            para = body.add_paragraph()
            para.text = bullet
        for para in body.paragraphs:
            for run in para.runs:
                run.font.size = Pt(20)
        if spec.get("notes"):
            slide.notes_slide.notes_text_frame.text = str(spec["notes"])
    deck.save(target)
    return {"slides": len(deck.slides)}


# ───────────── PDF ─────────────

def read_pdf(path: Path, max_pages: int = 30) -> dict[str, Any]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(path)
    except Exception as exc:
        raise EnvironmentProblem(f"Could not open {path.name}: {exc}") from exc
    if reader.is_encrypted:
        raise EnvironmentProblem(f"{path.name} is password-protected.")
    pages = []
    for number, page in enumerate(reader.pages[:max_pages], start=1):
        pages.append(f"[Page {number}]\n{(page.extract_text() or '').strip()}")
    text = "\n\n".join(pages)
    note = ""
    if not any(p.split("\n", 1)[-1].strip() for p in pages):
        note = " (no text layer: this looks like a scanned PDF)"
    return {"text": _cap(text), "pages": len(reader.pages), "note": note}


def merge_pdfs(sources: list[Path], target: Path) -> dict[str, Any]:
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    total = 0
    for source in sources:
        reader = PdfReader(source)
        if reader.is_encrypted:
            raise EnvironmentProblem(f"{source.name} is password-protected.")
        for page in reader.pages:
            writer.add_page(page)
            total += 1
    with open(target, "wb") as handle:
        writer.write(handle)
    return {"pages": total, "files": len(sources)}
