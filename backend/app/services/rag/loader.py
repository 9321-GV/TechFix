"""Load Markdown and plain-text documents for the knowledge base."""

from pathlib import Path

from app.services.rag.models import Document, MetadataValue


SUPPORTED_EXTENSIONS = {".md", ".txt"}


def load_documents(knowledge_base_path: Path) -> list[Document]:
    """Load supported documents and add source metadata from their paths."""
    documents: list[Document] = []
    for path in sorted(knowledge_base_path.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        raw_content = path.read_text(encoding="utf-8")
        content, metadata = _extract_front_matter(raw_content)
        metadata.update(
            {
                "source": path.relative_to(knowledge_base_path).as_posix(),
                "document_name": path.name,
            }
        )
        documents.append(Document(content=content, metadata=metadata))
    return documents


def _extract_front_matter(raw_content: str) -> tuple[str, dict[str, MetadataValue]]:
    """Extract scalar and simple YAML-style list Markdown front matter."""
    if not raw_content.startswith("---\n"):
        return raw_content.strip(), {}

    closing_marker = raw_content.find("\n---", 4)
    if closing_marker == -1:
        return raw_content.strip(), {}

    front_matter = raw_content[4:closing_marker]
    content = raw_content[closing_marker + 4 :].strip()
    metadata: dict[str, MetadataValue] = {}
    active_list_key: str | None = None
    for line in front_matter.splitlines():
        stripped = line.strip()
        if active_list_key and stripped.startswith("- "):
            values = metadata.setdefault(active_list_key, [])
            if isinstance(values, list):
                values.append(stripped[2:].strip())
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key, value = key.strip(), value.strip()
        active_list_key = key if key and not value else None
        if key and value:
            metadata[key] = value
    return content, metadata
