"""Tests for Markdown parsing, version deduplication, and chunking modes."""

from pathlib import Path

from src.ingestion.parser import load_current_documents, parse_markdown_file

DOCS_DIR = Path(__file__).resolve().parents[1] / "sample_docs"


def test_version_deduplication_excludes_superseded_leave_policy() -> None:
    current, skipped = load_current_documents(DOCS_DIR, chunk_mode="subsection")
    current_ids = {d.doc_id: d.version for d in current}
    assert len(current) == 11
    assert current_ids["hr-leave-policy"] == "2.0"
    assert len(skipped) == 1
    assert skipped[0].doc_id == "hr-leave-policy"
    assert skipped[0].version == "1.0"
    assert "superseded" in skipped[0].status.lower()


def test_employee_handbook_chapter_vs_subsection_chunking() -> None:
    handbook = DOCS_DIR / "employee_handbook.md"
    by_chapter = parse_markdown_file(handbook, chunk_mode="chapter")
    by_sub = parse_markdown_file(handbook, chunk_mode="subsection")

    assert len(by_chapter.sections) == 27
    assert len(by_sub.sections) > 100
    assert any("5.3" in s.aliases for s in by_sub.sections)
    assert any("19.8" in s.aliases for s in by_sub.sections)
