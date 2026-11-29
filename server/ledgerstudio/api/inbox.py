"""/api/v1/inbox: receipts and other things waiting to go into the books."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from pydantic import Field

from .. import inbox
from ..db import now, transaction
from ..deps import Db, ReadKey, WriteKey, current_book
from ..errors import ProblemError
from ..schemas import Strict
from . import attachments

router = APIRouter(prefix="/inbox", tags=["Inbox"])
attachments.register("inbox_item", "inbox_items")

MAX_FILES = 20


@router.get("", summary="What's in the inbox")
def list_items(
    conn: Db,
    _: ReadKey,
    status: Annotated[Literal["waiting", "done", "dismissed"], Query()] = "waiting",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> dict[str, Any]:
    """Waiting items oldest first (the order to deal with them); done and dismissed newest first."""
    order = "received_at, rowid" if status == "waiting" else "COALESCE(done_at, updated_at) DESC, rowid DESC"
    rows = conn.execute(
        f"SELECT * FROM inbox_items WHERE status = ? ORDER BY {order} LIMIT ?", (status, limit)
    ).fetchall()
    return {"data": [inbox.public(conn, row) for row in rows], "waiting": inbox.waiting_count(conn)}


@router.post("", status_code=201, summary="Put files in the inbox")
async def upload(
    request: Request,
    conn: Db,
    key: WriteKey,
    files: Annotated[
        list[UploadFile], File(description="Receipts or bills: PDF or images, up to 10 MB each")
    ],
    note: Annotated[str, Form(max_length=2000)] = "",
    together: Annotated[bool, Form(description="One item for all the files (e.g. a two-page bill)")] = False,
) -> dict[str, Any]:
    """Each file becomes an item of its own, unless `together` is set."""
    if not files:
        raise ProblemError(422, "no-files", "No files", "Choose at least one file.")
    if len(files) > MAX_FILES:
        raise ProblemError(422, "too-many-files", "Too many files", f"Up to {MAX_FILES} at a time.")
    book = current_book(request)
    loaded = [(f.filename or "file", f.content_type, await f.read(attachments.MAX_BYTES + 1)) for f in files]
    for _, content_type, data in loaded:
        attachments.check_file(data, content_type)
    groups = [loaded] if together else [[f] for f in loaded]
    written: list[Path] = []
    created: list[str] = []
    try:
        with transaction(conn):
            for group in groups:
                title = group[0][0] if len(group) == 1 else f"{group[0][0]} and {len(group) - 1} more"
                item_id = inbox.receive(conn, key, source="upload", title=title, note=note)
                for filename, content_type, data in group:
                    _, path = attachments.save_file(
                        conn, book, key, data, filename, content_type, "inbox_item", item_id
                    )
                    written.append(path)
                created.append(item_id)
    except BaseException:
        for path in written:
            path.unlink(missing_ok=True)
        raise
    return {"data": [inbox.public(conn, inbox.load(conn, i)) for i in created]}


@router.get("/{item_id}", summary="One inbox item")
def get(item_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return inbox.public(conn, inbox.load(conn, item_id))


class ItemUpdate(Strict):
    note: Annotated[str, Field(max_length=2000)]


@router.patch("/{item_id}", summary="Change an item's note")
def update(item_id: str, body: ItemUpdate, conn: Db, _: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        inbox.load(conn, item_id)
        conn.execute(
            "UPDATE inbox_items SET note = ?, updated_at = ? WHERE id = ?", (body.note, now(), item_id)
        )
    return inbox.public(conn, inbox.load(conn, item_id))


class FileTo(Strict):
    object_type: Literal["transaction", "document"]
    object_id: Annotated[str, Field(min_length=1, max_length=40)]


@router.post("/{item_id}/file", summary="It's been recorded: move its files to the record")
def file_item(item_id: str, body: FileTo, conn: Db, key: WriteKey) -> dict[str, Any]:
    """After recording money out or entering a bill from the item, or to file it with a
    record that already exists. Its files become that record's attachments."""
    with transaction(conn):
        inbox.file_to(conn, key, item_id, body.object_type, body.object_id)
    return inbox.public(conn, inbox.load(conn, item_id))


@router.post("/{item_id}/dismiss", summary="Not needed: put it aside")
def dismiss(item_id: str, conn: Db, key: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        inbox.set_status(conn, key, item_id, "dismissed")
    return inbox.public(conn, inbox.load(conn, item_id))


@router.post("/{item_id}/restore", summary="Bring a dismissed item back")
def restore(item_id: str, conn: Db, key: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        inbox.set_status(conn, key, item_id, "waiting")
    return inbox.public(conn, inbox.load(conn, item_id))
