"""Parse Amazon order confirmation emails to extract order details."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from bs4 import BeautifulSoup


@dataclass
class Item:
    name: str
    quantity: int
    unit_price: float
    line_total: float


@dataclass
class Order:
    order_id: str
    order_date: datetime
    items: list[Item] = field(default_factory=list)
    # The email-stated subtotal (before tax/shipping); may differ from
    # the actual credit card charge if items shipped separately.
    subtotal: float = 0.0


def _parse_price(text: str) -> Optional[float]:
    """Extract a float dollar amount from text like '$12.34' or '12.34'."""
    match = re.search(r"\$?([\d,]+\.\d{2})", text.replace(",", ""))
    if match:
        return float(match.group(1).replace(",", ""))
    return None


def _extract_order_id(soup: BeautifulSoup, subject: str = "") -> str:
    """Find the Amazon order ID (format: 123-1234567-1234567)."""
    pattern = r"\b(\d{3}-\d{7}-\d{7})\b"

    # Try the email subject first
    if subject:
        m = re.search(pattern, subject)
        if m:
            return m.group(1)

    # Search full text
    text = soup.get_text(" ")
    m = re.search(pattern, text)
    return m.group(1) if m else "unknown"


def _extract_items_from_table(soup: BeautifulSoup) -> list[Item]:
    """
    Amazon order confirmation emails embed items in HTML tables.
    This tries several structural patterns used across Amazon email templates.
    """
    items: list[Item] = []

    # Strategy 1: Look for cells/rows where a price appears adjacent to a product name.
    # Amazon often uses a fixed-width table layout with item image | name | price columns.
    all_rows = soup.find_all("tr")
    for row in all_rows:
        cells = row.find_all("td")
        if len(cells) < 2:
            continue

        cell_texts = [c.get_text(" ", strip=True) for c in cells]
        full_row_text = " ".join(cell_texts)

        # Skip header/footer rows
        if re.search(r"(order total|subtotal|shipping|tax|grand total|estimated|delivery)", full_row_text, re.I):
            continue

        # Look for a price in the row
        price = _parse_price(full_row_text)
        if price is None or price <= 0:
            continue

        # Find the most descriptive cell (longest text that isn't just a price)
        name_cell = ""
        for text in cell_texts:
            if len(text) > len(name_cell) and not re.match(r"^\$?[\d,.]+$", text.strip()):
                name_cell = text

        if not name_cell or len(name_cell) < 5:
            continue

        # Truncate very long names (Amazon sometimes includes reviews/descriptions)
        name = name_cell[:120].strip()

        # Try to find quantity (look for "Qty: N" or "Quantity: N")
        qty_match = re.search(r"[Qq]u?a?n?t?i?t?y?[:\s]+(\d+)", full_row_text)
        qty = int(qty_match.group(1)) if qty_match else 1

        items.append(Item(
            name=name,
            quantity=qty,
            unit_price=round(price / qty, 2),
            line_total=round(price, 2),
        ))

    return items


def _deduplicate_items(items: list[Item]) -> list[Item]:
    """Remove duplicate items (same name + price) that can arise from repeated rows."""
    seen: set[tuple] = set()
    unique: list[Item] = []
    for item in items:
        key = (item.name[:60], item.line_total)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _extract_subtotal(soup: BeautifulSoup) -> float:
    """Try to extract the order subtotal from summary rows."""
    text = soup.get_text(" ")
    # Look for "Order Total: $XX.XX" or "Subtotal: $XX.XX"
    for pattern in [
        r"[Oo]rder\s+[Tt]otal[:\s]+\$?([\d,]+\.\d{2})",
        r"[Ss]ubtotal[:\s]+\$?([\d,]+\.\d{2})",
    ]:
        m = re.search(pattern, text)
        if m:
            return float(m.group(1).replace(",", ""))
    return 0.0


def parse_order_email(html_body: str, email_date: datetime, subject: str = "") -> Optional[Order]:
    """
    Parse an Amazon order confirmation email.

    Returns an Order, or None if parsing fails to find any items.
    """
    if not html_body:
        return None

    soup = BeautifulSoup(html_body, "lxml")

    order_id = _extract_order_id(soup, subject)
    items = _extract_items_from_table(soup)
    items = _deduplicate_items(items)

    if not items:
        return None

    subtotal = _extract_subtotal(soup)
    if not subtotal:
        subtotal = round(sum(i.line_total for i in items), 2)

    return Order(
        order_id=order_id,
        order_date=email_date,
        items=items,
        subtotal=subtotal,
    )
