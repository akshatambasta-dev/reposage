"""Repository ingestion connectors, security policies, and indexing pipeline."""

from app.ingestion.github_connector import (
    GitHubIngestionError,
    ingest_github_repository,
    parse_github_url,
)
from app.ingestion.indexer import RepositoryIndexer, VectorIndexWriter, index_repository
from app.ingestion.local_connector import (
    DiscoveredFile,
    IngestResult,
    get_git_commit_sha,
    ingest_local_repository,
)
from app.ingestion.security import (
    build_repo_structure_tree,
    detect_language,
    is_allowed_extension,
    is_binary_bytes,
    is_excluded_dir,
    is_excluded_filename,
    normalize_and_validate_path,
    sha256_bytes,
    sha256_text,
)

__all__ = [
    "DiscoveredFile",
    "GitHubIngestionError",
    "IngestResult",
    "RepositoryIndexer",
    "VectorIndexWriter",
    "build_repo_structure_tree",
    "detect_language",
    "get_git_commit_sha",
    "index_repository",
    "ingest_github_repository",
    "ingest_local_repository",
    "is_allowed_extension",
    "is_binary_bytes",
    "is_excluded_dir",
    "is_excluded_filename",
    "normalize_and_validate_path",
    "parse_github_url",
    "sha256_bytes",
    "sha256_text",
]
