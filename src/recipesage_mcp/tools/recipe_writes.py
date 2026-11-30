"""Tools that create, change or delete recipes. Every update goes through `recipe_edit.update_body`."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Annotated, Any, Literal

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from ..api import RecipeSageClient, RecipeSageError
from ..models import Recipe, full_recipe
from ..recipe_edit import (
    NUTRITION_NUMBER_FIELDS,
    NUTRITION_TEXT_FIELDS,
    changed_fields,
    create_body,
    current_fields,
    update_body,
)
from ._common import ADDITIVE, DELETES, NOT_FOUND_RECIPE, OVERWRITES, app, own_recipe, require_confirm, upstream_errors
from .recipes import RecipeId

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from ..config import Settings
    from ..server import AppContext, UserScope

MAX_TEXT = 100_000
MAX_LABELS = 20

Title = Annotated[str, Field(min_length=1, max_length=254, description="Recipe title")]
Text = Annotated[str | None, Field(max_length=MAX_TEXT)]
LabelTitle = Annotated[str, Field(min_length=1, max_length=100)]
LabelTitles = Annotated[
    list[LabelTitle],
    Field(min_length=1, max_length=MAX_LABELS, description="Label titles; labels that don't exist yet are created"),
]
OptionalLabels = Annotated[
    Annotated[list[LabelTitle], Field(max_length=MAX_LABELS)] | None,
    Field(description="Label titles to put on the recipe; labels that don't exist yet are created"),
]
FolderArg = Annotated[
    Literal["main", "inbox"], Field(description="'main' is the recipe collection; 'inbox' holds recipes to review")
]

# Names the model sees for RecipeSage fields, in results and error messages.
FRIENDLY = {
    "activeTime": "active_time",
    "totalTime": "total_time",
    "url": "source_url",
    "yield": "recipe_yield",
    "lastMadeAt": "last_made_at",
    "labelIds": "labels",
    "imageIds": "images",
    "linkedRecipeIds": "linked_recipes",
}


class RecipeSaved(BaseModel):
    action: Literal["created", "updated", "unchanged"]
    changed: list[str] = Field(default_factory=list, description="Fields that changed")
    notes: list[str] = Field(default_factory=list)
    recipe: Recipe = Field(description="The recipe as RecipeSage now has it")


class RecipeDeleted(BaseModel):
    deleted: str = Field(description="Id of the deleted recipe")
    title: str


def _friendly(names: list[str]) -> list[str]:
    out: list[str] = []
    for name in names:
        label = "nutrition" if name.startswith("nutrition") else FRIENDLY.get(name, name)
        if label not in out:
            out.append(label)
    return out


def _text_changes(**values: str | None) -> dict[str, Any]:
    """Map tool arguments to RecipeSage fields, keeping only those that were given."""
    names = {
        "title": "title",
        "description": "description",
        "recipe_yield": "yield",
        "active_time": "activeTime",
        "total_time": "totalTime",
        "source": "source",
        "source_url": "url",
        "ingredients": "ingredients",
        "instructions": "instructions",
        "notes": "notes",
    }
    return {names[key]: value for key, value in values.items() if value is not None}


async def resolve_labels(client: RecipeSageClient, titles: list[str]) -> tuple[list[str], list[str]]:
    """Label ids for titles (matched case-insensitively), creating missing labels. Returns (ids, created titles)."""
    existing = {label["title"].casefold(): label["id"] for label in await client.get_labels() if label.get("title")}
    ids: list[str] = []
    created: list[str] = []
    for title in (t.strip() for t in titles):
        if not title:
            continue
        key = title.casefold()
        if key not in existing:
            existing[key] = await client.create_label(title)
            created.append(title)
        if existing[key] not in ids:
            ids.append(existing[key])
    return ids, created


async def _saved(scope: UserScope, recipe_id: str, **result: Any) -> RecipeSaved:
    async with upstream_errors(not_found=NOT_FOUND_RECIPE):
        raw = await scope.client.get_recipe(recipe_id)
        my_id = await scope.my_user_id()
    return RecipeSaved(recipe=full_recipe(raw, scope.settings, my_id), **result)


async def _apply(scope: UserScope, raw: dict[str, Any], changes: dict[str, Any], notes: list[str]) -> RecipeSaved:
    async with upstream_errors():
        body = update_body(raw, changes)
        changed = changed_fields(raw, body)
        if not changed:
            return RecipeSaved(
                action="unchanged", notes=notes, recipe=full_recipe(raw, scope.settings, await scope.my_user_id())
            )
        await scope.client.update_recipe(body)
    return await _saved(scope, raw["id"], action="updated", changed=_friendly(changed), notes=notes)


def register(server: MCPServer[AppContext], settings: Settings) -> None:
    @server.tool(title="Create recipe", annotations=ADDITIVE)
    async def create_recipe(
        ctx: Context[Any, Any],
        title: Title,
        ingredients: Annotated[
            str | None, Field(max_length=MAX_TEXT, description="One per line; a line like [Sauce] starts a section")
        ] = None,
        instructions: Annotated[
            str | None, Field(max_length=MAX_TEXT, description="One step per line; [Heading] lines start a section")
        ] = None,
        description: Text = None,
        notes: Text = None,
        recipe_yield: Annotated[str | None, Field(max_length=254, description="Free text, e.g. '4 servings'")] = None,
        active_time: Annotated[str | None, Field(max_length=254, description="Free text, e.g. '20 minutes'")] = None,
        total_time: Annotated[
            str | None, Field(max_length=254, description="Free text, e.g. '1 hour 30 minutes'")
        ] = None,
        source: Annotated[str | None, Field(max_length=254, description="Where it's from, e.g. a cookbook")] = None,
        source_url: Annotated[str | None, Field(max_length=2048, description="Web page it came from")] = None,
        rating: Annotated[int | None, Field(ge=1, le=5, description="1 to 5 stars")] = None,
        labels: OptionalLabels = None,
        folder: FolderArg = "main",
    ) -> RecipeSaved:
        """Create a new recipe in the user's collection. Only the title is required."""
        scope = app(ctx)
        fields = _text_changes(
            title=title,
            ingredients=ingredients,
            instructions=instructions,
            description=description,
            notes=notes,
            recipe_yield=recipe_yield,
            active_time=active_time,
            total_time=total_time,
            source=source,
            source_url=source_url,
        )
        fields.update(rating=rating, folder=folder)
        notes_out: list[str] = []
        async with upstream_errors():
            if labels:
                fields["labelIds"], created = await resolve_labels(scope.client, labels)
                if created:
                    notes_out.append(f"New labels created: {', '.join(created)}")
            recipe_id = await scope.client.create_recipe(create_body(fields))
        return await _saved(scope, recipe_id, action="created", notes=notes_out)

    @server.tool(
        title="Import recipe from a web page",
        annotations=ADDITIVE.model_copy(update={"open_world_hint": True}),
    )
    async def import_recipe_from_url(
        ctx: Context[Any, Any],
        url: Annotated[
            str, Field(pattern=r"^https?://\S+$", max_length=2048, description="Address of a web page with a recipe")
        ],
        labels: OptionalLabels = None,
        folder: FolderArg = "main",
    ) -> RecipeSaved:
        """Save a recipe from a web page: RecipeSage reads the page and extracts the recipe and its image.

        Check the result: extraction from some sites is incomplete. Fix it with update_recipe if needed.
        """
        scope = app(ctx)
        notes_out: list[str] = []
        async with upstream_errors():
            clipped = await scope.client.clip(url)
        fields: dict[str, Any] = {
            name: clipped[name].strip()
            for name in (
                "title",
                "description",
                "yield",
                "activeTime",
                "totalTime",
                "source",
                "notes",
                "ingredients",
                "instructions",
            )
            if isinstance(clipped.get(name), str) and clipped[name].strip()
        }
        if not fields.get("ingredients") and not fields.get("instructions"):
            raise ToolError("RecipeSage couldn't find a recipe on that page. Nothing was saved.")
        fields.setdefault("title", "Imported recipe")
        fields["url"] = url
        fields["folder"] = folder
        for name in NUTRITION_NUMBER_FIELDS:
            value = clipped.get(name)
            if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
                fields[name] = value
        for name in NUTRITION_TEXT_FIELDS:
            if isinstance(clipped.get(name), str) and clipped[name].strip():
                fields[name] = clipped[name].strip()
        image_url = clipped.get("imageURL")
        if isinstance(image_url, str) and image_url.startswith(("http://", "https://")):
            try:
                fields["imageIds"] = [await scope.client.create_image_from_url(image_url)]
            except RecipeSageError:
                notes_out.append("The recipe's image couldn't be saved; the recipe was saved without it.")
        async with upstream_errors():
            if labels:
                fields["labelIds"], created = await resolve_labels(scope.client, labels)
                if created:
                    notes_out.append(f"New labels created: {', '.join(created)}")
            recipe_id = await scope.client.create_recipe(create_body(fields))
        return await _saved(scope, recipe_id, action="created", notes=notes_out)

    @server.tool(title="Update recipe", annotations=OVERWRITES)
    async def update_recipe(
        ctx: Context[Any, Any],
        recipe_id: RecipeId,
        title: Annotated[str | None, Field(min_length=1, max_length=254)] = None,
        ingredients: Annotated[
            str | None, Field(max_length=MAX_TEXT, description="Replaces all ingredients; one per line")
        ] = None,
        instructions: Annotated[
            str | None, Field(max_length=MAX_TEXT, description="Replaces all instructions; one step per line")
        ] = None,
        description: Text = None,
        notes: Text = None,
        recipe_yield: Annotated[str | None, Field(max_length=254)] = None,
        active_time: Annotated[str | None, Field(max_length=254)] = None,
        total_time: Annotated[str | None, Field(max_length=254)] = None,
        source: Annotated[str | None, Field(max_length=254)] = None,
        source_url: Annotated[str | None, Field(max_length=2048)] = None,
        rating: Annotated[int | None, Field(ge=0, le=5, description="1 to 5 stars; 0 removes the rating")] = None,
        last_made_at: Annotated[date | None, Field(description="Date the user last made it (YYYY-MM-DD)")] = None,
        folder: Annotated[Literal["main", "inbox"] | None, Field(description="Move to 'main' or 'inbox'")] = None,
    ) -> RecipeSaved:
        """Change some fields of one of the user's own recipes. Everything not passed stays exactly as it is.

        Text fields replace the old text completely (pass "" to clear one), so to edit part of the
        ingredients or instructions, start from get_recipe's text. Labels have their own tools.
        """
        changes = _text_changes(
            title=title,
            ingredients=ingredients,
            instructions=instructions,
            description=description,
            notes=notes,
            recipe_yield=recipe_yield,
            active_time=active_time,
            total_time=total_time,
            source=source,
            source_url=source_url,
        )
        if rating is not None:
            changes["rating"] = rating or None
        if last_made_at is not None:
            changes["lastMadeAt"] = last_made_at.isoformat()
        if folder is not None:
            changes["folder"] = folder
        if not changes:
            raise ToolError("Nothing to change: pass at least one field.")
        scope = app(ctx)
        raw = await own_recipe(scope, recipe_id)
        return await _apply(scope, raw, changes, [])

    @server.tool(title="Add labels to recipe", annotations=ADDITIVE.model_copy(update={"idempotent_hint": True}))
    async def add_labels_to_recipe(ctx: Context[Any, Any], recipe_id: RecipeId, labels: LabelTitles) -> RecipeSaved:
        """Add labels (tags) to one of the user's own recipes, creating labels that don't exist yet.

        The recipe's other labels stay.
        """
        scope = app(ctx)
        raw = await own_recipe(scope, recipe_id)
        notes: list[str] = []
        async with upstream_errors():
            ids, created = await resolve_labels(scope.client, labels)
            current = current_fields(raw)["labelIds"]
        if created:
            notes.append(f"New labels created: {', '.join(created)}")
        return await _apply(scope, raw, {"labelIds": current + [i for i in ids if i not in current]}, notes)

    @server.tool(title="Remove labels from recipe", annotations=OVERWRITES)
    async def remove_labels_from_recipe(
        ctx: Context[Any, Any], recipe_id: RecipeId, labels: LabelTitles
    ) -> RecipeSaved:
        """Take labels off one of the user's own recipes. The labels themselves aren't deleted."""
        scope = app(ctx)
        raw = await own_recipe(scope, recipe_id)
        wanted = {title.strip().casefold() for title in labels}
        async with upstream_errors():
            current = current_fields(raw)["labelIds"]
        titles = {
            item.get("labelId") or (item.get("label") or {}).get("id"): ((item.get("label") or {}).get("title") or "")
            for item in raw.get("recipeLabels") or []
        }
        keep = [label_id for label_id in current if titles.get(label_id, "").casefold() not in wanted]
        found = {titles.get(label_id, "").casefold() for label_id in current} & wanted
        missing = sorted(t.strip() for t in labels if t.strip().casefold() not in found)
        notes = [f"Not on this recipe: {', '.join(missing)}"] if missing else []
        return await _apply(scope, raw, {"labelIds": keep}, notes)

    if not settings.enable_delete_tools:
        return

    @server.tool(title="Delete recipe", annotations=DELETES)
    async def delete_recipe(
        ctx: Context[Any, Any],
        recipe_id: RecipeId,
        confirm: Annotated[bool, Field(description="Must be true, after the user has confirmed this deletion")] = False,
    ) -> RecipeDeleted:
        """Permanently delete one of the user's own recipes. Ask the user first; this can't be undone."""
        require_confirm(confirm, "a recipe")
        scope = app(ctx)
        raw = await own_recipe(scope, recipe_id)
        async with upstream_errors(not_found=NOT_FOUND_RECIPE):
            await scope.client.delete_recipe(recipe_id)
        return RecipeDeleted(deleted=recipe_id, title=raw.get("title") or "(untitled)")
