"""
Reading files the user points a tool at.

A JUnit report or an OpenAPI document can be far larger than a model should
have to echo back as an argument, so tools accept a path as well as the content
itself. The path comes from the model, though, so nothing is readable until the
operator names a directory in ``QA_MCP_WORKSPACE_DIR``, and nothing outside that
directory is readable even then.
"""

from __future__ import annotations

from pathlib import Path

from qa_mcp.core.errors import InvalidInputError

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_FILES = 2000


class WorkspaceError(InvalidInputError):
    """A path could not be read, for a reason the caller can act on."""


def resolve(path: str, workspace: Path | None) -> Path:
    """Resolve ``path`` inside the workspace, following symlinks before checking."""
    if workspace is None:
        raise WorkspaceError(
            "Dosya okuma kapalı. İçeriği doğrudan verin veya okunabilecek dizini "
            "QA_MCP_WORKSPACE_DIR ile ayarlayın."
        )
    root = workspace.resolve()
    try:
        target = (root / path).resolve()
    except (OSError, ValueError, RuntimeError) as exc:
        raise WorkspaceError("Geçersiz dosya yolu.") from exc
    if not target.is_relative_to(root):
        raise WorkspaceError("Yol, QA_MCP_WORKSPACE_DIR dizininin dışında.")
    try:
        found = target.exists()
    except OSError as exc:
        raise _unreadable(path, exc) from exc
    if not found:
        raise WorkspaceError(f"Bulunamadı: {path}")
    return target


def _unreadable(path: str, exc: OSError) -> WorkspaceError:
    # Long report text passed as a path ends up here, hence the cut.
    return WorkspaceError(f"Okunamadı ({exc.strerror or type(exc).__name__}): {path[:200]}")


def read_file(path: str, workspace: Path | None) -> bytes:
    """Read one file from the workspace."""
    target = resolve(path, workspace)
    try:
        if not target.is_file():
            raise WorkspaceError(f"Dosya değil: {path}")
        if target.stat().st_size > MAX_FILE_BYTES:
            raise WorkspaceError(
                f"Dosya {MAX_FILE_BYTES // (1024 * 1024)} MB sınırını aşıyor: {path}"
            )
        return target.read_bytes()
    except OSError as exc:
        raise _unreadable(path, exc) from exc


def read_tree(path: str, pattern: str, workspace: Path | None) -> list[bytes]:
    """Read a file, or every file matching ``pattern`` below a directory."""
    target = resolve(path, workspace)
    if target.is_file():
        return [read_file(path, workspace)]

    assert workspace is not None  # resolve() refused otherwise
    found = sorted(target.rglob(pattern))
    if not found:
        raise WorkspaceError(f"{path} altında {pattern} dosyası yok.")
    if len(found) > MAX_FILES:
        raise WorkspaceError(f"{path} altında {MAX_FILES} dosyadan fazlası var; dizini daraltın.")
    # Each file is re-resolved, so a symlink inside the tree cannot lead out.
    contents: list[bytes] = []
    total = 0
    for item in found:
        contents.append(read_file(str(item), workspace))
        total += len(contents[-1])
        if total > MAX_FILE_BYTES:
            raise WorkspaceError(
                f"{path} altındaki dosyalar toplam {MAX_FILE_BYTES // (1024 * 1024)} MB "
                "sınırını aşıyor."
            )
    return contents
