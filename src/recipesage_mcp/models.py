"""Tool output models. Kept small: Claude reads these, so only include what helps answer a question."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .config import Settings

DESCRIPTION_PREVIEW_CHARS = 240


class UserInfo(BaseModel):
    id: str
    name: str
    handle: str | None = None
    email: str | None = None


class RecipeSummary(BaseModel):
    id: str
    title: str
    description: str | None = Field(default=None, description="First part of the description, if any")
    labels: list[str] = Field(default_factory=list)
    rating: int | None = None
    yield_: str | None = Field(default=None, serialization_alias="yield")
    total_time: str | None = None
    source: str | None = None
    owner: str | None = Field(default=None, description="Owner's name when the recipe belongs to someone else")
    link: str | None = Field(default=None, description="Link to the recipe in the RecipeSage web app")

    model_config = ConfigDict(serialize_by_alias=True)


class SearchResult(BaseModel):
    query: str
    total: int = Field(description="Total matching recipes")
    offset: int
    returned: int
    next_offset: int | None = Field(description="Pass as `offset` to get the next page; null when there are no more")
    recipes: list[RecipeSummary]


def _blank_to_none(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _preview(text: Any) -> str | None:
    value = _blank_to_none(text)
    if value is None or len(value) <= DESCRIPTION_PREVIEW_CHARS:
        return value
    return value[: DESCRIPTION_PREVIEW_CHARS - 1].rstrip() + "…"


def recipe_summary(raw: dict[str, Any], settings: Settings, my_user_id: str | None) -> RecipeSummary:
    owner_id = raw.get("userId")
    owner = None
    if my_user_id is not None and owner_id and owner_id != my_user_id:
        user = raw.get("user") or {}
        owner = _blank_to_none(user.get("name")) or _blank_to_none(user.get("handle"))
    labels = sorted(
        {rl["label"]["title"] for rl in raw.get("recipeLabels") or [] if rl.get("label", {}).get("title")},
        key=str.casefold,
    )
    return RecipeSummary(
        id=raw["id"],
        title=_blank_to_none(raw.get("title")) or "(untitled)",
        description=_preview(raw.get("description")),
        labels=labels,
        rating=raw.get("rating"),
        yield_=_blank_to_none(raw.get("yield")),
        total_time=_blank_to_none(raw.get("totalTime")),
        source=_blank_to_none(raw.get("source")),
        owner=owner,
        link=settings.recipe_link(raw["id"]),
    )
