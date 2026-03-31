"""Monarch Money integration: find transactions and apply splits/recategorization."""

import json
import os
from datetime import datetime, timedelta
from typing import Optional

from monarchmoney import MonarchMoney, RequireMFAException

from claude_categorizer import CategorizedItem

SESSION_FILE = "credentials/monarch_session.json"
AMAZON_MERCHANT_KEYWORDS = ["amazon", "amzn"]


async def get_monarch_client(email: str, password: str, mfa_secret: Optional[str] = None) -> MonarchMoney:
    """Authenticate with Monarch Money, reusing a cached session if available."""
    mm = MonarchMoney()

    if os.path.exists(SESSION_FILE):
        mm.load_session(SESSION_FILE)
        # Verify the session is still valid by making a lightweight call
        try:
            await mm.get_account_holdings()
            return mm
        except Exception:
            pass  # Session expired; fall through to re-login

    try:
        if mfa_secret:
            await mm.login(email, password, mfa_secret_key=mfa_secret)
        else:
            await mm.login(email, password)
    except RequireMFAException:
        mfa_code = input("Enter your Monarch Money MFA code: ").strip()
        await mm.multi_factor_authenticate(email, password, mfa_code)

    os.makedirs("credentials", exist_ok=True)
    mm.save_session(SESSION_FILE)
    return mm


def _is_amazon_merchant(merchant_name: str) -> bool:
    name_lower = (merchant_name or "").lower()
    return any(kw in name_lower for kw in AMAZON_MERCHANT_KEYWORDS)


async def find_transaction(
    mm: MonarchMoney,
    amount: float,
    order_date: datetime,
    date_window_days: int = 3,
) -> Optional[dict]:
    """
    Find a Monarch Money transaction matching an Amazon order.

    Matches by:
    - Merchant name contains "amazon" or "amzn"
    - Amount within $0.01 of the given amount
    - Date within ±date_window_days of order_date

    Returns the transaction dict or None if not found.
    """
    start = (order_date - timedelta(days=date_window_days)).strftime("%Y-%m-%d")
    end = (order_date + timedelta(days=date_window_days)).strftime("%Y-%m-%d")

    result = await mm.get_transactions(
        start_date=start,
        end_date=end,
        search="amazon",
        limit=100,
    )

    transactions = result.get("allTransactions", {}).get("results", [])

    for txn in transactions:
        merchant = txn.get("merchant", {}) or {}
        merchant_name = merchant.get("name", "") or txn.get("merchantName", "") or ""

        if not _is_amazon_merchant(merchant_name):
            continue

        txn_amount = abs(float(txn.get("amount", 0)))
        if abs(txn_amount - abs(amount)) <= 0.01:
            return txn

    return None


async def apply_categorization(
    mm: MonarchMoney,
    transaction: dict,
    categorized_items: list[CategorizedItem],
    dry_run: bool = False,
) -> dict:
    """
    Apply categorization to a Monarch Money transaction.

    - Single category across all items → update_transaction category only.
    - Multiple categories → split the transaction proportionally.

    Returns a summary dict describing what was (or would be) done.
    """
    transaction_id = transaction["id"]
    txn_amount = float(transaction.get("amount", 0))
    # Monarch stores expenses as negative; work with the absolute value for math
    txn_abs = abs(txn_amount)
    sign = -1 if txn_amount < 0 else 1

    unique_categories = {ci.category_id for ci in categorized_items}

    if len(unique_categories) == 1:
        # Simple re-categorization
        category_id = categorized_items[0].category_id
        category_name = categorized_items[0].category_name
        summary = {
            "action": "recategorize",
            "transaction_id": transaction_id,
            "category_id": category_id,
            "category_name": category_name,
        }
        if not dry_run:
            await mm.update_transaction(
                transaction_id=transaction_id,
                category_id=category_id,
            )
        return summary

    # Build proportional splits
    items_total = sum(ci.item.line_total for ci in categorized_items)

    splits: list[dict] = []
    allocated = 0.0

    for i, ci in enumerate(categorized_items):
        is_last = i == len(categorized_items) - 1
        if is_last:
            # Use remainder to avoid rounding errors
            split_amount = round(sign * (txn_abs - allocated), 2)
        else:
            proportion = ci.item.line_total / items_total if items_total else (1 / len(categorized_items))
            split_amount = round(sign * txn_abs * proportion, 2)
            allocated += abs(split_amount)

        splits.append({
            "merchantName": ci.item.name[:100],
            "amount": split_amount,
            "categoryId": ci.category_id,
        })

    summary = {
        "action": "split",
        "transaction_id": transaction_id,
        "splits": [
            {
                "name": s["merchantName"],
                "amount": s["amount"],
                "category_id": s["categoryId"],
                "category_name": next(
                    (ci.category_name for ci in categorized_items if ci.item.name[:100] == s["merchantName"]),
                    "",
                ),
            }
            for s in splits
        ],
    }

    if not dry_run:
        await mm.update_transaction_splits(
            transaction_id=transaction_id,
            split_data=splits,
        )

    return summary
