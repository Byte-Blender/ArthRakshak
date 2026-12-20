# backend/agents/document_ingest.py
"""
PDF -> LangChain `Document`s, with enough structure preserved to cite them.

Financial PDFs are not prose: they have numbered sections, headings, bullet
lists and tables. A fixed 500-character window cuts through all of that, so a
chunk can end mid-table-row and start with a heading that belongs to a
different topic. The chunker here works on *blocks* (heading / table row /
list item / paragraph) that are never split internally, starts a new chunk at
every heading, and prefixes each chunk with its heading so the chunk still
makes sense on its own.

`FinancialPDFLoader` is a LangChain `BaseLoader`: it yields `Document` objects
whose metadata carries source, page, section and chunk_index.
"""
import logging
import os
import re

import pdfplumber
from langchain_core.document_loaders import BaseLoader
from langchain_core.documents import Document

logger = logging.getLogger(__name__)

# A heading, roughly: numbered ("2. Loans", "3.1 Interest"), or a short
# ALL-CAPS line, or a known structural word. Deliberately conservative — a
# false heading only starts a new chunk, which is cheap; a missed heading
# merges two topics, which is not.
_NUMBERED = re.compile(r"^\d+(\.\d+)*\.?\s+\S")
_STRUCTURAL = re.compile(
    r"^(chapter|section|part|unit|annexure|appendix|table)\b", re.IGNORECASE
)
_LIST_ITEM = re.compile(r"^(\u2022|[-*•–]|\(?[a-zA-Z0-9]{1,2}[.)])\s+")
# Two or more spaces between words, or a pipe/₹ column, usually means a table
# row that pdfplumber kept on one line.
_TABLE_ROW = re.compile(r"\S\s{2,}\S|\|")


def extract_pages_from_pdf(pdf_path: str) -> list[dict]:
    """Returns [{"page": 1, "text": "..."}] so every chunk can name its page."""
    pages = []
    with pdfplumber.open(pdf_path) as pdf:
        for number, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            if text.strip():
                pages.append({"page": number, "text": text})
    return pages


def extract_text_from_pdf(pdf_path: str) -> str:
    """Extracts all text from a PDF, page by page."""
    return "\n\n".join(p["text"] for p in extract_pages_from_pdf(pdf_path))


def clean_text(text: str) -> str:
    """Basic cleanup — collapse excess whitespace, strip page artifacts."""
    text = re.sub(r'\n{3,}', '\n\n', text)   # collapse 3+ newlines to 2
    text = re.sub(r'[ \t]{2,}', ' ', text)    # collapse repeated spaces/tabs
    return text.strip()


def _looks_like_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 90:
        return False
    if stripped.endswith((".", ":", ",", ";")) and not _NUMBERED.match(stripped):
        return False
    if _NUMBERED.match(stripped) or _STRUCTURAL.match(stripped):
        return True
    letters = [c for c in stripped if c.isalpha()]
    # ALL CAPS headings: at least two words, no lowercase letters at all.
    return bool(letters) and len(letters) >= 4 and all(c.isupper() for c in letters)


def _block_kind(line: str) -> str:
    if _looks_like_heading(line):
        return "heading"
    if _TABLE_ROW.search(line):
        return "table"
    if _LIST_ITEM.match(line.strip()):
        return "list"
    return "prose"


def page_blocks(pages: list[dict]) -> list[dict]:
    """
    Turns pages into atomic blocks. A block is never split by the chunker, so
    a table row or a bullet survives intact.
    """
    blocks = []
    for page in pages:
        paragraph: list[str] = []
        page_number = page["page"]

        def flush():
            if paragraph:
                blocks.append({
                    "text": " ".join(part.strip() for part in paragraph),
                    "page": page_number,
                    "kind": "prose",
                })
                paragraph.clear()

        for raw_line in page["text"].splitlines():
            line = raw_line.strip()
            if not line:
                flush()
                continue

            kind = _block_kind(line)
            if kind == "prose":
                paragraph.append(line)
                continue

            # Headings, table rows and list items are their own block; keep any
            # prose already collected ahead of them.
            flush()
            blocks.append({"text": line, "page": page_number, "kind": kind})
        flush()
    return blocks


def _split_long_block(text: str, max_chars: int) -> list[str]:
    """Last resort for a single paragraph longer than a chunk."""
    if len(text) <= max_chars:
        return [text]

    pieces, current = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if len(current) + len(sentence) <= max_chars:
            current += (" " if current else "") + sentence
        else:
            if current:
                pieces.append(current.strip())
            current = sentence
    if current:
        pieces.append(current.strip())
    return [p for p in pieces if p]


