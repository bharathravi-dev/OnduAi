"""Turn an uploaded file into headed sections of plain text, then into chunks that fit the embedding model."""

import io
import re
import zipfile
from dataclasses import dataclass, field

MAX_CHARACTERS = 2_000_000
MAX_PAGES = 500
MAX_UNPACKED = 50 * 1024 * 1024
TARGET, OVERLAP = 350, 50  # estimated tokens; the model reads at most 512
TYPES = frozenset({"txt", "md", "pdf", "docx"})
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")


class UnreadableFile(ValueError):
    """The message is shown to the user."""


@dataclass
class Section:
    headings: list[str]
    paragraphs: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Chunk:
    text: str
    headings: list[str]
    tokens: int


def read_file(name: str, content: bytes) -> list[Section]:
    kind = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if kind not in TYPES:
        raise UnreadableFile("Upload a .pdf, .docx, .md or .txt file")
    try:
        if kind == "pdf":
            sections = _pdf(content)
        elif kind == "docx":
            sections = _docx(content)
        else:
            sections = _markdown(content.decode("utf-8-sig"), headings=kind == "md")
    except UnreadableFile:
        raise
    except Exception as exc:  # the parsers raise many kinds of error for a damaged file
        raise UnreadableFile("The file is damaged or is not the type its name says") from exc
    size = sum(len(p) for s in sections for p in s.paragraphs)
    if size > MAX_CHARACTERS:
        raise UnreadableFile("The document has too much text")
    if not size:
        raise UnreadableFile("No text was found. A scanned document needs text recognition first")
    return [s for s in sections if s.paragraphs]


def _markdown(text: str, headings: bool) -> list[Section]:
    sections, path = [Section([])], list[tuple[int, str]]()
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\x00", "")):
        lines: list[str] = []
        for line in block.splitlines():
            found = HEADING.match(line) if headings else None
            if found is None:
                lines.append(line)
                continue
            if "".join(lines).strip():
                sections[-1].paragraphs.append("\n".join(lines).strip())
            lines, level = [], len(found[1])
            path = [p for p in path if p[0] < level] + [(level, found[2])]
            sections.append(Section([title for _level, title in path]))
        if "".join(lines).strip():
            sections[-1].paragraphs.append("\n".join(lines).strip())
    return sections


def _pdf(content: bytes) -> list[Section]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted:
        raise UnreadableFile("The PDF is protected with a password")
    if len(reader.pages) > MAX_PAGES:
        raise UnreadableFile(f"The PDF has more than {MAX_PAGES} pages")
    sections = []
    for number, page in enumerate(reader.pages, 1):
        text = page.extract_text().replace("\x00", "")
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        sections.append(Section([f"Page {number}"], paragraphs))
    return sections


def _docx(content: bytes) -> list[Section]:
    from docx import Document
    from docx.table import Table

    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED:
            raise UnreadableFile("The document is too large when unpacked")
    sections, path = [Section([])], list[tuple[int, str]]()
    for item in Document(io.BytesIO(content)).iter_inner_content():
        if isinstance(item, Table):
            rows = [" | ".join(c.text.strip() for c in row.cells) for row in item.rows]
            sections[-1].paragraphs.append("\n".join(rows))
            continue
        text, style = item.text.strip(), (item.style.name or "") if item.style else ""
        if not text:
            continue
        found = re.fullmatch(r"Heading (\d)", style)
        if found:
            path = [p for p in path if p[0] < int(found[1])] + [(int(found[1]), text)]
            sections.append(Section([title for _level, title in path]))
        else:
            sections[-1].paragraphs.append(text)
    return sections


def estimate_tokens(text: str) -> int:
    """A slight over-estimate, so a chunk never passes the model's limit and is never cut silently."""
    return sum(1 + max(len(w) - 1, 0) // 5 for w in re.findall(r"\w+|[^\w\s]", text))


def split(sections: list[Section]) -> list[Chunk]:
    """Chunks stay inside one section. Neighbours share about 50 tokens, so no sentence loses its context."""
    chunks = []
    for section in sections:
        current: list[str] = []
        size = 0
        for piece in _pieces(section):
            tokens = estimate_tokens(piece)
            if current and size + tokens > TARGET:
                chunks.append(_chunk(current, section))
                current, size = _tail(current)
                if size + tokens > TARGET:
                    current, size = [], 0
            current.append(piece)
            size += tokens
        if current:
            chunks.append(_chunk(current, section))
    return chunks


def _pieces(section: Section) -> list[str]:
    """Sentences; one longer than a whole chunk is cut between words, or inside a word if it must be."""
    pieces = []
    for paragraph in section.paragraphs:
        for sentence in re.split(r"(?<=[.!?])\s+|\n", paragraph):
            words = [w[i : i + 200] for w in sentence.split() for i in range(0, len(w), 200)]
            part: list[str] = []
            size = 0
            for word in words:
                tokens = estimate_tokens(word)
                if part and size + tokens > TARGET:
                    pieces.append(" ".join(part))
                    part, size = [], 0
                part.append(word)
                size += tokens
            if part:
                pieces.append(" ".join(part))
    return pieces


def _tail(pieces: list[str]) -> tuple[list[str], int]:
    kept: list[str] = []
    size = 0
    for piece in reversed(pieces):
        tokens = estimate_tokens(piece)
        if size + tokens > OVERLAP:
            break
        kept.insert(0, piece)
        size += tokens
    return kept, size


def _chunk(pieces: list[str], section: Section) -> Chunk:
    text = " ".join(pieces)
    return Chunk(text, section.headings, estimate_tokens(text))
