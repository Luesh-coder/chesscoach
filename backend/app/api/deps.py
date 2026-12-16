"""Request dependencies: the app's services and the current user.

Auth is a dev stand-in: with ``AUTH_MODE=dev`` every request is one local user, created on first
use. Real login replaces ``current_user`` and nothing else.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.dialects.postgresql import insert

from app.models import User
from app.services import Services

DEV_USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]


async def current_user(request: Request, services: ServicesDep) -> uuid.UUID:
    if services.settings.auth_mode != "dev":
        raise HTTPException(status_code=401, detail="not signed in")
    if not getattr(request.app.state, "dev_user_ready", False):
        async with services.sessionmaker() as session:
            await session.execute(
                insert(User)
                .values(id=DEV_USER_ID, display_name="Dev player")
                .on_conflict_do_nothing()
            )
            await session.commit()
        request.app.state.dev_user_ready = True
    return DEV_USER_ID


UserDep = Annotated[uuid.UUID, Depends(current_user)]
