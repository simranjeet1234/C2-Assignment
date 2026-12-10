"""Markdown + YAML frontmatter parser and heading-aware chunker."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)
HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
SUBSECTION_NUM_RE = re.compile(r"^(\d+\.\d+)\b")


def slugify(text: str) -> str:
    """Convert heading text to a lowercase hyphenated identifier."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return cleaned


def _parse_version(version: str) -> tuple[int, ...]:
    parts: list[int] = []
    for token in str(version).split("."):
        digits = re.match(r"(\d+)", token.strip())
        parts.append(int(digits.group(1)) if digits else 0)
    return tuple(parts)


@dataclass
class DocumentSection:
    """A single logical section or subsection extracted from a document."""

    doc_id: str
    title: str
    team: str
    date: str
    version: str
    status: str
    chapter: str
    subsection: str
    section: str
    section_id: str
    aliases: list[str]
    text: str
    embedding_text: str
    chunk_index: int


@dataclass
class ParsedDocument:
    """Parsed document metadata and extracted sections."""

    source_path: str
    doc_id: str
    title: str
    team: str
    date: str
    version: str
    status: str
    metadata: dict
    sections: list[DocumentSection] = field(default_factory=list)


def parse_markdown_file(
    path: Path,
    chunk_mode: Literal["chapter", "subsection"] = "subsection",
) -> ParsedDocument:
    """Parse a Markdown file with YAML frontmatter into a ParsedDocument."""
    raw = path.read_text(encoding="utf-8")
    match = FRONTMATTER_RE.match(raw)
    if not match:
        raise ValueError(f"Missing YAML frontmatter in {path}")

    fm_raw, body = match.group(1), match.group(2)
    meta = yaml.safe_load(fm_raw) or {}

    doc_id = str(meta["doc_id"]).strip()
    title = str(meta["title"]).strip()
    team = str(meta["team"]).strip().lower()
    date = str(meta["date"]).strip()
    version = str(meta["version"]).strip()
    status = str(meta.get("status", "current")).strip()

    sections = _split_markdown_sections(
        body=body,
        doc_id=doc_id,
        title=title,
        team=team,
        date=date,
        version=version,
        status=status,
        chunk_mode=chunk_mode,
    )

    return ParsedDocument(
        source_path=str(path),
        doc_id=doc_id,
        title=title,
        team=team,
        date=date,
        version=version,
        status=status,
        metadata=meta,
        sections=sections,
    )


def _split_markdown_sections(
    *,
    body: str,
    doc_id: str,
    title: str,
    team: str,
    date: str,
    version: str,
    status: str,
    chunk_mode: Literal["chapter", "subsection"],
) -> list[DocumentSection]:
    """Split markdown body by ## chapters or ### subsections."""
    current_h2 = ""
    current_h3 = ""
    buffer: list[str] = []
    raw_blocks: list[tuple[str, str, str]] = []

    def flush() -> None:
        text = "\n".join(buffer).strip()
        if text and current_h2:
            raw_blocks.append((current_h2, current_h3, text))
        buffer.clear()

    for line in body.splitlines():
        heading_match = HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()
            if level == 1:
                continue
            if level == 2:
                flush()
                current_h2 = heading_text
                current_h3 = ""
                continue
            if level == 3:
                if chunk_mode == "subsection":
                    flush()
                    current_h3 = heading_text
                else:
                    buffer.append(line)
                continue
        buffer.append(line)

    flush()

    sections: list[DocumentSection] = []
    for idx, (chapter, subsection, text) in enumerate(raw_blocks):
        if subsection:
            section_display = f"{chapter} > {subsection}"
            primary_id = slugify(subsection)
        else:
            section_display = chapter
            primary_id = slugify(chapter)

        aliases = {
            primary_id,
            slugify(section_display),
            slugify(chapter),
            section_display.lower(),
            chapter.lower(),
        }
        if subsection:
            aliases.add(subsection.lower())
            num_match = SUBSECTION_NUM_RE.match(subsection)
            if num_match:
                num = num_match.group(1)
                aliases.add(num)
                aliases.add(slugify(num))

        breadcrumb = f"Document: {title} | Section: {section_display}"
        embedding_text = f"{breadcrumb}\n{text}"

        sections.append(
            DocumentSection(
                doc_id=doc_id,
                title=title,
                team=team,
                date=date,
                version=version,
                status=status,
                chapter=chapter,
                subsection=subsection,
                section=section_display,
                section_id=primary_id,
                aliases=sorted(a for a in aliases if a),
                text=text,
                embedding_text=embedding_text,
                chunk_index=idx,
            )
        )

    return sections


def select_current_documents(docs: list[ParsedDocument]) -> tuple[list[ParsedDocument], list[ParsedDocument]]:
    """Keep only the latest current document per doc_id; exclude superseded versions."""
    grouped: dict[str, list[ParsedDocument]] = {}
    for doc in docs:
        grouped.setdefault(doc.doc_id, []).append(doc)

    current_docs: list[ParsedDocument] = []
    skipped_docs: list[ParsedDocument] = []

    for doc_id, versions in sorted(grouped.items()):
        active = [d for d in versions if d.status.strip().lower() == "current"]
        candidates = active if active else [
            d for d in versions if not d.status.strip().lower().startswith("superseded")
        ]
        if not candidates:
            skipped_docs.extend(versions)
            continue

        candidates.sort(key=lambda d: (_parse_version(d.version), d.date), reverse=True)
        winner = candidates[0]
        current_docs.append(winner)
        for doc in versions:
            if doc is not winner:
                skipped_docs.append(doc)

    return current_docs, skipped_docs


def load_current_documents(
    docs_dir: Path,
    chunk_mode: Literal["chapter", "subsection"] = "subsection",
) -> tuple[list[ParsedDocument], list[ParsedDocument]]:
    """Load all markdown files from docs_dir and filter to current versions."""
    md_files = sorted(docs_dir.glob("*.md"))
    parsed = [parse_markdown_file(path, chunk_mode=chunk_mode) for path in md_files]
    return select_current_documents(parsed)
