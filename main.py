#!/usr/bin/env python3
"""
Amazon Order Categorizer

Fetches Amazon order confirmation emails from Gmail, categorizes each item
using Claude AI, then updates Monarch Money transactions with splits.

Usage:
    python main.py [--days N] [--dry-run] [--list-categories] [--force]
"""

import argparse
import asyncio
import sys

from claude_categorizer import categorize_items
from config import get_anthropic_api_key, get_monarch_credentials, load_monarch_categories
from email_parser import parse_order_email
from gmail_client import fetch_amazon_orders
from monarch_client import apply_categorization, find_transaction, get_monarch_client


def print_order_summary(order, categorized_items, txn, result, dry_run: bool):
    prefix = "[DRY RUN] " if dry_run else ""
    print(f"\n{'─' * 60}")
    print(f"{prefix}Order {order.order_id}  |  {order.order_date.strftime('%Y-%m-%d')}  |  subtotal: ${order.subtotal:.2f}")
    print(f"  Items:")
    for ci in categorized_items:
        print(f"    • {ci.item.name[:60]:<60}  ${ci.item.line_total:>7.2f}  →  {ci.category_name}")

    if txn is None:
        print(f"  ⚠  No matching Monarch transaction found (searched around {order.order_date.strftime('%Y-%m-%d')} for ${order.subtotal:.2f})")
        return

    merchant = txn.get("merchant", {}) or {}
    merchant_name = merchant.get("name", txn.get("merchantName", "?"))
    print(f"  Monarch txn: {merchant_name}  ${abs(float(txn.get('amount', 0))):.2f}  (id: {txn['id']})")

    if result is None:
        return

    action = result.get("action")
    if action == "recategorize":
        print(f"  {'Would set' if dry_run else 'Set'} category → {result['category_name']}")
    elif action == "split":
        print(f"  {'Would split' if dry_run else 'Split'} into {len(result['splits'])} parts:")
        for s in result["splits"]:
            print(f"    • {s['name'][:50]:<50}  ${abs(s['amount']):>7.2f}  →  {s['category_name']}")


async def list_categories():
    email, password, mfa_secret = get_monarch_credentials()
    mm = await get_monarch_client(email, password, mfa_secret)
    categories = await load_monarch_categories(mm)
    print(f"\n{'ID':<20} {'Name'}")
    print("─" * 50)
    for cat_id, cat_name in sorted(categories.items(), key=lambda x: x[1]):
        print(f"{cat_id:<20} {cat_name}")
    print(f"\nTotal: {len(categories)} categories")


async def run(days: int, dry_run: bool, force: bool):
    print(f"Fetching Amazon order emails from the last {days} days...")
    emails = fetch_amazon_orders(days_back=days)
    print(f"Found {len(emails)} Amazon order email(s).")

    if not emails:
        return

    # Authenticate with Monarch Money
    email, password, mfa_secret = get_monarch_credentials()
    mm = await get_monarch_client(email, password, mfa_secret)

    # Load categories (cached after first run)
    categories = await load_monarch_categories(mm)
    api_key = get_anthropic_api_key()

    processed = 0
    skipped = 0
    unmatched = 0
    errors = 0

    for raw_email in emails:
        try:
            order = parse_order_email(
                html_body=raw_email["html_body"],
                email_date=raw_email["date"],
                subject=raw_email["subject"],
            )
        except Exception as e:
            print(f"\n⚠  Failed to parse email '{raw_email['subject']}': {e}")
            errors += 1
            continue

        if order is None:
            print(f"\n⚠  No items found in: {raw_email['subject']}")
            skipped += 1
            continue

        # Categorize items with Claude
        try:
            categorized_items = categorize_items(order.items, categories, api_key)
        except Exception as e:
            print(f"\n⚠  Claude categorization failed for order {order.order_id}: {e}")
            errors += 1
            continue

        # Find matching Monarch transaction
        txn = await find_transaction(mm, order.subtotal, order.order_date)

        if txn is None:
            print_order_summary(order, categorized_items, None, None, dry_run)
            unmatched += 1
            continue

        # Skip already-split transactions unless --force
        if txn.get("isSplit") and not force:
            print(f"\n↷  Skipping already-split transaction for order {order.order_id} (use --force to re-process)")
            skipped += 1
            continue

        # Apply categorization
        try:
            result = await apply_categorization(mm, txn, categorized_items, dry_run=dry_run)
        except Exception as e:
            print(f"\n⚠  Failed to update Monarch transaction {txn['id']}: {e}")
            errors += 1
            continue

        print_order_summary(order, categorized_items, txn, result, dry_run)
        processed += 1

    print(f"\n{'─' * 60}")
    print(f"Done.  Processed: {processed}  |  Unmatched: {unmatched}  |  Skipped: {skipped}  |  Errors: {errors}")
    if dry_run:
        print("(Dry run — no changes were made to Monarch Money)")


def main():
    parser = argparse.ArgumentParser(
        description="Categorize Amazon orders in Monarch Money using Claude AI."
    )
    parser.add_argument(
        "--days", type=int, default=30,
        help="How many days back to search for Amazon emails (default: 30)"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would change without writing to Monarch Money"
    )
    parser.add_argument(
        "--list-categories", action="store_true",
        help="Print all Monarch Money categories and exit"
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Re-process transactions that are already split"
    )
    args = parser.parse_args()

    if args.list_categories:
        asyncio.run(list_categories())
        sys.exit(0)

    asyncio.run(run(days=args.days, dry_run=args.dry_run, force=args.force))


if __name__ == "__main__":
    main()
