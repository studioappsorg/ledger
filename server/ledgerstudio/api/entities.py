"""/api/v1/entities: the separate sets of books on this install. Create, list, open, delete."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Cookie, Request
from pydantic import Field

from .. import accounts, audit, entities, sample, tenancy
from ..config import Settings
from ..db import transaction
from ..deps import MainDb, UserPrincipal, Who
from ..errors import ProblemError
from ..schemas import Strict
from .auth import me_for

router = APIRouter(prefix="/entities", tags=["Entities"])
SessionCookie = Annotated[str | None, Cookie(alias=accounts.SESSION_COOKIE)]


class EntityIn(Strict):
    name: Annotated[str, Field(max_length=200)] = ""
    """Optional: the setup questions ask for the name anyway."""
    account_id: Annotated[str | None, Field(max_length=40)] = None
    """The account to start them in (one you own). Default: the account of the books you
    have open, if you own it, else your own."""


class SampleIn(Strict):
    country: Literal["AU", "NZ", "GB", "US", "CA"] = "AU"


class DeleteConfirm(Strict):
    confirm_name: Annotated[str, Field(max_length=200)]
    """The entity's name, typed again, to show this really is the one to delete."""


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


@router.get("", summary="The entities you can open")
def list_entities(request: Request, main: MainDb, who: Who) -> dict[str, Any]:
    """For a login: every entity they belong to, with their role in each. For an API key:
    just the entity the key works on."""
    if who is None:
        raise ProblemError(401, "unauthorized", "Authentication required", None)
    settings = _settings(request)
    if who.kind == "user":
        data = entities.for_user(settings, main, who.id)
        return {"data": data, "open": who.entity_id, "can_create": entities.can_create(main, who.id)}
    assert who.entity_id is not None
    row = entities.get(main, who.entity_id)
    return {
        "data": [entities.describe(settings, main, row, None)],
        "open": who.entity_id,
        "can_create": False,
    }


@router.post("", status_code=201, summary="Start a new set of books")
def create_entity(
    body: EntityIn, request: Request, main: MainDb, person: UserPrincipal, ls_session: SessionCookie = None
) -> dict[str, Any]:
    """Creates empty books owned by you and opens them; the setup questions come next.
    Anyone who owns books on this install can start more."""
    account_id = tenancy.for_new_books(main, person.id, person.entity_id, body.account_id)
    entity_id = entities.create(_settings(request), main, person.id, body.name.strip(), account_id)
    audit.record_main(
        main,
        person,
        "entity.create",
        "entity",
        entity_id,
        entity_id=entity_id,
        after={"name": body.name.strip()},
    )
    assert ls_session is not None
    _open(main, ls_session, person.id, entity_id)
    return me_for(request, main, ls_session)


@router.post("/sample", status_code=201, summary="Make a sample company to explore")
def create_sample(
    body: SampleIn, request: Request, main: MainDb, person: UserPrincipal, ls_session: SessionCookie = None
) -> dict[str, Any]:
    """Six months of a small plumbing business in every part of the app, dated up to today,
    in books of its own (yours, as owner). Opens them. Delete them like any other books when
    you're done."""
    tenancy.for_new_books(main, person.id, person.entity_id)  # 403 unless they own an account
    app = getattr(request.app.state, "plain", request.app)  # behind StudioHub (see app.py)
    entity_id = sample.make(app, _settings(request), main, person.id, body.country)
    audit.record_main(
        main,
        person,
        "entity.create",
        "entity",
        entity_id,
        entity_id=entity_id,
        after={"name": sample.LOCALES[body.country].name, "sample": True},
    )
    assert ls_session is not None
    _open(main, ls_session, person.id, entity_id)
    return me_for(request, main, ls_session)


def _open(main: MainDb, token: str, user_id: str, entity_id: str) -> None:
    session = accounts.load_session(main, token)
    assert session is not None
    with transaction(main):
        accounts.open_entity(main, session.token_hash, user_id, entity_id)


@router.post("/{entity_id}/open", summary="Switch to another set of books")
def open_entity(
    entity_id: str, request: Request, main: MainDb, person: UserPrincipal, ls_session: SessionCookie = None
) -> dict[str, Any]:
    if entities.role_of(main, person.id, entity_id) is None:
        raise ProblemError(404, "not-found", "Not found", "You don't have access to those books.")
    assert ls_session is not None
    _open(main, ls_session, person.id, entity_id)
    return me_for(request, main, ls_session)


@router.delete("/{entity_id}", summary="Delete a set of books permanently")
def delete_entity(
    entity_id: str,
    body: DeleteConfirm,
    request: Request,
    main: MainDb,
    person: UserPrincipal,
    ls_session: SessionCookie = None,
) -> dict[str, Any]:
    """Owner only. Deletes every record, document and attachment in these books, and
    everyone's access to them. `confirm_name` must match the books' name. A final backup is
    written to the server's backups folder; the app itself can't bring the books back."""
    entities.require_entity_owner(main, person.id, entity_id)
    settings = _settings(request)
    name = entities.describe(settings, main, entities.get(main, entity_id), None)["name"]
    if body.confirm_name.strip().casefold() != name.strip().casefold():
        raise ProblemError(
            422, "confirm-name", "The name doesn't match", f"Type {name} exactly to delete these books."
        )
    final = entities.delete(settings, main, entity_id)
    audit.record_main(
        main,
        person,
        "entity.delete",
        "entity",
        entity_id,
        entity_id=entity_id,
        before={"name": name},
        after={"confirmed_name": body.confirm_name, "final_backup": final.name if final else None},
    )
    assert ls_session is not None
    me = me_for(request, main, ls_session)
    if me["entity_id"] is None and me["entities"]:
        _open(main, ls_session, person.id, me["entities"][0]["id"])
        me = me_for(request, main, ls_session)
    return {"deleted": entity_id, "name": name, "final_backup": final.name if final else None, "me": me}
