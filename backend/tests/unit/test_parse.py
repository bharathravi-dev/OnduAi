import io

import pytest
from docx import Document

from app.knowledge.parse import TARGET, UnreadableFile, estimate_tokens, read_file, split


def test_headings_travel_with_their_text():
    sections = read_file("a.md", b"Intro\n\n# Cloud\nWe move apps.\n\n## Proof\nTwo cases.\n\n# Data\nPipelines.")
    assert [(s.headings, s.paragraphs) for s in sections] == [
        ([], ["Intro"]),
        (["Cloud"], ["We move apps."]),
        (["Cloud", "Proof"], ["Two cases."]),
        (["Data"], ["Pipelines."]),
    ]


def test_long_text_is_split_with_overlap_and_nothing_is_lost():
    sentences = [f"Sentence number {n} explains one part of the service in plain words." for n in range(200)]
    chunks = split(read_file("a.txt", " ".join(sentences).encode()))
    assert len(chunks) > 5
    assert all(c.tokens <= TARGET for c in chunks)
    joined = " ".join(c.text for c in chunks)
    assert all(s in joined for s in sentences)
    for before, after in zip(chunks, chunks[1:], strict=False):
        assert after.text.split(". ")[0] in before.text


def test_text_without_spaces_still_fits_the_model():
    chunks = split(read_file("a.txt", b"x" * 20_000))
    assert sum(c.text.count("x") for c in chunks) >= 20_000
    assert all(c.tokens <= TARGET for c in chunks)


def test_word_document():
    document = Document()
    document.add_heading("Services", 1)
    document.add_paragraph("We rebuild old applications.")
    table = document.add_table(1, 2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Java", "Python"
    file = io.BytesIO()
    document.save(file)
    [section] = read_file("a.docx", file.getvalue())
    assert (section.headings, section.paragraphs) == (["Services"], ["We rebuild old applications.", "Java | Python"])


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("a.exe", b"x"),
        ("a", b"x"),
        ("a.pdf", b"not a pdf"),
        ("a.docx", b"no"),
        ("a.txt", b"\xff\xfe\x00"),
        ("a.md", b" \n"),
    ],
)
def test_bad_files_are_refused_with_a_clear_reason(name, content):
    with pytest.raises(UnreadableFile):
        read_file(name, content)


def test_token_estimate_is_not_too_low():
    assert estimate_tokens("containerisation of applications") >= 5
