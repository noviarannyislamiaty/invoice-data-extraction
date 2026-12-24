"""Pydantic schema for an extracted invoice, plus arithmetic validation."""

from __future__ import annotations

from datetime import date
from typing import Optional

from pydantic import BaseModel, Field, field_validator

MONEY_TOL = 0.011  # one cent plus float noise


class LineItem(BaseModel):
    """A single billed line on an invoice."""

    description: str = Field(min_length=1)
    quantity: float = Field(gt=0)
    unit_price: float = Field(ge=0)
    amount: float = Field(ge=0)


class Invoice(BaseModel):
    """Structured invoice record. Optional fields may be missing on the document."""

    invoice_number: str = Field(min_length=3)
    invoice_date: date
    due_date: Optional[date] = None
    vendor_name: str = Field(min_length=2)
    bill_to: str = Field(min_length=2)
    currency: str = Field(pattern=r"^(USD|EUR|GBP)$")
    line_items: list[LineItem] = Field(min_length=1)
    subtotal: float = Field(ge=0)
    tax_rate: Optional[float] = Field(default=None, ge=0, le=30)
    tax: float = Field(ge=0)
    total: float = Field(ge=0)

    @field_validator("invoice_number")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


def arithmetic_issues(inv: Invoice) -> list[str]:
    """Return human-readable arithmetic problems (empty list means the invoice balances)."""
    issues: list[str] = []
    for i, li in enumerate(inv.line_items, 1):
        if abs(round(li.quantity * li.unit_price, 2) - li.amount) > MONEY_TOL:
            issues.append(
                f"line {i}: qty x unit = {li.quantity * li.unit_price:.2f} but amount = {li.amount:.2f}"
            )
    line_sum = round(sum(li.amount for li in inv.line_items), 2)
    if abs(line_sum - inv.subtotal) > MONEY_TOL:
        issues.append(f"line items sum to {line_sum:.2f} but subtotal = {inv.subtotal:.2f}")
    if inv.tax_rate is not None:
        expected_tax = round(inv.subtotal * inv.tax_rate / 100, 2)
        if abs(expected_tax - inv.tax) > 0.021:
            issues.append(
                f"tax {inv.tax:.2f} != subtotal x {inv.tax_rate}% = {expected_tax:.2f}"
            )
    if abs(round(inv.subtotal + inv.tax, 2) - inv.total) > MONEY_TOL:
        issues.append(
            f"subtotal + tax = {inv.subtotal + inv.tax:.2f} but total = {inv.total:.2f}"
        )
    if inv.due_date is not None and inv.due_date < inv.invoice_date:
        issues.append("due date is before invoice date")
    return issues
