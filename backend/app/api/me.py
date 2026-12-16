"""The current user and their profile."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.deps import ServicesDep, UserDep
from app.models import LearnerProfile, User

router = APIRouter(prefix="/me", tags=["me"])


class ProfileUpdate(BaseModel):
    rating: Annotated[int, Field(ge=100, le=3500)]


@router.get("")
async def get_me(services: ServicesDep, user_id: UserDep) -> dict[str, Any]:
    async with services.sessionmaker() as session:
        user = await session.get(User, user_id)
        profile = await session.get(LearnerProfile, user_id)
    assert user is not None
    return {
        "id": str(user.id),
        "display_name": user.display_name,
        "profile": {
            "rating": profile.rating_est if profile else None,
            "rating_source": profile.rating_source if profile else None,
        },
    }


@router.patch("/profile")
async def update_profile(
    body: ProfileUpdate, services: ServicesDep, user_id: UserDep
) -> dict[str, Any]:
    async with services.sessionmaker() as session:
        profile = await session.get(LearnerProfile, user_id)
        if profile is None:
            profile = LearnerProfile(user_id=user_id)
            session.add(profile)
        profile.rating_est = body.rating
        profile.rating_source = "self"
        profile.updated_at = datetime.now(UTC)
        await session.commit()
    return await get_me(services, user_id)
