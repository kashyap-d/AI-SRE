"""Split Markdown runbooks and incident reports into searchable chunks.

Each chunk is one `##` section, prefixed with the document title, so a chunk still makes sense on its own
("payment — Actions: roll back…") when the model sees it without the rest of the file.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

MAX_WORDS = 300  # ~400 tokens; longer sections are split by paragraph


@dataclass(frozen=True)
class Doc:
    doc_id: str  # e.g. "runbooks/payment"
    kind: str  # runbook | incident_report
    service: str  # a demo service, or "general"
    title: str
    body: str
    source: str  # where it came from, for citations


@dataclass(frozen=True)
class Chunk:
    doc_id: str
    kind: str
    service: str
    heading: str
    content: str
    source: str


_FRONTMATTER = re.compile(r"^---\n(.*?)\n---\n", re.S)


def parse_markdown(text: str, doc_id: str, source: str) -> Doc:
    meta: dict[str, str] = {}
    if m := _FRONTMATTER.match(text):
        meta = yaml.safe_load(m.group(1)) or {}
        text = text[m.end() :]
    title_match = re.search(r"^# (.+)$", text, re.M)
    title = title_match.group(1).strip() if title_match else doc_id
    return Doc(
        doc_id, str(meta.get("kind", "runbook")), str(meta.get("service", "general")), title, text, source
    )


def load_dir(kb_dir: Path) -> list[Doc]:
    docs = []
    for path in sorted(kb_dir.rglob("*.md")):
        rel = path.relative_to(kb_dir)
        docs.append(parse_markdown(path.read_text(), str(rel.with_suffix("")), f"kb/{rel}"))
    return docs


def _split_long(text: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    for para in re.split(r"\n\s*\n", text.strip()):
        if current and len(" ".join([*current, para]).split()) > MAX_WORDS:
            parts.append("\n\n".join(current))
            current = []
        current.append(para)
    if current:
        parts.append("\n\n".join(current))
    return parts


def chunk(doc: Doc) -> list[Chunk]:
    """One chunk per `##` section (the text before the first section becomes an "Overview" chunk)."""
    body = re.sub(r"^# .+\n", "", doc.body, count=1, flags=re.M)
    sections: list[tuple[str, str]] = []
    heading = "Overview"
    lines: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            sections.append((heading, "\n".join(lines)))
            heading, lines = line[3:].strip(), []
        else:
            lines.append(line)
    sections.append((heading, "\n".join(lines)))

    chunks = []
    for heading, text in sections:
        if not text.strip():
            continue
        anchor = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")
        for part in _split_long(text):
            content = f"{doc.title} — {heading}\n\n{part.strip()}"
            chunks.append(
                Chunk(doc.doc_id, doc.kind, doc.service, heading, content, f"{doc.source}#{anchor}")
            )
    return chunks
