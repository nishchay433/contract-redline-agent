"""Deterministic contract clause splitter and document text loader."""

from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, asdict


WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

# Matches lines starting with "1. Heading.", "1.1 Heading:", "Section 1 - Heading", "ARTICLE I. Heading"
CLAUSE_START_RE = re.compile(
    r"^(?:"
    r"(?:SECTION|Section)\s+\d+(?:\.\d+)*[\.\:\-\–\—]?\s+.*|"
    r"(?:ARTICLE|Article)\s+[IVXLC\d]+[\.\:\-\–\—]?\s+.*|"
    r"\d+(?:\.\d+)*\.\s+[A-Z].*"
    r")$"
)

INLINE_HEADING_RE = re.compile(
    r"^((?:(?:SECTION|Section)\s+\d+(?:\.\d+)*|(?:ARTICLE|Article)\s+[IVXLC\d]+|\d+(?:\.\d+)*\.?)\s+[^.\n:]{1,80}[\.:])\s*(.*)$",
    re.DOTALL,
)


@dataclass
class Clause:
    id: str
    heading: str
    text: str
    is_preamble: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def extract_text_from_docx_bytes(data: bytes) -> str:
    """Extract paragraph and table text from a .docx file using stdlib zipfile/XML."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    body = root.find("w:body", WORD_NS)
    if body is None:
        return ""

    blocks: list[str] = []
    for child in body:
        tag = child.tag.split("}")[-1]
        if tag == "p":
            text = "".join(t.text or "" for t in child.findall(".//w:t", WORD_NS)).strip()
            if text:
                blocks.append(text)
        elif tag == "tbl":
            for row in child.findall(".//w:tr", WORD_NS):
                cells: list[str] = []
                for cell in row.findall("./w:tc", WORD_NS):
                    ctext = " ".join(
                        "".join(t.text or "" for t in p.findall(".//w:t", WORD_NS)).strip()
                        for p in cell.findall("./w:p", WORD_NS)
                    ).strip()
                    if ctext:
                        cells.append(ctext)
                if cells:
                    blocks.append(" | ".join(cells))
    return "\n\n".join(blocks)


def _split_heading_and_body(raw_block: str, index: int) -> tuple[str, str]:
    first_line, *rest = raw_block.splitlines()
    m = INLINE_HEADING_RE.match(raw_block.strip())
    if m:
        heading = m.group(1).strip().rstrip(".")
        return heading, raw_block.strip()
    if len(first_line) <= 90 and rest:
        return first_line.strip().rstrip("."), raw_block.strip()
    return f"Clause {index}", raw_block.strip()


def split_contract_into_clauses(contract_text: str) -> list[Clause]:
    """Split raw contract text into ordered Clause objects deterministically."""
    cleaned = contract_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", cleaned) if p.strip()]
    if not paragraphs:
        return []

    has_numbered_headings = any(CLAUSE_START_RE.match(p.splitlines()[0].strip()) for p in paragraphs)

    clauses: list[Clause] = []
    if has_numbered_headings:
        preamble_parts: list[str] = []
        current_lines: list[str] = []

        def flush_current() -> None:
            if not current_lines:
                return
            joined = "\n\n".join(current_lines).strip()
            idx = len([c for c in clauses if not c.is_preamble]) + 1
            heading, body = _split_heading_and_body(joined, idx)
            clauses.append(Clause(id=f"C{idx}", heading=heading, text=body, is_preamble=False))
            current_lines.clear()

        for p in paragraphs:
            first_line = p.splitlines()[0].strip()
            if CLAUSE_START_RE.match(first_line):
                if preamble_parts and not clauses:
                    clauses.append(
                        Clause(
                            id="PRE",
                            heading="Preamble",
                            text="\n\n".join(preamble_parts).strip(),
                            is_preamble=True,
                        )
                    )
                    preamble_parts.clear()
                flush_current()
                current_lines.append(p)
            else:
                if current_lines:
                    current_lines.append(p)
                else:
                    preamble_parts.append(p)

        flush_current()
        if preamble_parts and not clauses:
            clauses.append(
                Clause(
                    id="PRE",
                    heading="Preamble",
                    text="\n\n".join(preamble_parts).strip(),
                    is_preamble=True,
                )
            )
    else:
        for idx, p in enumerate(paragraphs, start=1):
            heading, body = _split_heading_and_body(p, idx)
            clauses.append(Clause(id=f"C{idx}", heading=heading, text=body, is_preamble=False))

    return clauses
