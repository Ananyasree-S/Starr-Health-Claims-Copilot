"""Deterministic adjudication. No LLM calls: same input, same rupee amount."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

CUTOVER = date(2027, 1, 1)          # M7: chosen by ADMISSION date, never by processing date
NON_NETWORK_COPAY = Decimal("15")
COPAY_CAP = Decimal("30")

def money(x) -> Decimal:
    return Decimal(x).quantize(Decimal("0.01"), ROUND_HALF_UP)

@dataclass(frozen=True)
class Line:
    description: str
    amount: Decimal
    category: str = "other"          # "room" | "non_payable" | anything else
    days: int = 0                    # room lines only
    proportionate: bool = False      # does the policy wording scale this line down?

@dataclass(frozen=True)
class Terms:                         # fill from the policy wording + GetPolicy
    plan: str
    age: int
    sum_insured_available: Decimal
    room_cap_per_day: Decimal | None = None
    sub_limit: Decimal | None = None           # e.g. cataract, if it applies to this claim
    waiting_period_clause: str | None = None   # set if a waiting period blocks the claim

@dataclass(frozen=True)
class Claim:
    admission: date | None
    discharge: date | None
    discharge_text: str
    lines: tuple[Line, ...]
    network: bool | None = None

@dataclass
class Result:
    decision: str
    payable: Decimal
    claim_type: str
    rules_version: str
    reasons: list = field(default_factory=list)
    line_results: list = field(default_factory=list)  # (description, billed, allowed, reason)

def claim_type(c: Claim) -> str:
    if c.admission is None or c.admission < CUTOVER:
        return "inpatient"
    text = c.discharge_text.lower().replace("-", " ")
    return "daycare" if "day care" in text or c.admission == c.discharge else "inpatient"

def age_copay(t: Terms) -> Decimal:
    if t.plan == "Senior":
        return Decimal("20")
    if t.plan == "Smart" and t.age >= 61:
        return Decimal("10")
    return Decimal("0")

def adjudicate(c: Claim, t: Terms) -> Result:
    if c.admission is None or c.discharge is None:
        return Result("query", money(0), "inpatient", "unknown", ["Admission or discharge date missing"])
    new = c.admission >= CUTOVER
    kind, version = claim_type(c), "2027.1" if new else "2026"

    def done(decision, payable, reasons, lines=()):
        return Result(decision, money(payable), kind, version,
                      [f"Claim type: {kind}; rules {version}"] + reasons, list(lines))

    if c.discharge < c.admission:
        return done("query", 0, ["Discharge is before admission"])
    if not c.lines:
        return done("query", 0, ["No bill lines extracted"])
    if t.waiting_period_clause:
        return done("reject", 0, [f"Waiting period: {t.waiting_period_clause}"])
    if not new and c.admission == c.discharge:
        return done("query", 0, ["Same-day stay before 1 Jan 2027: officer to check the 24-hour rule"])
    if new and c.network is None:
        return done("query", 0, ["Hospital network status unknown: officer must set it"])

    # 1. Room-rent ratio (never for day-care)
    ratio = Decimal(1)
    if kind == "inpatient" and t.room_cap_per_day is not None:
        for ln in c.lines:
            if ln.category == "room":
                if ln.days <= 0:
                    return done("query", 0, ["Room line has no day count"])
                rate = ln.amount / ln.days
                if rate > t.room_cap_per_day:
                    ratio = min(ratio, t.room_cap_per_day / rate)

    # 2. Line by line
    total, lines = Decimal(0), []
    for ln in c.lines:
        allowed, why = ln.amount, "Payable"
        if ln.category == "non_payable":
            allowed, why = Decimal(0), "Non-payable item (clause 5.1)"
        elif kind == "inpatient" and ln.category == "room" and t.room_cap_per_day is not None:
            capped = t.room_cap_per_day * ln.days
            if ln.amount > capped:
                allowed, why = capped, "Room-rent cap"
        elif ratio < 1 and ln.proportionate:
            allowed, why = ln.amount * ratio, "Proportionate room-rent deduction"
        allowed = money(allowed)
        total += allowed
        lines.append((ln.description, money(ln.amount), allowed, why))

    # 3. Limits
    reasons = []
    if t.sub_limit is not None and total > t.sub_limit:
        total = t.sub_limit
        reasons.append(f"Sub-limit applied: {money(total)}")
    if total > t.sum_insured_available:
        total = max(t.sum_insured_available, Decimal(0))
        reasons.append(f"Limited to available sum insured: {money(total)}")

    # 4. Co-pay, after all other deductions
    pct = age_copay(t)
    if pct:
        reasons.append(f"Age co-pay {pct}%")
    if new and c.network is False:
        pct += NON_NETWORK_COPAY
        reasons.append(f"Non-network co-pay {NON_NETWORK_COPAY}%")
    if new and pct > COPAY_CAP:
        pct = COPAY_CAP
        reasons.append(f"Total co-pay capped at {COPAY_CAP}%")
    payable = money(total * (100 - pct) / 100)

    billed = money(sum(ln.amount for ln in c.lines))
    decision = "reject" if payable == 0 else "approve" if payable == billed else "partial"
    return done(decision, payable, reasons, lines)
