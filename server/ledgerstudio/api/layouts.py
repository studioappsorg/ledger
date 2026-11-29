"""/api/v1/layouts: designs for quotes, invoices and credit notes."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import Field

from .. import audit, documents, layouts, pdf
from ..db import now, transaction
from ..deps import Db, ReadKey, WriteKey, current_book
from ..errors import ProblemError
from ..layouts import Layout
from ..schemas import Strict
from . import attachments

router = APIRouter(prefix="/layouts", tags=["Designs"])
attachments.register("layout", "layouts")

Kind = Literal["quote", "invoice", "credit_note"]
Name = Annotated[str, Field(min_length=1, max_length=100)]


@router.get("", summary="Designs, and which kind of document uses each")
def list_layouts(conn: Db, _: ReadKey) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM layouts ORDER BY name, created_at").fetchall()
    use = {row["kind"]: row["layout_id"] for row in conn.execute("SELECT * FROM layout_use")}
    return {
        "data": [layouts.public(conn, row) for row in rows],
        "use": {kind: use.get(kind) for kind in layouts.KINDS},
        "starters": [{"key": key, "name": name} for key, (name, _) in layouts.STARTERS.items()],
        "fields": sorted(layouts.FIELDS),
    }


class LayoutNew(Strict):
    name: Name
    starter: str | None = "classic"
    """Start from a built-in design: classic, modern or compact."""
    size: Literal["A4", "Letter"] = "A4"
    copy_of: str | None = None
    """Or copy one of your own."""


@router.post("", status_code=201, summary="Start a design")
def create(body: LayoutNew, conn: Db, key: WriteKey) -> dict[str, Any]:
    if body.copy_of:
        layout = Layout.model_validate_json(layouts.load(conn, body.copy_of)["definition"])
    else:
        layout = layouts.starter(body.starter or "classic", body.size)
    with transaction(conn):
        layout_id = layouts.create(conn, body.name, layout)
        audit.record(conn, key, "layout.create", "layout", layout_id, after={"name": body.name})
    return layouts.public(conn, layouts.load(conn, layout_id))


@router.get("/{layout_id}", summary="One design")
def get(layout_id: str, conn: Db, _: ReadKey) -> dict[str, Any]:
    return layouts.public(conn, layouts.load(conn, layout_id))


class LayoutUpdate(Strict):
    name: Name
    definition: Layout


@router.put("/{layout_id}", summary="Save a design")
def update(layout_id: str, body: LayoutUpdate, conn: Db, key: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        before = layouts.public(conn, layouts.load(conn, layout_id))
        _check_images(conn, layout_id, body.definition)
        conn.execute(
            "UPDATE layouts SET name = ?, definition = ?, updated_at = ? WHERE id = ?",
            (body.name, body.definition.model_dump_json(exclude_none=True), now(), layout_id),
        )
        audit.record(
            conn,
            key,
            "layout.update",
            "layout",
            layout_id,
            before={"name": before["name"]},
            after={"name": body.name},
        )
    return layouts.public(conn, layouts.load(conn, layout_id))


def _check_images(conn: Db, layout_id: str, layout: Layout) -> None:
    for block in layout.blocks:
        if block.type == "image" and block.attachment_id:
            found = conn.execute(
                "SELECT 1 FROM attachments WHERE id = ? AND object_type = 'layout' AND object_id = ?",
                (block.attachment_id, layout_id),
            ).fetchone()
            if not found:
                raise ProblemError(
                    422, "bad-image", "Image not found", "Upload the image to this design first."
                )


@router.delete("/{layout_id}", status_code=204, summary="Delete a design")
def delete(layout_id: str, request: Request, conn: Db, key: WriteKey) -> Response:
    """Documents that used it go back to the Classic design."""
    book = current_book(request)
    with transaction(conn):
        row = layouts.load(conn, layout_id)
        files = [
            r[0]
            for r in conn.execute(
                "SELECT id FROM attachments WHERE object_type = 'layout' AND object_id = ?", (layout_id,)
            )
        ]
        conn.execute("DELETE FROM attachments WHERE object_type = 'layout' AND object_id = ?", (layout_id,))
        conn.execute("DELETE FROM layouts WHERE id = ?", (layout_id,))
        audit.record(conn, key, "layout.delete", "layout", layout_id, before={"name": row["name"]})
    for file_id in files:
        (book.attachments_dir / file_id).unlink(missing_ok=True)
    return Response(status_code=204)


class Use(Strict):
    layout_id: str | None
    """None goes back to the Classic design."""


@router.put("/use/{kind}", summary="Choose the design a kind of document uses")
def use(kind: Kind, body: Use, conn: Db, key: WriteKey) -> dict[str, Any]:
    with transaction(conn):
        if body.layout_id:
            layouts.load(conn, body.layout_id)
            conn.execute(
                "INSERT INTO layout_use (kind, layout_id) VALUES (?, ?)"
                " ON CONFLICT (kind) DO UPDATE SET layout_id = excluded.layout_id",
                (kind, body.layout_id),
            )
        else:
            conn.execute("DELETE FROM layout_use WHERE kind = ?", (kind,))
        audit.record(conn, key, "layout.use", "layout", body.layout_id or "classic", after={"kind": kind})
    return list_layouts(conn, key)


class Preview(Strict):
    definition: Layout
    kind: Kind = "invoice"
    document_id: str | None = None
    """A real document to show; otherwise a made-up one."""


@router.post("/preview", summary="A PDF of a design, without saving it")
def preview(body: Preview, request: Request, conn: Db, _: ReadKey) -> Response:
    kind = documents.KINDS[body.kind]
    if body.document_id:
        row = documents.load(conn, kind, body.document_id)
        data = documents.public(conn, row, date.today().isoformat())
        data["balance"] = None
    else:
        data = pdf.sample(conn, body.kind)
    content = pdf.render(conn, data, layout=body.definition, files_dir=current_book(request).attachments_dir)
    return Response(
        content,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="preview.pdf"'},
    )
