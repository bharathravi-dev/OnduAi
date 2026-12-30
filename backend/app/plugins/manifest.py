"""A plugin is a folder with a `plugin.json`. This module finds the folders and reads them; it runs nothing."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, StringConstraints, ValidationError, model_validator

from app.agents.registry import all_agents
from app.schemas.contracts import ApiModel, RunMode, pydantic_details

Kind = Literal["AGENT_PACK", "TOOL", "MODEL", "EMBEDDING"]
Name = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$", max_length=60)]
Domain = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]+(\.[a-z0-9-]+)+$", max_length=253)]
MAX_FILES, MAX_BYTES = 200, 2_000_000
# Searches whose result is a list, and reading one page. Everything else stays inside the application.
PLUGIN_TOOLS = frozenset({"web_search", "search_news", "search_job_postings", "search_tenders", "fetch_webpage"})


class ToolServer(ApiModel):
    """An MCP server (streamable HTTP). It runs outside the application."""

    url: str
    domains: Annotated[list[Domain], Field(min_length=1, max_length=50)]  # its results may only come from these sites
    modes: Annotated[list[RunMode], Field(min_length=1)]
    token_env: Annotated[str, StringConstraints(pattern=r"^PLUGIN_[A-Z0-9_]+$")] | None = None

    @model_validator(mode="after")
    def _safe_address(self) -> "ToolServer":
        parts = urlsplit(self.url)
        host = parts.hostname or ""
        inside = parts.scheme == "http" and (host in ("localhost", "127.0.0.1") or re.fullmatch(r"[a-z0-9-]+", host))
        if not host or parts.username or not (parts.scheme == "https" or inside):
            raise ValueError("url must use https, or http to a service on this machine")
        return self


class ModelInfo(ApiModel):
    provider: str
    key_env: str | None = None


class EmbeddingInfo(ApiModel):
    model: str
    dimension: Annotated[int, Field(gt=0)]


class Manifest(ApiModel):
    name: Name
    version: Annotated[str, StringConstraints(pattern=r"^\d+\.\d+\.\d+$")]
    kind: Kind
    title: Annotated[str, Field(min_length=1, max_length=100)]
    description: Annotated[str, Field(min_length=1, max_length=500)]
    agents: dict[str, Name] = {}  # agent code -> skill folder
    tools: list[str] = []
    server: ToolServer | None = None
    model: ModelInfo | None = None
    embedding: EmbeddingInfo | None = None

    @model_validator(mode="after")
    def _fits_its_kind(self) -> "Manifest":
        parts = {
            "AGENT_PACK": bool(self.agents),
            "TOOL": bool(self.tools and self.server),
            "MODEL": self.model is not None,
            "EMBEDDING": self.embedding is not None,
        }
        given = {
            "AGENT_PACK": bool(self.agents),
            "TOOL": bool(self.tools or self.server),
            "MODEL": self.model is not None,
            "EMBEDDING": self.embedding is not None,
        }
        if not parts[self.kind] or any(on for kind, on in given.items() if kind != self.kind):
            raise ValueError(f"a plugin of kind {self.kind} must have exactly the parts of that kind")
        if unknown := sorted(set(self.agents) - set(all_agents())):
            raise ValueError(f"unknown agents: {', '.join(unknown)}")
        if refused := sorted(set(self.tools) - PLUGIN_TOOLS):
            raise ValueError(f"a plugin may not offer: {', '.join(refused)}")
        return self


@dataclass(frozen=True)
class Installed:
    """A folder on disk. `manifest` is None when the folder is not usable; `problem` says why."""

    name: str
    path: Path
    digest: str
    manifest: Manifest | None
    problem: str | None = None

    @property
    def usable(self) -> Manifest:
        if self.manifest is None:
            raise ValueError(f"the plugin {self.name} is not usable: {self.problem}")
        return self.manifest


def discover(directory: str) -> dict[str, Installed]:
    root = Path(directory)
    if not root.is_dir():
        return {}
    folders = [p for p in sorted(root.iterdir()) if p.is_dir() and not p.is_symlink() and (p / "plugin.json").exists()]
    return {p.name: read(p) for p in folders}


def find(directory: str, name: str) -> Installed | None:
    """One plugin by name, without reading the others. The name comes from a request, so its form is checked."""
    path = Path(directory) / name
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or path.is_symlink() or not (path / "plugin.json").exists():
        return None
    return read(path)


def read(path: Path) -> Installed:
    try:
        files = _files(path)
        digest = hashlib.sha256()
        for file in files:
            content = file.read_bytes()
            digest.update(f"{file.relative_to(path).as_posix()}\0{len(content)}\0".encode() + content)
        manifest = Manifest.model_validate(json.loads((path / "plugin.json").read_text(encoding="utf-8")))
        if manifest.name != path.name:
            raise ValueError("the name must be the same as the folder's name")
    except ValidationError as exc:
        reason = "; ".join(f"{d['field'] or 'manifest'}: {d['reason']}" for d in pydantic_details(exc))
        return Installed(path.name, path, "", None, reason[:500])
    except (OSError, ValueError) as exc:
        return Installed(path.name, path, "", None, str(exc)[:500])
    return Installed(path.name, path, digest.hexdigest(), manifest)


def _files(path: Path) -> list[Path]:
    found, size = [], 0
    for file in sorted(path.rglob("*")):
        if file.is_symlink():
            raise ValueError("links are not allowed in a plugin folder")
        if not file.is_file() or "__pycache__" in file.parts or file.name == ".DS_Store":
            continue
        size += file.stat().st_size
        found.append(file)
        if len(found) > MAX_FILES or size > MAX_BYTES:
            raise ValueError("the plugin folder is too large")
    return found
