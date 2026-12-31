"""Extract comparison signatures without treating similar documents as interchangeable."""

from hashlib import sha256
from pathlib import Path
import re

from raai.db import encode


def _pdf_pages(path: Path) -> tuple[str, ...]:
    import pypdfium2
    from pypdf import PdfReader

    pdf = pypdfium2.PdfDocument(path)
    try:
        pages = []
        reader = PdfReader(path)
        if len(pdf) > 150 or any(page.get("/Annots") for page in reader.pages):
            return ()
        for index, source in enumerate(reader.pages):
            page = pdf[index]
            try:
                bitmap = page.render(scale=min(1.0, 1440 / max(page.get_size())))
                try:
                    image = bitmap.to_pil().convert("RGB")
                    text = " ".join((source.extract_text() or "").split())
                    envelope = repr((page.get_size(), image.size, text)).encode()
                    pages.append(sha256(envelope + image.tobytes()).hexdigest())
                finally:
                    bitmap.close()
            finally:
                page.close()
        return tuple(pages)
    finally:
        pdf.close()


def _slide_pages(path: Path) -> tuple[str, ...]:
    from pptx import Presentation

    presentation = Presentation(path)
    pages = []
    for slide in presentation.slides:
        # Include the layout, notes, image bytes and other relationship targets.
        targets = {
            rel.rId: rel.target_ref if rel.is_external else sha256(rel.target_part.blob).hexdigest()
            for rel in slide.part.rels.values()
        }
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame
            notes_text = notes.text if notes is not None else ""
        else:
            notes_text = ""
        xml = slide.element.xml
        pages.append(sha256(encode([xml, targets, notes_text]).encode()).hexdigest())
    return tuple(pages)


def signatures(path: Path) -> tuple[str, ...]:
    if path.stat().st_size > 50 * 1024**2:
        return ()
    try:
        if path.suffix.lower() == ".pdf":
            return _pdf_pages(path)
        if path.suffix.lower() == ".pptx":
            return _slide_pages(path)
    except Exception:
        # A failed comparison leaves both originals available and still permits normal ingestion.
        return ()
    return ()


def ordered_cover(shorter: tuple[str, ...], longer: tuple[str, ...]) -> list[int]:
    """Return one-based source positions when every unit is preserved in order."""
    matches = []
    cursor = iter(enumerate(longer, 1))
    for unit in shorter:
        for position, other in cursor:
            if unit == other:
                matches.append(position)
                break
        else:
            return []
    return matches


def deck_candidate(name: str) -> bool:
    suffix = Path(name).suffix.lower()
    return suffix == ".pptx" or (
        suffix == ".pdf"
        and bool(
            re.search(
                r"presentation|pitch|slides|poster|installment|deck|technical.validation|precision.livestock",
                name,
                re.I,
            )
        )
    )
