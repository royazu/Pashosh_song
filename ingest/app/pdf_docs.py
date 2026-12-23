"""Read catalog PDFs with Docling, then split tables and sentences.

The indexer only accepts PDF files. It does not invent text that is not in the document.
"""

from __future__ import annotations

import re
from pathlib import Path

MAX_TOKENS_LIMIT = 50
TOKENIZER_MODEL = "nomic-ai/nomic-embed-text-v1"
TOKENIZER_MAX_TOKENS = 8192
KEEP_METHOD = "keep"
TABLE_METHOD = "str.split(sep='. ')"
TEXT_METHOD = "spacy.nlp(en_core_web_sm)"

_NLP = None
_TOKENIZER = None
_CHUNKER = None


def list_pdfs(data_dir: Path) -> list[Path]:
    if not data_dir.is_dir():
        return []
    return sorted(p for p in data_dir.rglob("*.pdf") if p.is_file())


def tokenizer():
    global _TOKENIZER
    if _TOKENIZER is None:
        from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer

        _TOKENIZER = HuggingFaceTokenizer.from_pretrained(
            model_name=TOKENIZER_MODEL,
            max_tokens=TOKENIZER_MAX_TOKENS,
        )
    return _TOKENIZER


def chunker():
    global _CHUNKER
    if _CHUNKER is None:
        from docling.chunking import HybridChunker

        _CHUNKER = HybridChunker(
            tokenizer=tokenizer(),
            merge_peers=True,
            repeat_table_header=True,
        )
    return _CHUNKER


def nlp():
    global _NLP
    if _NLP is None:
        import spacy

        _NLP = spacy.load("en_core_web_sm", disable=["ner"])
    return _NLP


def convert_pdf(path: Path):
    from docling.datamodel.base_models import ConversionStatus, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions()
    options.do_ocr = False
    options.do_table_structure = True
    options.generate_page_images = False
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )
    result = converter.convert(path)
    if result.status != ConversionStatus.SUCCESS:
        raise RuntimeError(f"PDF conversion failed: {result.status}")
    return result.document


def item_page(item) -> int:
    provenance = list(getattr(item, "prov", None) or [])
    if not provenance:
        return 0
    return int(getattr(provenance[0], "page_no", 0) or 0)


def heading_text(headings: object) -> str:
    if not headings:
        return ""
    if isinstance(headings, (list, tuple)):
        return str(headings[0] or "").strip()
    return str(headings).strip()


def split_table(line: str) -> list[str]:
    return [part.strip() for part in line.split(". ") if part.strip()]


def create_paragraphs(line: str) -> list[str]:
    return re.split(r"\n\s*\n+", line.replace("\r\n", "\n"))


def split_sentences(paragraph: str) -> list[str]:
    sentences = []
    for sentence in nlp()(paragraph).sents:
        content = sentence.text.strip()
        if content:
            sentences.append(content)
    return sentences


def split_text(line: str, *, count_tokens=None) -> tuple[list[str], str]:
    text = line.strip()
    if not text:
        return [], KEEP_METHOD
    counter = count_tokens or tokenizer().count_tokens
    if counter(text) < MAX_TOKENS_LIMIT:
        return [text], KEEP_METHOD
    pieces: list[str] = []
    for paragraph in create_paragraphs(text):
        paragraph = paragraph.strip()
        if paragraph:
            pieces.extend(split_sentences(paragraph))
    return pieces, TEXT_METHOD


def item_lines(chunk) -> list[tuple[object, str]]:
    items = list(chunk.meta.doc_items or [])
    lines = chunk.text.splitlines()
    if len(lines) == len(items):
        return list(zip(items, lines))
    paired = []
    for index, item in enumerate(items):
        line = lines[index] if index < len(lines) else chunk.text
        paired.append((item, line))
    return paired


def chunk_document(source: str, document, *, count_tokens=None) -> list[dict[str, str | int]]:
    chunks: list[dict[str, str | int]] = []
    for hybrid in chunker().chunk(document):
        heading = heading_text(getattr(hybrid.meta, "headings", None))
        for item, line in item_lines(hybrid):
            label = str(getattr(item, "label", ""))
            if label == "table":
                pieces = split_table(line)
                method = TABLE_METHOD
            elif label in {"text", "list_item"}:
                pieces, method = split_text(line, count_tokens=count_tokens)
            else:
                continue
            page = item_page(item)
            for piece in pieces:
                chunks.append(
                    {
                        "source": source,
                        "page": page,
                        "text": piece,
                        "headings": heading,
                        "split_method": method,
                    }
                )
    return chunks


def chunk_pdf(path: Path) -> list[dict[str, str | int]]:
    return chunk_document(path.name, convert_pdf(path))


def pages_from_pdf(path: Path) -> list[tuple[int, str]]:
    document = convert_pdf(path)
    pages: dict[int, list[str]] = {}
    for item, _level in document.iterate_items():
        text = str(getattr(item, "text", "") or "").strip()
        if not text:
            continue
        pages.setdefault(item_page(item), []).append(text)
    return [(page, "\n".join(parts)) for page, parts in sorted(pages.items()) if parts]
