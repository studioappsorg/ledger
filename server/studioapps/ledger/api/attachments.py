"""/api/v1/attachments: receipts and documents attached to records.

Files are kept in the data folder (so backups include them), named by id. The
database holds what they are, what they belong to, and a SHA-256 to spot damage.
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse

from .. import audit
from ..auth import Principal
from ..config import Book
from ..db import now, transaction
from ..deps import Db, ReadKey, WriteKey, current_book
from ..errors import ProblemError, not_found
from ..ids import new_id

router = APIRouter(prefix="/attachments", tags=["Attachments"])

MAX_BYTES = 10 * 1024 * 1024
TYPES = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/heic": ".heic",
    "text/csv": ".csv",
    "text/plain": ".txt",
}
OBJECTS = {
    "transaction": "transactions",
    "contact": "contacts",
    "item": "items",
    "journal_entry": "journal_entries",
    "document": "documents",
    "payment": "payments",
}
"""What can carry attachments, and the table each lives in. Invoices and bills join later."""


def register(object_type: str, table: str) -> None:
    OBJECTS[object_type] = table


def public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "object": {"type": row["object_type"], "id": row["object_id"]},
        "filename": row["filename"],
        "content_type": row["content_type"],
        "size": row["size"],
        "sha256": row["sha256"],
        "created_at": row["created_at"],
    }


def _load(conn: sqlite3.Connection, attachment_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM attachments WHERE id = ?", (attachment_id,)
    ).fetchone()
    if row is None:
        raise not_found("Attachment", attachment_id)
    return row


@router.get("", summary="Attachments on a record")
def list_attachments(
    conn: Db,
    _: ReadKey,
    object_type: Annotated[str, Query()],
    object_id: Annotated[str, Query()],
) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM attachments WHERE object_type = ? AND object_id = ? ORDER BY id",
        (object_type, object_id),
    ).fetchall()
    return {"data": [public(row) for row in rows]}


@router.post("", status_code=201, summary="Attach a file")
async def upload(
    request: Request,
    conn: Db,
    key: WriteKey,
    file: Annotated[UploadFile, File(description="PDF, image, CSV or text, up to 10 MB")],
    object_type: Annotated[str, Form()],
    object_id: Annotated[str, Form()],
) -> dict[str, Any]:
    settings = current_book(request)
    table = OBJECTS.get(object_type)
    if table is None:
        raise ProblemError(
            422, "bad-object", "Can't attach to that", f"Attach files to: {', '.join(sorted(OBJECTS))}."
        )
    if conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (object_id,)).fetchone() is None:
        raise not_found(object_type.replace("_", " ").capitalize(), object_id)
    data = await file.read(MAX_BYTES + 1)
    created, _ = save_file(
        conn, settings, key, data, file.filename, file.content_type, object_type, object_id, commit=True
    )
    return created


def check_file(data: bytes, content_type: str | None) -> str:
    """The file's type, if it's one that's accepted. Raises a problem otherwise."""
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind not in TYPES:
        raise ProblemError(
            415,
            "unsupported-type",
            "That kind of file isn't accepted",
            "Attach a PDF, an image, a CSV or a text file.",
        )
    if len(data) > MAX_BYTES:
        raise ProblemError(413, "too-large", "File too large", "Attachments can be up to 10 MB.")
    if not data:
        raise ProblemError(422, "empty-file", "The file is empty", None)
    return kind


def save_file(
    conn: sqlite3.Connection,
    book: Book,
    actor: Principal,
    data: bytes,
    filename: str | None,
    content_type: str | None,
    object_type: str,
    object_id: str,
    *,
    commit: bool = False,
) -> tuple[dict[str, Any], Path]:
    """Keep a file and record what it belongs to. With `commit`, in its own transaction;
    otherwise inside the caller's (who must delete the returned path if that fails)."""
    kind = check_file(data, content_type)
    attachment_id = new_id("attachment")
    book.attachments_dir.mkdir(parents=True, exist_ok=True)
    path = book.attachments_dir / attachment_id
    path.write_bytes(data)
    name = (filename or f"attachment{TYPES[kind]}").replace("/", "_").replace("\\", "_")[:200]

    def insert() -> dict[str, Any]:
        conn.execute(
            "INSERT INTO attachments (id, object_type, object_id, filename, content_type, size, sha256,"
            " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                attachment_id,
                object_type,
                object_id,
                name,
                kind,
                len(data),
                hashlib.sha256(data).hexdigest(),
                actor.id,
                now(),
            ),
        )
        created = public(_load(conn, attachment_id))
        audit.record(conn, actor, "attachment.create", "attachment", attachment_id, after=created)
        return created

    try:
        if commit:
            with transaction(conn):
                return insert(), path
        return insert(), path
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@router.get("/{attachment_id}", summary="Describe an attachment")
def get(attachment_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return public(_load(conn, attachment_id))


@router.get("/{attachment_id}/file", summary="Download an attachment")
def download(
    attachment_id: str,
    request: Request,
    conn: Db,
    _: ReadKey,
    inline: Annotated[bool, Query(description="Show it in the browser rather than download it")] = False,
) -> FileResponse:
    row = _load(conn, attachment_id)
    settings = current_book(request)
    path = settings.attachments_dir / row["id"]
    if not path.is_file():
        raise ProblemError(410, "file-missing", "The file is missing", "Restore it from a backup.")
    return FileResponse(
        path,
        media_type=row["content_type"],
        filename=row["filename"],
        content_disposition_type="inline" if inline else "attachment",
    )


@router.delete("/{attachment_id}", status_code=204, summary="Remove an attachment")
def delete(attachment_id: str, request: Request, conn: Db, key: WriteKey) -> Response:
    settings = current_book(request)
    with transaction(conn):
        row = _load(conn, attachment_id)
        conn.execute("DELETE FROM attachments WHERE id = ?", (attachment_id,))
        audit.record(conn, key, "attachment.delete", "attachment", attachment_id, before=public(row))
    (settings.attachments_dir / attachment_id).unlink(missing_ok=True)
    return Response(status_code=204)
