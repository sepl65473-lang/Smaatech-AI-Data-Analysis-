"""
Pydantic Models for Phase 4B — Invoice & Purchase Order Intelligence.
All monetary fields serialize as exact decimal strings in JSON to avoid binary float drift.
"""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class DateField(BaseModel):
    raw: Optional[str] = None
    iso: Optional[str] = None
    confidence: float = 0.0
    ambiguous: bool = False


class PartyInfo(BaseModel):
    name: Optional[str] = None
    address: Optional[str] = None
    tax_id: Optional[str] = None
    email: Optional[str] = None


class DocumentLineItem(BaseModel):
    line_no: int
    sku: Optional[str] = None
    description: str = ""
    quantity: Optional[str] = None
    unit: Optional[str] = None
    unit_price: Optional[str] = None
    line_discount: Optional[str] = None
    tax_rate: Optional[str] = None
    tax_amount: Optional[str] = None
    line_total: Optional[str] = None
    tax_mode: Literal["exclusive", "inclusive", "unknown"] = "unknown"
    computed_total: Optional[str] = None
    math_ok: Optional[bool] = None


class ValidationFinding(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"]
    field: Optional[str] = None
    expected: Optional[Any] = None
    actual: Optional[Any] = None
    variance: Optional[str] = None
    message: str


class InvoiceData(BaseModel):
    invoice_number: Optional[str] = None
    po_reference: Optional[str] = None
    invoice_date: DateField = Field(default_factory=DateField)
    due_date: DateField = Field(default_factory=DateField)
    vendor: PartyInfo = Field(default_factory=PartyInfo)
    buyer: PartyInfo = Field(default_factory=PartyInfo)
    tax_identifiers: list[str] = Field(default_factory=list)
    currency: Optional[str] = None
    tax_mode: Literal["exclusive", "inclusive", "unknown"] = "unknown"
    line_items: list[DocumentLineItem] = Field(default_factory=list)
    subtotal: Optional[str] = None
    document_discount: Optional[str] = None
    tax_breakdown: dict[str, str] = Field(default_factory=dict)
    tax_total: Optional[str] = None
    shipping_charges: Optional[str] = None
    grand_total: Optional[str] = None


class PurchaseOrderData(BaseModel):
    po_number: Optional[str] = None
    po_date: DateField = Field(default_factory=DateField)
    expected_delivery_date: DateField = Field(default_factory=DateField)
    supplier: PartyInfo = Field(default_factory=PartyInfo)
    buyer: PartyInfo = Field(default_factory=PartyInfo)
    ship_to: Optional[str] = None
    payment_terms: Optional[str] = None
    delivery_terms: Optional[str] = None
    tax_identifiers: list[str] = Field(default_factory=list)
    currency: Optional[str] = None
    tax_mode: Literal["exclusive", "inclusive", "unknown"] = "unknown"
    line_items: list[DocumentLineItem] = Field(default_factory=list)
    subtotal: Optional[str] = None
    document_discount: Optional[str] = None
    tax_total: Optional[str] = None
    shipping_charges: Optional[str] = None
    total_amount: Optional[str] = None


class MatchTolerances(BaseModel):
    qty_abs: str = "0"
    qty_pct: str = "0"
    unit_price_abs: str = "0.01"
    unit_price_pct: str = "0"
    tax_abs: str = "0.05"
    tax_pct: str = "0"
    total_abs: str = "0.05"
    total_pct: str = "0"


class TwoWayMatchRequest(BaseModel):
    invoice_session_id: str
    po_session_id: str
    tolerances: MatchTolerances = Field(default_factory=MatchTolerances)


class DocumentCorrectionRequest(BaseModel):
    expected_version: int
    updates: dict[str, Any]
    reason: Optional[str] = None
