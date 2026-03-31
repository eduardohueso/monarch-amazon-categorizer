"""Configuration loading and Monarch Money category caching."""

import json
import os

from dotenv import load_dotenv

load_dotenv()

CATEGORIES_CACHE_FILE = "credentials/categories.json"


def get_env(key: str) -> str:
    value = os.getenv(key)
    if not value:
        raise EnvironmentError(
            f"Missing required environment variable: {key}\n"
            "Copy .env.example to .env and fill in your credentials."
        )
    return value


def get_anthropic_api_key() -> str:
    return get_env("ANTHROPIC_API_KEY")


def get_monarch_credentials() -> tuple[str, str, str | None]:
    """Returns (email, password, mfa_secret_or_None)."""
    email = get_env("MONARCH_EMAIL")
    password = get_env("MONARCH_PASSWORD")
    mfa_secret = os.getenv("MONARCH_MFA_SECRET")  # optional
    return email, password, mfa_secret


async def load_monarch_categories(mm_client) -> dict[str, str]:
    """
    Fetch Monarch Money categories and cache them locally.

    Returns {category_id: category_name}.
    If a cache exists it is used directly (delete credentials/categories.json to refresh).
    """
    if os.path.exists(CATEGORIES_CACHE_FILE):
        with open(CATEGORIES_CACHE_FILE) as f:
            return json.load(f)

    result = await mm_client.get_transaction_categories()
    # The library returns a dict with a nested list; structure varies by version.
    # Handle both common shapes.
    raw = result
    if isinstance(raw, dict):
        # Try common keys
        for key in ("categories", "transactionCategories", "data"):
            if key in raw:
                raw = raw[key]
                break

    categories: dict[str, str] = {}
    for cat in raw:
        if isinstance(cat, dict):
            cat_id = str(cat.get("id", ""))
            cat_name = cat.get("name", "")
            if cat_id and cat_name:
                categories[cat_id] = cat_name

    os.makedirs("credentials", exist_ok=True)
    with open(CATEGORIES_CACHE_FILE, "w") as f:
        json.dump(categories, f, indent=2)

    return categories
