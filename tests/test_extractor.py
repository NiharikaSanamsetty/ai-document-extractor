"""
Tests for document classification, field extraction, money/date parsing,
line items, key terms, and empty/unknown handling.

Run with either:
    python -m tests.test_extractor     (no pytest needed)
    pytest                             (if pytest is installed)

Tests always use the local rule-based extractor: no API key, no network.
"""

import os
from pathlib import Path

os.environ.pop("OPENAI_API_KEY", None)  # tests must never call the network

from app.documents import load_document_text
from app.extractor import extract_local, parse_date, parse_money

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample"
INVOICE = (SAMPLE_DIR / "sample_invoice.txt").read_text(encoding="utf-8")
CONTRACT = (SAMPLE_DIR / "sample_contract.txt").read_text(encoding="utf-8")


def test_money_parsing() -> None:
    assert parse_money("$1,780.92") == (1780.92, "USD")
    assert parse_money("USD 2,500.00") == (2500.0, "USD")
    assert parse_money("€49.00") == (49.0, "EUR")
    assert parse_money("131.92") == (131.92, None)  # cents, no symbol
    assert parse_money("quantity 10") is None  # plain count is not money
    assert parse_money("in the year 2026") is None  # year is not money
    assert parse_money("") is None


def test_date_parsing_formats() -> None:
    assert parse_date("December 1, 2026") == "2026-12-01"
    assert parse_date("1 December 2026") == "2026-12-01"
    assert parse_date("2026-12-01") == "2026-12-01"
    assert parse_date("12/01/2026") == "2026-12-01"  # MM/DD/YYYY assumed
    assert parse_date("no date here") is None
    assert parse_date("February 30, 2026") is None  # invalid day rejected


def test_invoice_classification_and_fields() -> None:
    result = extract_local(INVOICE, filename="sample_invoice.txt")
    assert result["document_type"]["value"] == "invoice"
    fields = result["fields"]
    assert fields["invoice_number"]["value"] == "INV-2026-1042"
    assert fields["issue_date"]["value"] == "2026-12-01"
    assert fields["due_date"]["value"] == "2026-12-31"
    assert fields["vendor"]["value"] == "Brightpath Studio LLC"
    assert fields["bill_to"]["value"] == "Acme Retail Group"
    assert fields["currency"]["value"] == "USD"


def test_invoice_totals_and_cross_check() -> None:
    result = extract_local(INVOICE)
    fields = result["fields"]
    assert fields["subtotal"]["value"] == 1649.00
    assert fields["tax"]["value"] == 131.92
    assert fields["total_amount"]["value"] == 1780.92
    # subtotal + tax == total, so the cross-check boosts confidence
    # and produces no warning.
    assert fields["total_amount"]["confidence"] >= 0.98
    assert result["warnings"] == []


def test_invoice_line_items() -> None:
    result = extract_local(INVOICE)
    items = result["line_items"]
    assert len(items) == 3
    first = items[0]
    assert first["description"] == "Brand design services"
    assert first["quantity"] == 10
    assert first["unit_price"] == 120.00
    assert first["amount"] == 1200.00
    assert round(sum(i["amount"] for i in items), 2) == 1649.00


def test_every_field_has_evidence_and_confidence() -> None:
    for text in (INVOICE, CONTRACT):
        result = extract_local(text)
        assert result["fields"], "expected some fields"
        for name, item in result["fields"].items():
            assert 0 < item["confidence"] <= 1, name
            assert item["evidence"], f"{name} missing evidence"
        for item in result["line_items"]:
            assert item["evidence"]


def test_contract_classification_parties_and_dates() -> None:
    result = extract_local(CONTRACT, filename="sample_contract.txt")
    assert result["document_type"]["value"] == "contract"
    fields = result["fields"]
    assert fields["parties"]["value"] == [
        "Brightpath Studio LLC",
        "Acme Retail Group",
    ]
    assert fields["effective_date"]["value"] == "2027-01-01"
    assert fields["end_date"]["value"] == "2027-12-31"


def test_contract_key_terms() -> None:
    result = extract_local(CONTRACT)
    terms = {t["term"] for t in result["key_terms"]}
    assert "payment_terms" in terms
    assert "termination" in terms
    assert "confidentiality" in terms
    assert "governing_law" in terms
    for term in result["key_terms"]:
        assert term["evidence"]


def test_empty_and_tiny_text_refused() -> None:
    for text in ("", "   \n  ", "hi"):
        result = extract_local(text)
        assert result["document_type"]["value"] == "unknown"
        assert result["fields"] == {}
        assert result["warnings"], "empty input must warn, not invent fields"


def test_gibberish_invents_nothing() -> None:
    text = (
        "The quick brown fox jumps over the lazy dog. "
        "Pack my box with five dozen liquor jugs. "
        "How vexingly quick daft zebras jump!"
    )
    result = extract_local(text)
    assert result["document_type"]["value"] == "unknown"
    assert "total_amount" not in result["fields"]
    assert "invoice_number" not in result["fields"]
    assert result["warnings"]


def test_inconsistent_total_warns() -> None:
    text = INVOICE.replace("Total: $1,780.92", "Total: $9,999.99").replace(
        "Amount Due: $1,780.92", "Amount Due: $9,999.99"
    )
    result = extract_local(text)
    assert any("Cross-check" in w for w in result["warnings"])


def test_document_loader() -> None:
    assert "INV-2026-1042" in load_document_text("a.txt", INVOICE.encode())
    assert "Agreement" in load_document_text("a.md", CONTRACT.encode())
    try:
        load_document_text("a.docx", b"whatever")
    except ValueError:
        pass
    else:
        raise AssertionError("unsupported extension should raise ValueError")


def _run_all() -> None:
    tests = [
        (name, fn) for name, fn in sorted(globals().items())
        if name.startswith("test_") and callable(fn)
    ]
    for name, fn in tests:
        fn()
        print(f"PASS {name}")
    print(f"\nAll {len(tests)} tests passed.")


if __name__ == "__main__":
    _run_all()
