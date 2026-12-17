"""
Structured extraction from business documents (invoices, receipts, contracts).

Default mode is honest, explainable, and needs no API key: plain-Python
rules and heuristics (labelled-field regexes, money/date parsers, keyword
scoring for document type, line-item patterns, and cross-checks such as
subtotal + tax == total). Every extracted field carries:

  - value:      the structured value (numbers as floats, dates as ISO strings)
  - confidence: a heuristic score in [0, 1] — explicit labels score highest,
                inferred values score lower. It is NOT a calibrated
                probability; it just tells the user how the value was found.
  - evidence:   the exact line of the document the value came from, so a
                human can verify it in seconds.

If OPENAI_API_KEY is set in the environment, extraction optionally upgrades
to an LLM with a strict JSON schema prompt (see _extract_with_openai). That
mode is implemented but was NOT live-tested during development (no key was
used); any failure falls back to the local rules so the app never breaks.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from datetime import datetime

# --------------------------------------------------------------------------
# Small parsers: money and dates
# --------------------------------------------------------------------------

CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR"}
CURRENCY_CODES = ("USD", "EUR", "GBP", "INR", "CAD", "AUD")

MONEY_RE = re.compile(
    r"(?P<symbol>[$€£₹])?\s*"
    r"(?P<code>USD|EUR|GBP|INR|CAD|AUD)?\s*"
    r"(?P<amount>\d{1,3}(?:,\d{3})*(?:\.\d{2})|\d+(?:\.\d{2})?)"
    r"\s*(?P<code_after>USD|EUR|GBP|INR|CAD|AUD)?",
    re.IGNORECASE,
)


def parse_money(text: str) -> tuple[float, str | None] | None:
    """Parse the first money amount in `text` -> (value, currency or None)."""
    if not text:
        return None
    match = MONEY_RE.search(text.replace("−", "-"))
    if not match or not match.group("amount"):
        return None
    # Require a currency marker or decimal cents, so plain counts/quantities
    # and years are not mistaken for money.
    has_marker = bool(
        match.group("symbol") or match.group("code") or match.group("code_after")
    )
    has_cents = "." in match.group("amount")
    if not (has_marker or has_cents):
        return None
    try:
        value = float(match.group("amount").replace(",", ""))
    except ValueError:
        return None
    currency = None
    if match.group("symbol"):
        currency = CURRENCY_SYMBOLS[match.group("symbol")]
    elif match.group("code"):
        currency = match.group("code").upper()
    elif match.group("code_after"):
        currency = match.group("code_after").upper()
    return value, currency


MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

DATE_PATTERNS = [
    # 2026-12-01
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    # December 1, 2026 / Dec 1 2026
    (
        re.compile(
            r"\b(January|February|March|April|May|June|July|August|September|"
            r"October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|"
            r"Oct|Nov|Dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
            re.IGNORECASE,
        ),
        "mdy_name",
    ),
    # 1 December 2026
    (
        re.compile(
            r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
            r"(January|February|March|April|May|June|July|August|September|"
            r"October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|"
            r"Oct|Nov|Dec)\.?\s+(\d{4})\b",
            re.IGNORECASE,
        ),
        "dmy_name",
    ),
    # 12/01/2026 — assumed MM/DD/YYYY (US format); noted in the README.
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy_slash"),
]


def parse_date(text: str) -> str | None:
    """Parse the first date in `text` and return it as ISO YYYY-MM-DD."""
    if not text:
        return None
    for pattern, kind in DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        try:
            if kind == "ymd":
                year, month, day = (int(g) for g in match.groups())
            elif kind == "mdy_name":
                month = MONTHS[match.group(1).lower().rstrip(".")[:3]]
                day, year = int(match.group(2)), int(match.group(3))
            elif kind == "dmy_name":
                day = int(match.group(1))
                month = MONTHS[match.group(2).lower().rstrip(".")[:3]]
                year = int(match.group(3))
            else:  # mdy_slash
                month, day, year = (int(g) for g in match.groups())
            return datetime(year, month, day).date().isoformat()
        except (ValueError, KeyError):
            continue
    return None


# --------------------------------------------------------------------------
# Field helpers
# --------------------------------------------------------------------------


def field(value, confidence: float, evidence: str) -> dict:
    return {
        "value": value,
        "confidence": round(confidence, 2),
        "evidence": " ".join((evidence or "").split())[:200],
    }


def clean_lines(text: str) -> list[str]:
    return [line.strip() for line in text.replace("\r\n", "\n").split("\n")]


# --------------------------------------------------------------------------
# Document-type classification (keyword scoring — simple and explainable)
# --------------------------------------------------------------------------

TYPE_KEYWORDS = {
    "invoice": [
        "invoice", "bill to", "invoice number", "invoice no", "amount due",
        "subtotal", "due date", "payment terms", "remit to",
    ],
    "receipt": [
        "receipt", "thank you for your purchase", "cashier", "change due",
        "payment method", "card ending", "items purchased",
    ],
    "contract": [
        "agreement", "contract", "hereby", "the parties", "whereas",
        "governing law", "termination", "confidentiality", "effective date",
        "in witness whereof",
    ],
}


def classify(lines: list[str]) -> dict:
    text = "\n".join(lines).lower()
    scores: dict[str, int] = {}
    evidence: dict[str, str] = {}
    for doc_type, keywords in TYPE_KEYWORDS.items():
        score = 0
        for keyword in keywords:
            if keyword in text:
                score += 2 if keyword == doc_type else 1
                if doc_type not in evidence:
                    for line in lines:
                        if keyword in line.lower():
                            evidence[doc_type] = line
                            break
        scores[doc_type] = score
    best = max(scores, key=lambda k: scores[k])
    if scores[best] == 0:
        return field("unknown", 0.3, lines[0] if lines else "")
    # Confidence grows with the winning margin; capped, it is a heuristic.
    total = sum(scores.values()) or 1
    confidence = min(0.97, 0.55 + 0.42 * (scores[best] / total))
    return field(best, confidence, evidence.get(best, ""))


# --------------------------------------------------------------------------
# Labelled-field extraction
# --------------------------------------------------------------------------

LABEL_PATTERNS: dict[str, list[str]] = {
    "invoice_number": [
        r"invoice\s*(?:number|no\.?|#)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
        r"receipt\s*(?:number|no\.?|#)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
        r"order\s*(?:number|no\.?|#)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9\-/]*)",
    ],
    "issue_date": [
        r"(?:invoice\s*date|issue\s*date|date\s*issued|issued\s*on|date)\s*[:\-]\s*(.+)",
    ],
    "due_date": [
        r"(?:due\s*date|payment\s*due|pay\s*by)\s*[:\-]\s*(.+)",
    ],
    "effective_date": [
        r"effective\s*(?:date|as\s+of)\s*[:\-]?\s*(.+)",
    ],
    "end_date": [
        r"(?:end\s*date|expir(?:y|ation)\s*date|expires\s*on|through)\s*[:\-]\s*(.+)",
    ],
}

MONEY_LABELS: dict[str, list[str]] = {
    "subtotal": [r"sub\s*-?\s*total"],
    "tax": [r"(?:sales\s*)?tax(?:\s*\([^)]*\))?", r"vat(?:\s*\([^)]*\))?", r"gst"],
    "total_amount": [
        r"grand\s*total", r"total\s*(?:amount|due|payable)?",
        r"amount\s*due", r"balance\s*due", r"amount\s*payable",
    ],
    "amount_paid": [r"amount\s*paid", r"paid", r"payment\s*received"],
    "discount": [r"discount"],
    "shipping": [r"shipping(?:\s*&\s*handling)?", r"delivery\s*fee"],
}


def extract_labelled(lines: list[str]) -> dict:
    fields: dict[str, dict] = {}
    for name, patterns in LABEL_PATTERNS.items():
        for line in lines:
            if name in fields:
                break
            # "Effective Date:" / "Due Date:" / "End Date:" are their own
            # fields — don't also report them as the generic issue date.
            if name == "issue_date" and re.match(
                r"\s*(effective|due|end|expiry|expiration)\b", line, re.IGNORECASE
            ):
                continue
            for pattern in patterns:
                match = re.search(pattern, line, re.IGNORECASE)
                if not match:
                    continue
                raw = match.group(1).strip(" .")
                if name.endswith("_date"):
                    iso = parse_date(raw) or parse_date(line)
                    if iso:
                        fields[name] = field(iso, 0.95, line)
                elif raw:
                    fields[name] = field(raw, 0.95, line)
                break
    return fields


def extract_money_fields(lines: list[str]) -> tuple[dict, str | None]:
    """Totals etc. Later matches win for totals (the final total is last)."""
    fields: dict[str, dict] = {}
    currency: str | None = None
    for line in lines:
        lower = line.lower()
        # Skip line-item rows: they contain quantities/multiple amounts and
        # are handled separately.
        for name, labels in MONEY_LABELS.items():
            for label in labels:
                if not re.search(rf"\b{label}(?![a-z])\s*[:\-]?\s*", lower):
                    continue
                # Amount should come after the label on the same line.
                label_match = re.search(rf"\b{label}(?![a-z])", lower)
                tail = line[label_match.end():] if label_match else line
                parsed = parse_money(tail)
                if not parsed:
                    continue
                value, cur = parsed
                currency = currency or cur
                # "total" must not swallow subtotal lines.
                if name == "total_amount" and "subtotal" in lower.replace(" ", ""):
                    continue
                fields[name] = field(value, 0.95, line)
                break
    return fields, currency


# --------------------------------------------------------------------------
# Parties / company
# --------------------------------------------------------------------------

COMPANY_HINT = re.compile(
    r"\b(LLC|Inc\.?|Corp\.?|Ltd\.?|Company|Studio|Labs|Group|Partners|"
    r"Solutions|Services|Technologies|Consulting)\b"
)


def extract_parties(lines: list[str], doc_type: str) -> dict:
    fields: dict[str, dict] = {}
    text = "\n".join(lines)

    # Contract style: between X ("Provider") and Y ("Client")
    between = re.search(
        r"between\s+(.+?)\s+and\s+(.+?)(?:\.|\n|;|,?\s+collectively)",
        text, re.IGNORECASE | re.DOTALL,
    )
    parties: list[dict] = []
    if between:
        for raw in (between.group(1), between.group(2)):
            name = " ".join(raw.split()).strip(" ,")
            # Drop trailing defined-term quotes for the display name but
            # keep them in evidence.
            display = re.sub(r'\s*\("[^"]+"\)\s*$', "", name)
            if 2 < len(display) < 90:
                parties.append(field(display, 0.9, name))
    if parties:
        fields["parties"] = field(
            [p["value"] for p in parties], 0.9,
            "; ".join(p["evidence"] for p in parties),
        )
        return fields

    # Invoice/receipt style: explicit From/Vendor and Bill To labels.
    for i, line in enumerate(lines):
        lower = line.lower()
        for name, labels in (
            ("vendor", ("from:", "vendor:", "seller:", "issued by:")),
            ("bill_to", ("bill to:", "billed to:", "customer:", "client:")),
        ):
            if name in fields:
                continue
            for label in labels:
                if lower.startswith(label):
                    value = line[len(label):].strip()
                    evidence = line
                    if not value:  # value on the next non-empty line
                        for nxt in lines[i + 1:]:
                            if nxt:
                                value, evidence = nxt, f"{line} {nxt}"
                                break
                    if value:
                        fields[name] = field(value, 0.92, evidence)
                    break

    # Fallback: first line that looks like a company name (typical invoice
    # letterhead). Lower confidence because it is inferred, not labelled.
    if "vendor" not in fields and doc_type in ("invoice", "receipt"):
        for line in lines[:6]:
            if line and line.lower() not in ("invoice", "receipt", "tax invoice"):
                if COMPANY_HINT.search(line) or len(line.split()) <= 5:
                    fields["vendor"] = field(line, 0.65, line)
                    break
    return fields


# --------------------------------------------------------------------------
# Line items
# --------------------------------------------------------------------------

# "Brand design services    10    $120.00    $1,200.00"
# Rows starting with these words are headers/totals, not line items.
# (Descriptions that merely contain these words later in the line are fine
# because the check is anchored at the start of the line.)
SKIP_ITEM_PREFIXES = (
    "subtotal", "sub total", "total", "grand total", "tax", "vat", "gst",
    "amount due", "amount paid", "balance", "discount", "shipping",
    "description", "invoice", "due date", "payment terms",
)


def extract_line_items(lines: list[str]) -> list[dict]:
    items: list[dict] = []
    for line in lines:
        lower = line.lower().strip()
        if not lower or lower.startswith(SKIP_ITEM_PREFIXES):
            continue
        # Split on runs of 2+ spaces or tabs (typical invoice columns).
        parts = [p.strip() for p in re.split(r"\s{2,}|\t", line) if p.strip()]
        if len(parts) < 2:
            continue
        money_parts = [(i, parse_money(p)) for i, p in enumerate(parts)]
        money_parts = [(i, m) for i, m in money_parts if m]
        if not money_parts:
            continue
        description = parts[0]
        if parse_money(description) or len(description) < 3:
            continue
        amount = money_parts[-1][1][0]
        unit_price = money_parts[-2][1][0] if len(money_parts) >= 2 else None
        quantity = None
        for part in parts[1:-1] if len(parts) > 2 else []:
            if re.fullmatch(r"\d+(?:\.\d+)?", part):
                quantity = float(part)
                if quantity == int(quantity):
                    quantity = int(quantity)
                break
        confidence = 0.9 if (quantity is not None and unit_price is not None) else 0.7
        items.append({
            "description": description,
            "quantity": quantity,
            "unit_price": unit_price,
            "amount": amount,
            "confidence": confidence,
            "evidence": " ".join(line.split())[:200],
        })
    return items


# --------------------------------------------------------------------------
# Key terms (contracts and payment terms)
# --------------------------------------------------------------------------

KEY_TERM_KEYWORDS = {
    "payment_terms": ["net 15", "net 30", "net 45", "net 60", "payment terms",
                      "payable within", "late fee", "late payment"],
    "term_and_renewal": ["term of this", "initial term", "renew", "auto-renew",
                         "automatically renew"],
    "termination": ["terminat", "written notice"],
    "confidentiality": ["confidential"],
    "governing_law": ["governing law", "governed by", "laws of the state"],
    "liability": ["liability", "liable", "indemnif"],
    "warranty": ["warrant"],
    "monthly_fee": ["monthly fee", "per month", "monthly retainer"],
}


def extract_key_terms(lines: list[str]) -> list[dict]:
    terms: list[dict] = []
    seen: set[str] = set()
    for line in lines:
        lower = line.lower()
        for name, keywords in KEY_TERM_KEYWORDS.items():
            if name in seen:
                continue
            if any(k in lower for k in keywords) and len(line) > 15:
                terms.append({
                    "term": name,
                    "evidence": " ".join(line.split())[:240],
                    "confidence": 0.85,
                })
                seen.add(name)
    return terms


def extract_all_dates(lines: list[str]) -> list[dict]:
    dates: list[dict] = []
    seen: set[str] = set()
    for line in lines:
        iso = parse_date(line)
        if iso and iso not in seen:
            dates.append({"value": iso, "evidence": " ".join(line.split())[:200]})
            seen.add(iso)
    return dates


def extract_all_amounts(lines: list[str]) -> list[dict]:
    amounts: list[dict] = []
    for line in lines:
        for match in MONEY_RE.finditer(line):
            parsed = parse_money(match.group(0))
            if parsed:
                amounts.append({
                    "value": parsed[0],
                    "currency": parsed[1],
                    "evidence": " ".join(line.split())[:200],
                })
    return amounts


# --------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------


def extract_local(text: str, filename: str = "") -> dict:
    """Rule-based extraction. Always available, no API key needed."""
    lines = [line for line in clean_lines(text)]
    non_empty = [line for line in lines if line]
    warnings: list[str] = []

    if len(text.strip()) < 20:
        return {
            "document_type": field("unknown", 0.3, ""),
            "filename": filename,
            "mode": "local-rules",
            "fields": {},
            "line_items": [],
            "key_terms": [],
            "dates_found": [],
            "amounts_found": [],
            "warnings": [
                "Not enough readable text to extract anything. "
                "Please upload a clearer document or paste more text."
            ],
        }

    doc_type = classify(non_empty)
    fields: dict[str, dict] = {}
    fields.update(extract_labelled(non_empty))
    money_fields, currency = extract_money_fields(non_empty)
    fields.update(money_fields)
    fields.update(extract_parties(non_empty, doc_type["value"]))
    if currency:
        fields["currency"] = field(currency, 0.9, "Detected from currency symbols/codes")
    line_items = extract_line_items(non_empty)
    key_terms = extract_key_terms(non_empty)

    # --- Cross-checks: arithmetic consistency raises/lowers trust ---------
    def val(name):
        item = fields.get(name)
        return item["value"] if item else None

    subtotal, tax, total = val("subtotal"), val("tax"), val("total_amount")
    if subtotal is not None and total is not None:
        expected = subtotal + (tax or 0)
        if abs(expected - total) < 0.02:
            fields["total_amount"]["confidence"] = 0.98
        else:
            warnings.append(
                f"Cross-check: subtotal ({subtotal}) + tax ({tax or 0}) = "
                f"{expected:.2f}, which does not match the extracted total "
                f"({total}). Please verify against the document."
            )
    if line_items and subtotal is not None:
        items_sum = round(sum(i["amount"] for i in line_items), 2)
        if abs(items_sum - subtotal) >= 0.02:
            warnings.append(
                f"Cross-check: line items sum to {items_sum:.2f}, which does "
                f"not match the extracted subtotal ({subtotal})."
            )

    if doc_type["value"] == "unknown" and not fields:
        warnings.append(
            "No structured fields found. This does not look like an invoice, "
            "receipt, or contract the local rules recognise — nothing was "
            "invented to fill the gaps."
        )

    return {
        "document_type": doc_type,
        "filename": filename,
        "mode": "local-rules",
        "fields": fields,
        "line_items": line_items,
        "key_terms": key_terms,
        "dates_found": extract_all_dates(non_empty),
        "amounts_found": extract_all_amounts(non_empty),
        "warnings": warnings,
    }


# --------------------------------------------------------------------------
# Optional OpenAI mode (implemented, NOT live-tested — no key was used)
# --------------------------------------------------------------------------

OPENAI_PROMPT = """You extract structured data from a business document.
Return ONLY a JSON object with this shape:
{
  "document_type": "invoice" | "receipt" | "contract" | "unknown",
  "fields": {
    "<field_name>": {"value": <value>, "confidence": <0..1>,
                     "evidence": "<exact snippet from the document>"}
  },
  "line_items": [{"description": str, "quantity": number|null,
                  "unit_price": number|null, "amount": number,
                  "confidence": <0..1>, "evidence": "<exact line>"}],
  "key_terms": [{"term": str, "evidence": "<exact snippet>",
                 "confidence": <0..1>}]
}
Rules: use only information present in the document; never invent values;
dates as YYYY-MM-DD; amounts as numbers; every field needs evidence copied
from the document. Omit fields that are not present.

