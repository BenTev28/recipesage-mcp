"""Async client for RecipeSage's public REST API (`<api>/compat/v2/<router>/<procedure>`).

Queries are GET with query-string parameters; mutations are POST with a JSON body. The OpenAPI spec at
`<api>/openapi.json` is authoritative. This module never logs request bodies, tokens or upstream
error bodies above DEBUG, and every message it raises has been through `redact()`.
"""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any, Literal, Protocol

import httpx

from . import __version__
from .redact import redact, secrets

log = logging.getLogger(__name__)

Folder = Literal["main", "inbox"]


class RecipeSageError(Exception):
    """An upstream call failed. `str()` is safe to show to a user."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(redact(message))
        self.status = status


class RecipeSageAuthError(RecipeSageError):
    """The session is missing, expired or was rejected (or a login failed)."""


class RecipeSageUnavailable(RecipeSageError):
    """RecipeSage could not be reached or timed out."""


class RecipeSageNotFound(RecipeSageError):
    """The requested item doesn't exist or isn't visible to this user."""


class TokenProvider(Protocol):
    """Supplies the RecipeSage session token for the current user."""

    async def get_token(self) -> str: ...

    async def on_unauthorized(self, rejected_token: str) -> bool:
        """Called after a 401. Return True if a fresh token is now available and the call should be retried."""
        ...


class RecipeSageClient:
    def __init__(
        self,
        api_base: str,
        tokens: TokenProvider | None,
        *,
        timeout: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
        _shared_http: httpx.AsyncClient | None = None,
    ) -> None:
        self._tokens = tokens
        self._owns_http = _shared_http is None
        self._http = _shared_http or httpx.AsyncClient(
            base_url=api_base.rstrip("/") + "/compat/v2/",
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": f"recipesage-mcp/{__version__}", "Accept": "application/json"},
            follow_redirects=False,
        )

    def bound(self, tokens: TokenProvider) -> RecipeSageClient:
        """A client for one user that shares this client's connection pool. Closing it is a no-op."""
        return RecipeSageClient("", tokens, _shared_http=self._http)

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> RecipeSageClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    # Transport

    async def _send(
        self,
        method: Literal["GET", "POST"],
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        auth: bool = True,
        retry_on_401: bool = True,
    ) -> Any:
        headers: dict[str, str] = {}
        token: str | None = None
        if auth:
            if self._tokens is None:
                raise RecipeSageAuthError("Not signed in to RecipeSage.")
            token = await self._tokens.get_token()
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = await self._http.request(method, path, params=params, json=json, headers=headers)
        except httpx.TimeoutException:
            raise RecipeSageUnavailable("RecipeSage did not respond in time.") from None
        except httpx.HTTPError as exc:
            log.debug("RecipeSage request to %s failed: %s", path, redact(repr(exc)))
            raise RecipeSageUnavailable("Could not reach RecipeSage.") from None

        if response.status_code == 401 and auth:
            if (
                retry_on_401
                and token is not None
                and self._tokens is not None
                and await self._tokens.on_unauthorized(token)
            ):
                return await self._send(method, path, params=params, json=json, auth=auth, retry_on_401=False)
            raise RecipeSageAuthError("RecipeSage session is invalid or expired; sign in again.", status=401)
        if response.status_code >= 400:
            raise self._error_from(response, path)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise RecipeSageError(f"RecipeSage returned a non-JSON response for {path}.") from None

    @staticmethod
    def _error_from(response: httpx.Response, path: str) -> RecipeSageError:
        detail = ""
        try:
            body = response.json()
            if isinstance(body, dict) and isinstance(body.get("message"), str):
                detail = body["message"][:300]
        except ValueError:
            pass
        log.debug("RecipeSage %s -> HTTP %s", path, response.status_code)
        if response.status_code >= 500:
            return RecipeSageUnavailable(
                f"RecipeSage had an internal error (HTTP {response.status_code}).", response.status_code
            )
        if response.status_code == 404:
            return RecipeSageNotFound(detail or "Not found.", 404)
        suffix = f": {detail}" if detail else ""
        return RecipeSageError(
            f"RecipeSage rejected the request (HTTP {response.status_code}){suffix}", response.status_code
        )

    # users

    async def login(self, email: str, password: str, *, remember_secrets: bool = True) -> dict[str, Any]:
        """Exchange email + password for a session. Returns `{token, userId, email}`. Never logs inputs.

        `remember_secrets` adds the password and token to the process-wide redaction list. That suits the
        single configured user of stdio mode; the multi-user login page passes False so the list doesn't
        grow with (and keep) every user's credentials. Pattern redaction still applies.
        """
        if remember_secrets:
            secrets.add(password)
        try:
            data = await self._send("POST", "users/login", json={"email": email, "password": password}, auth=False)
        except RecipeSageError as exc:
            if exc.status in (400, 401, 403, 404):
                raise RecipeSageAuthError("Invalid email or password.", status=exc.status) from None
            raise
        if not isinstance(data, dict) or not isinstance(data.get("token"), str):
            raise RecipeSageError("RecipeSage login returned an unexpected response.")
        if remember_secrets:
            secrets.add(data["token"])
        return data

    async def logout(self) -> None:
        await self._send("POST", "users/logout", json={}, retry_on_401=False)

    async def validate_session(self) -> bool:
        try:
            await self._send("GET", "users/validateSession", retry_on_401=False)
        except RecipeSageAuthError:
            return False
        return True

    async def get_me(self) -> dict[str, Any]:
        data = await self._send("GET", "users/getMe")
        if not isinstance(data, dict):
            raise RecipeSageError("RecipeSage returned an unexpected profile response.")
        return data

    # recipes

    async def search_recipes(
        self,
        search_term: str,
        *,
        folder: Folder = "main",
        labels: list[str] | None = None,
        label_intersection: bool | None = None,
        include_all_friends: bool | None = None,
        user_ids: list[str] | None = None,
        ratings: list[int | None] | None = None,
    ) -> dict[str, Any]:
        """Full-text search. Returns `{recipes: [...], totalCount}`. RecipeSage returns every match (no paging)."""
        body: dict[str, Any] = {"searchTerm": search_term, "folder": folder}
        if labels:
            body["labels"] = labels
        if label_intersection is not None:
            body["labelIntersection"] = label_intersection
        if include_all_friends is not None:
            body["includeAllFriends"] = include_all_friends
        if user_ids:
            body["userIds"] = user_ids
        if ratings:
            body["ratings"] = ratings
        data = await self._send("POST", "recipes/searchRecipes", json=body)
        if not isinstance(data, dict) or not isinstance(data.get("recipes"), list):
            raise RecipeSageError("RecipeSage returned an unexpected search response.")
        return data

    async def search_recipes_by_ingredients(
        self, ingredients: list[str], *, include_all_friends: bool | None = None
    ) -> list[dict[str, Any]]:
        """Recipes containing any of the ingredients. Returns `[{recipe, matchedTerms}]`, best matches first."""
        body: dict[str, Any] = {"ingredients": ingredients}
        if include_all_friends is not None:
            body["includeAllFriends"] = include_all_friends
        data = await self._send("POST", "recipes/searchRecipesByIngredients", json=body)
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise RecipeSageError("RecipeSage returned an unexpected ingredient search response.")
        results: list[dict[str, Any]] = data["results"]
        return results

    async def get_recipe(self, recipe_id: str) -> dict[str, Any]:
        return await self._get_object("recipes/getRecipe", id=recipe_id)

    async def create_recipe(self, body: dict[str, Any]) -> str:
        """Create a recipe from a complete `createRecipe` body (see `recipe_edit`). Returns the new id."""
        return await self._mutate_id("recipes/createRecipe", body)

    async def update_recipe(self, body: dict[str, Any]) -> str:
        """Replace a recipe. `body` must be complete: build it with `recipe_edit.update_body`, never by hand."""
        return await self._mutate_id("recipes/updateRecipe", body)

    async def delete_recipe(self, recipe_id: str) -> None:
        await self._send("POST", "recipes/deleteRecipe", json={"id": recipe_id})

    async def clip(self, url: str) -> dict[str, Any]:
        """Ask RecipeSage to extract a recipe from a web page. RecipeSage fetches the page, not this server."""
        data = await self._send("POST", self._outside_compat("clip"), json={"url": url})
        if not isinstance(data, dict):
            raise RecipeSageError("RecipeSage returned an unexpected response for clip.")
        return data

    async def create_image_from_url(self, url: str) -> str:
        """Have RecipeSage download an image for a recipe. Returns the image id."""
        return await self._mutate_id("images/createRecipeImageFromUrl", {"url": url})

    # labels

    async def get_labels(self) -> list[dict[str, Any]]:
        return await self._get_list("labels/getLabels")

    async def create_label(self, title: str) -> str:
        return await self._mutate_id("labels/createLabel", {"title": title, "labelGroupId": None})

    # shopping lists

    async def get_shopping_lists(self) -> list[dict[str, Any]]:
        return await self._get_list("shoppingLists/getShoppingLists")

    async def get_shopping_list(self, shopping_list_id: str) -> dict[str, Any]:
        return await self._get_object("shoppingLists/getShoppingList", id=shopping_list_id)

    async def get_shopping_list_items(self, shopping_list_id: str) -> list[dict[str, Any]]:
        return await self._get_list("shoppingLists/getShoppingListItems", shoppingListId=shopping_list_id)

    async def create_shopping_list_items(self, shopping_list_id: str, items: list[dict[str, Any]]) -> None:
        """Add items: each `{title, recipeId (or None)[, categoryTitle]}`."""
        await self._send(
            "POST", "shoppingLists/createShoppingListItems", json={"shoppingListId": shopping_list_id, "items": items}
        )

    async def update_shopping_list_items(self, shopping_list_id: str, items: list[dict[str, Any]]) -> None:
        """Partial item updates: each `{id, ...fields to change}`."""
        await self._send(
            "POST", "shoppingLists/updateShoppingListItems", json={"shoppingListId": shopping_list_id, "items": items}
        )

    async def delete_shopping_list_items(self, shopping_list_id: str, item_ids: list[str]) -> None:
        await self._send(
            "POST", "shoppingLists/deleteShoppingListItems", json={"shoppingListId": shopping_list_id, "ids": item_ids}
        )

    # meal plans

    async def get_meal_plans(self) -> list[dict[str, Any]]:
        return await self._get_list("mealPlans/getMealPlans")

    async def get_meal_plan(self, meal_plan_id: str) -> dict[str, Any]:
        return await self._get_object("mealPlans/getMealPlan", id=meal_plan_id)

    async def get_meal_plan_items_by_date_range(
        self, meal_plan_id: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]:
        """Items scheduled between two `YYYY-MM-DD` dates, inclusive."""
        return await self._get_list(
            "mealPlans/getMealPlanItemsByDateRange", mealPlanId=meal_plan_id, startDate=start_date, endDate=end_date
        )

    async def create_meal_plan_items(self, meal_plan_id: str, items: list[dict[str, Any]]) -> None:
        """Add items: each `{title, scheduledDate, meal, recipeId (or None)[, notes]}`."""
        await self._send("POST", "mealPlans/createMealPlanItems", json={"mealPlanId": meal_plan_id, "items": items})

    async def delete_meal_plan_items(self, meal_plan_id: str, item_ids: list[str]) -> None:
        await self._send("POST", "mealPlans/deleteMealPlanItems", json={"mealPlanId": meal_plan_id, "ids": item_ids})

    # helpers

    def _outside_compat(self, path: str) -> str:
        """Absolute URL for an endpoint under `<api>/` rather than `<api>/compat/v2/` (e.g. `clip`)."""
        base = str(self._http.base_url)
        return base.removesuffix("compat/v2/") + path

    async def _mutate_id(self, path: str, body: dict[str, Any]) -> str:
        data = await self._send("POST", path, json=body)
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            raise RecipeSageError(f"RecipeSage returned an unexpected response for {path}.")
        return str(data["id"])

    async def _get_object(self, path: str, **params: str) -> dict[str, Any]:
        data = await self._send("GET", path, params=params)
        if not isinstance(data, dict):
            raise RecipeSageError(f"RecipeSage returned an unexpected response for {path}.")
        return data

    async def _get_list(self, path: str, **params: str) -> list[dict[str, Any]]:
        data = await self._send("GET", path, params=params or None)
        if not isinstance(data, list):
            raise RecipeSageError(f"RecipeSage returned an unexpected response for {path}.")
        return data
