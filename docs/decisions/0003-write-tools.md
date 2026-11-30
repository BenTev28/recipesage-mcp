# 0003: Write tools

- Status: accepted
- Date: 2026-11-30
- Builds on: [0001](0001-stack-and-auth-design.md)

## Context

Decision 0001 put write tools in v1, on by default, with delete tools behind a flag. Two RecipeSage facts shape how they work:

- `updateRecipe` replaces the whole recipe. A field left out is cleared. `labelIds` replaces the label set, and leaving out `imageIds` or `linkedRecipeIds` drops the images or links.
- RecipeSage lets a user read friends' shared recipes, but our tools must never change something the user didn't ask to change. That includes other people's recipes.

## Decision

**One merge helper for every recipe write** (`recipe_edit.py`).

- `update_body(raw, changes)` starts from the recipe as `getRecipe` returns it and carries every field over: the text fields, `rating`, `folder`, `lastMadeAt` (as a date), `labelIds`, `imageIds` (in display order), `linkedRecipeIds` and all nutrition fields. It then applies only `changes`.
- **It refuses an update when `getRecipe` returns a field it doesn't know.** A newer RecipeSage might add data that a blind update would erase, so the tool reports the unknown field names and asks for an upgrade rather than risk it. It also refuses when labels, images, links or the date come back in an unexpected shape.
- Label changes go through the same helper (`labelIds` = current labels plus or minus the requested ones), so there is a single, tested path.
- A write that wouldn't change anything isn't sent.
- Reading then writing is not atomic. An edit made in RecipeSage between the two calls (a second or so) would be overwritten. RecipeSage has no conditional update, and the window is small for one person's recipes.

**Ownership.** Tools that change or delete a recipe fetch it first and refuse unless the signed-in user owns it. RecipeSage may enforce this too, but we don't rely on it, and the message names the owner.

**Tools.**

| Tool | Annotation |
|---|---|
| `create_recipe`, `import_recipe_from_url` | additive (`import` is also open-world: RecipeSage fetches the page) |
| `update_recipe`, `remove_labels_from_recipe` | destructive, idempotent (they overwrite) |
| `add_labels_to_recipe`, `check_off_shopping_list_items` | additive, idempotent |
| `add_shopping_list_items`, `add_recipe_to_shopping_list`, `add_meal_plan_items` | additive |
| `delete_recipe`, `remove_shopping_list_items`, `remove_meal_plan_items` | destructive, need `confirm=true`, registered only with `ENABLE_DELETE_TOOLS` |

- `update_recipe` takes each field as an optional argument: omitted means unchanged, `""` clears a text field and `rating=0` clears the rating. Labels have their own tools. Nutrition and linked recipes aren't editable yet, but are always preserved.
- Labels are matched by title, ignoring case; missing labels are created. Removing a label from a recipe never deletes the label.
- `import_recipe_from_url` uses RecipeSage's own `clip`, so the page is fetched by RecipeSage, not by this server. Only `http(s)` URLs are accepted. The page's image is saved through `images/createRecipeImageFromUrl`; if that fails the recipe is saved without it and the result says so. A site's rating isn't copied. If no ingredients or instructions are found, nothing is saved.
- `add_recipe_to_shopping_list` adds one item per ingredient line, skipping blank lines and `[Section]` headings, and links each item to the recipe. `skip` leaves out lines containing given words (e.g. salt).
- Batch sizes are capped at or below RecipeSage's own limits: 100 shopping items, 50 meal plan entries and 20 labels per call.
- Every write tool returns the changed object as RecipeSage now has it, so the model can confirm the result to the user.

**Flags.** `ENABLE_WRITE_TOOLS` (default on) registers the write tools; `ENABLE_DELETE_TOOLS` (default off) adds the delete tools and only works together with write tools. Unregistered tools are invisible to clients. The server's instructions to the model grow with the flags: make only the changes asked for, and confirm in the conversation before deleting.

**Never exposed** (unchanged from 0001): deleting all recipes or recipes by label, deleting labels, account changes, and publishing.

## Consequences

- A RecipeSage upgrade that adds a recipe field disables `update_recipe` and the label tools until this project knows the field. Reads and creates keep working. That's the price of never silently erasing data.
- Shopping list and meal plan collaborators can add to and check off shared lists and plans, as they can in RecipeSage.
- Not yet covered: editing nutrition, linked recipes and images; creating, renaming or deleting shopping lists, meal plans and labels; moving meal plan items (remove and re-add instead, with deletes enabled).
