"""Use Claude AI to categorize Amazon order items against Monarch Money categories."""

import json
from dataclasses import dataclass

import anthropic

from email_parser import Item

MODEL = "claude-sonnet-4-6"


@dataclass
class CategorizedItem:
    item: Item
    category_id: str
    category_name: str


def categorize_items(
    items: list[Item],
    categories: dict[str, str],
    api_key: str,
) -> list[CategorizedItem]:
    """
    Use a single Claude call to assign a Monarch Money category to each item.

    Args:
        items: Items extracted from an Amazon order email.
        categories: {category_id: category_name} from Monarch Money.
        api_key: Anthropic API key.

    Returns:
        List of CategorizedItem with category_id and category_name filled in.
    """
    client = anthropic.Anthropic(api_key=api_key)

    categories_text = "\n".join(f"  {cat_id}: {name}" for cat_id, name in sorted(categories.items(), key=lambda x: x[1]))

    items_text = "\n".join(
        f"  {i + 1}. {item.name} (qty: {item.quantity}, price: ${item.line_total:.2f})"
        for i, item in enumerate(items)
    )

    prompt = f"""You are categorizing Amazon purchases for a personal finance app.

Available Monarch Money budget categories (id: name):
{categories_text}

Amazon order items to categorize:
{items_text}

For each item, choose the single best matching category from the list above.
Respond with a JSON array only, no other text. Each element must have:
  - "index": 1-based item number (integer)
  - "category_id": the category id string from the list
  - "category_name": the category name string from the list

Example response format:
[
  {{"index": 1, "category_id": "123", "category_name": "Groceries"}},
  {{"index": 2, "category_id": "456", "category_name": "Electronics"}}
]"""

    message = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )

    response_text = message.content[0].text.strip()

    # Strip markdown code fences if present
    if response_text.startswith("```"):
        lines = response_text.splitlines()
        response_text = "\n".join(
            line for line in lines if not line.startswith("```")
        ).strip()

    assignments: list[dict] = json.loads(response_text)

    # Build a lookup by index
    by_index = {a["index"]: a for a in assignments}

    result: list[CategorizedItem] = []
    for i, item in enumerate(items):
        assignment = by_index.get(i + 1)
        if assignment:
            result.append(CategorizedItem(
                item=item,
                category_id=str(assignment["category_id"]),
                category_name=assignment["category_name"],
            ))
        else:
            # Fallback: use the first category if Claude missed an item
            fallback_id, fallback_name = next(iter(categories.items()))
            result.append(CategorizedItem(
                item=item,
                category_id=fallback_id,
                category_name=fallback_name,
            ))

    return result