Document:
---
{text}
---"""


def _extract_with_openai(text: str, filename: str) -> dict:
    """LLM structured extraction. Untested live; caller falls back on error."""
    api_key = os.environ["OPENAI_API_KEY"]
    model = os.environ.get("OPENAI_CHAT_MODEL", "gpt-4o-mini")
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a precise document extraction engine."},
            {"role": "user", "content": OPENAI_PROMPT.replace("{text}", text[:12000])},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
    }).encode("utf-8")
    request = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(response.read().decode("utf-8"))
    parsed = json.loads(data["choices"][0]["message"]["content"])
    return {
        "document_type": field(parsed.get("document_type", "unknown"), 0.9, ""),
        "filename": filename,
        "mode": "openai",
        "fields": parsed.get("fields", {}),
        "line_items": parsed.get("line_items", []),
        "key_terms": parsed.get("key_terms", []),
        "dates_found": [],
        "amounts_found": [],
        "warnings": [],
    }


def current_mode() -> str:
    return "openai" if os.environ.get("OPENAI_API_KEY") else "local-rules"


def extract(text: str, filename: str = "") -> dict:
    """Extract with OpenAI if a key is configured, else local rules.

    Any OpenAI failure falls back to the local extractor and says so in
    the warnings, so the app keeps working without a key or network.
    """
    if os.environ.get("OPENAI_API_KEY"):
        try:
            return _extract_with_openai(text, filename)
        except Exception as error:  # network, auth, malformed JSON, ...
            result = extract_local(text, filename)
            result["warnings"].append(
                f"OpenAI extraction failed ({type(error).__name__}); "
                "showing local rule-based results instead."
            )
            return result
    return extract_local(text, filename)
