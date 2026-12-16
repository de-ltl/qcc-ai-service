"""Turn an uploaded step document into text + tables + chart data + images.

Native PowerPoint charts carry their numbers inside the file, so we read them
directly instead of asking the vision model to read bar heights off a picture.
Pictures (screenshots of Excel charts, flow diagrams) are passed to the VLM.
"""
from __future__ import annotations

import base64
import io
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ParsedDoc:
    slides: list[dict] = field(default_factory=list)  # one dict per slide/page
    images: list[str] = field(default_factory=list)   # data URIs for the VLM

    def as_prompt_text(self) -> str:
        parts = []
        for s in self.slides:
            parts.append(f"=== Slide/Page {s['index']} ===")
            if s.get("text"):
                parts.append("TEXT:\n" + s["text"])
            for t_i, table in enumerate(s.get("tables", []), 1):
                rows = [" | ".join(r) for r in table]
                parts.append(f"TABLE {t_i}:\n" + "\n".join(rows))
            for c_i, chart in enumerate(s.get("charts", []), 1):
                parts.append(
                    f"NATIVE CHART {c_i} (type={chart['type']}, title={chart.get('title')!r}):\n"
                    f"categories={chart['categories']}\n"
                    + "\n".join(f"series {ser['name']!r}={ser['values']}" for ser in chart["series"])
                )
            if s.get("image_ids"):
                parts.append(f"IMAGES ON THIS SLIDE: {s['image_ids']}")
        return "\n\n".join(parts)


def _data_uri(blob: bytes, ext: str) -> str:
    mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "gif": "gif", "bmp": "bmp"}.get(ext.lower(), "png")
    return f"data:image/{mime};base64," + base64.b64encode(blob).decode()


def parse_pptx(blob: bytes) -> ParsedDoc:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(io.BytesIO(blob))
    doc = ParsedDoc()
    for idx, slide in enumerate(prs.slides, 1):
        entry = {"index": idx, "text": "", "tables": [], "charts": [], "image_ids": []}
        texts = []

        def walk(shapes):
            for shp in shapes:
                if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
                    walk(shp.shapes)
                    continue
                if getattr(shp, "has_text_frame", False) and shp.text_frame.text.strip():
                    texts.append(shp.text_frame.text.strip())
                if getattr(shp, "has_table", False):
                    entry["tables"].append(
                        [[c.text.strip() for c in row.cells] for row in shp.table.rows]
                    )
                if getattr(shp, "has_chart", False):
                    ch = shp.chart
                    plot = ch.plots[0] if len(ch.plots) else None
                    cats = [str(c) for c in plot.categories] if plot is not None else []
                    series = []
                    for p in ch.plots:
                        for ser in p.series:
                            series.append({"name": ser.name, "values": list(ser.values)})
                    title = ch.chart_title.text_frame.text if ch.has_title else None
                    entry["charts"].append(
                        {"type": str(ch.chart_type), "title": title, "categories": cats, "series": series}
                    )
                if shp.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    img = shp.image
                    doc.images.append(_data_uri(img.blob, img.ext))
                    entry["image_ids"].append(f"img{len(doc.images)}")

        walk(slide.shapes)
        entry["text"] = "\n".join(texts)
        doc.slides.append(entry)
    return doc


def parse_pdf(blob: bytes) -> ParsedDoc:
    """Text via pypdf if available, plus page renders via pdftoppm if installed."""
    doc = ParsedDoc()
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(blob))
        for i, page in enumerate(reader.pages, 1):
            doc.slides.append({"index": i, "text": page.extract_text() or "", "tables": [], "charts": [], "image_ids": []})
    except ImportError:
        pass
    if shutil.which("pdftoppm"):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.pdf"
            src.write_bytes(blob)
            subprocess.run(["pdftoppm", "-r", "110", "-png", str(src), str(Path(td) / "p")], check=True)
            for i, png in enumerate(sorted(Path(td).glob("p-*.png")), 1):
                doc.images.append(_data_uri(png.read_bytes(), "png"))
                if i <= len(doc.slides):
                    doc.slides[i - 1]["image_ids"].append(f"img{len(doc.images)}")
    return doc


def parse_document(filename: str, blob: bytes) -> ParsedDoc:
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext == "pptx":
        return parse_pptx(blob)
    if ext == "pdf":
        return parse_pdf(blob)
    if ext in {"txt", "md"}:
        return ParsedDoc(slides=[{"index": 1, "text": blob.decode("utf-8", "replace"), "tables": [], "charts": [], "image_ids": []}])
    raise ValueError(f"Unsupported file type: .{ext} (supported: pptx, pdf, txt, md)")