def _tail(text: str, overlap: int) -> str:
    """Last whole sentences of a chunk, used to carry context forward."""
    if overlap <= 0:
        return ""
    tail = text[-overlap:]
    boundary = re.search(r"[.!?]\s+", tail)
    if boundary:
        tail = tail[boundary.end():]
    return tail.strip()


def chunk_blocks(blocks: list[dict], max_chars: int = 800, overlap: int = 100) -> list[dict]:
    """
    Packs blocks into chunks of at most `max_chars`, starting a fresh chunk at
    every heading and prefixing the heading onto the chunk body. A chunk never
    spans pages, and table rows form their own chunk rather than mixing with
    prose, so `[1] (file, page 4)` is always true of the whole chunk.
    """
    chunks: list[dict] = []
    section: str | None = None
    body = ""
    body_kind: str | None = None
    start_page = blocks[0]["page"] if blocks else 1
    index = 0

    def emit():
        nonlocal body, body_kind, index
        text = body.strip()
        if len(text) > 40:
            content = f"{section}\n{text}" if section else text
            chunks.append({
                "content": content,
                "page": start_page,
                "section": section,
                "chunk_index": index,
            })
            index += 1
        body = ""
        body_kind = None

    for block in blocks:
        text = block["text"].strip()
        if not text:
            continue

        if block["kind"] == "heading":
            emit()
            section = text
            start_page = block["page"]
            continue

        block_kind = "table" if block["kind"] == "table" else "prose"
        joiner = "\n" if block_kind == "table" else " "

        for piece in _split_long_block(text, max_chars):
            # New chunk when the kind changes, the page changes, or it is full.
            transitions = body and (
                body_kind != block_kind
                or block["page"] != start_page
                or len(body) + len(piece) + 1 > max_chars
            )
            if transitions:
                carry = _tail(body, overlap) if body_kind == "prose" and block_kind == "prose" else ""
                emit()
                body = (carry + joiner if carry else "") + piece
                body_kind = block_kind
                start_page = block["page"]
            else:
                if not body:
                    start_page = block["page"]
                    body_kind = block_kind
                body += (joiner if body else "") + piece

    emit()
    return chunks


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> list:
    """
    Legacy character-based splitter, kept for callers that only have a string.
    `chunk_blocks` is what ingestion uses.
    """
    sentences = re.split(r'(?<=[.!?])\s+', text)
    chunks = []
    current_chunk = ""

    for sentence in sentences:
        if len(current_chunk) + len(sentence) <= chunk_size:
            current_chunk += (" " if current_chunk else "") + sentence
        else:
            if current_chunk:
                chunks.append(current_chunk.strip())
            overlap_text = current_chunk[-overlap:] if len(current_chunk) > overlap else current_chunk
            current_chunk = overlap_text + " " + sentence

    if current_chunk:
        chunks.append(current_chunk.strip())

    chunks = [c for c in chunks if len(c) > 40]
    return chunks


class FinancialPDFLoader(BaseLoader):
    """
    LangChain document loader: a PDF becomes `Document`s with metadata
    {source, page, section, chunk_index}.
    """

    def __init__(self, file_path: str, max_chars: int = 800, overlap: int = 100):
        self.file_path = file_path
        self.max_chars = max_chars
        self.overlap = overlap

    def lazy_load(self):
        pages = extract_pages_from_pdf(self.file_path)
        if not pages:
            return

        chunks = chunk_blocks(
            page_blocks(pages), max_chars=self.max_chars, overlap=self.overlap
        )
        if not chunks:
            logger.warning(
                "%s produced no chunks from %d pages",
                os.path.basename(self.file_path), len(pages),
            )

        source = os.path.basename(self.file_path)
        for chunk in chunks:
            yield Document(
                page_content=chunk["content"],
                metadata={
                    "source": source,
                    "page": chunk["page"],
                    "section": chunk["section"],
                    "chunk_index": chunk["chunk_index"],
                },
            )


def process_pdf(pdf_path: str, max_chars: int = 800, overlap: int = 100) -> list[Document]:
    """Full pipeline: PDF -> LangChain Documents with page/section metadata."""
    return list(
        FinancialPDFLoader(pdf_path, max_chars=max_chars, overlap=overlap).lazy_load()
    )
