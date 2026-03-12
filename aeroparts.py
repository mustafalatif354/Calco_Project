from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import uuid

# --- Data models -------------------------------------------------------------

@dataclass
class Part:
    part_no: str
    description: str
    aircraft_type: str
    requires_certificate: bool
    shelf_life_days: Optional[int]
    hazmat: bool


@dataclass
class StockItem:
    part_no: str
    warehouse: str
    on_hand: int
    reserved: int
    safety_stock: int
    expires_on: Optional[datetime]


@dataclass
class SupplierOffer:
    supplier: str
    part_no: str
    unit_price: float
    currency: str
    lead_time_days: int
    certified: bool


@dataclass
class OrderRequest:
    request_id: str
    part_no: str
    aircraft_type: str
    quantity: int
    priority: str
    requested_by: str
    needed_by: datetime
    cost_center: str


@dataclass
class OrderResult:
    order_id: str
    source_type: str
    source: str
    quantity: int
    eta: datetime
    total_cost_eur: float
    notes: List[str]


# --- Configuration -----------------------------------------------------------

FX_RATES_TO_EUR = {
    "EUR": 1.0,
    "USD": 0.92
}

PRIORITY_SCORE = {
    "ROUTINE": 1,
    "URGENT": 2,
    "AOG": 3
}

APPROVAL_LIMIT_EUR = 25000


# --- Validation --------------------------------------------------------------

def validate_request(req: OrderRequest, parts: Dict[str, Part]) -> List[str]:

    issues = []

    if req.part_no not in parts:
        issues.append(f"Unknown part_no: {req.part_no}")
        return issues

    part = parts[req.part_no]

    if part.aircraft_type != req.aircraft_type:
        issues.append("Part is not compatible with this aircraft type.")

    if req.quantity <= 0:
        issues.append("Quantity must be greater than zero.")

    if req.quantity > 500:
        issues.append("Quantity too high.")

    if req.priority not in PRIORITY_SCORE:
        issues.append(f"Invalid priority {req.priority}")

    return issues


# --- Stock logic -------------------------------------------------------------

def available_stock(stock: List[StockItem], part_no: str, warehouse: str, at: datetime):

    total = 0

    for s in stock:

        if s.part_no != part_no or s.warehouse != warehouse:
            continue

        if s.expires_on and s.expires_on < at:
            continue

        available = max(0, s.on_hand - s.reserved - s.safety_stock)
        total += available

    return total


def select_warehouse(req: OrderRequest, stock: List[StockItem]):

    candidates = []

    for wh in sorted({s.warehouse for s in stock}):

        avail = available_stock(stock, req.part_no, wh, datetime.utcnow())

        if avail >= req.quantity:
            candidates.append((wh, avail))

    if not candidates:
        return None

    return sorted(candidates, key=lambda x: x[1])[0][0]


def deduct_stock(stock, part_no, warehouse, qty):

    for s in stock:

        if s.part_no == part_no and s.warehouse == warehouse:

            if s.on_hand < qty:
                raise ValueError("Not enough stock")

            s.on_hand -= qty
            return


# --- Supplier logic ----------------------------------------------------------

def select_supplier(req, offers, parts):

    part = parts[req.part_no]

    valid = [o for o in offers if o.part_no == req.part_no]

    if part.requires_certificate:
        valid = [o for o in valid if o.certified]

    if not valid:
        return None

    return sorted(valid, key=lambda o: o.unit_price)[0]


def estimate_eta_from_supplier(offer, req):

    return datetime.utcnow() + timedelta(days=offer.lead_time_days)


def estimate_eta_from_warehouse(warehouse, req):

    base_days = {"AMS": 1, "CDG": 2, "FRA": 2, "MAD": 3}.get(warehouse, 3)

    speed = PRIORITY_SCORE.get(req.priority, 1)

    days = max(0, base_days - (speed - 1))

    return datetime.utcnow() + timedelta(days=days)


# --- Cost logic --------------------------------------------------------------

def to_eur(amount, currency):

    rate = FX_RATES_TO_EUR.get(currency, 1)

    return amount * rate


def calculate_total_cost_eur(source_type, req, offer):

    if source_type == "WAREHOUSE":
        return req.quantity * 15.0

    unit = to_eur(offer.unit_price, offer.currency)

    subtotal = unit * req.quantity

    if req.quantity >= 10:
        subtotal *= 0.95

    return round(subtotal, 2)


# --- Order logic -------------------------------------------------------------

def generate_order_id(req):

    return f"SF-{uuid.uuid4()}"


def place_order(req, parts, stock, offers):

    issues = validate_request(req, parts)

    if issues:
        raise ValueError("; ".join(issues))

    wh = select_warehouse(req, stock)

    if wh:

        eta = estimate_eta_from_warehouse(wh, req)

        if eta > req.needed_by:
            raise ValueError("Warehouse delivery too late")

        total = calculate_total_cost_eur("WAREHOUSE", req, None)

        if total > APPROVAL_LIMIT_EUR and req.priority != "AOG":
            raise PermissionError("Approval required")

        deduct_stock(stock, req.part_no, wh, req.quantity)

        return OrderResult(
            order_id=generate_order_id(req),
            source_type="WAREHOUSE",
            source=wh,
            quantity=req.quantity,
            eta=eta,
            total_cost_eur=total,
            notes=[]
        )

    offer = select_supplier(req, offers, parts)

    if offer is None:
        raise ValueError("No supplier available")

    eta = estimate_eta_from_supplier(offer, req)

    if eta > req.needed_by:
        raise ValueError("Supplier cannot meet deadline")

    total = calculate_total_cost_eur("SUPPLIER", req, offer)

    return OrderResult(
        order_id=generate_order_id(req),
        source_type="SUPPLIER",
        source=offer.supplier,
        quantity=req.quantity,
        eta=eta,
        total_cost_eur=total,
        notes=[]
    )