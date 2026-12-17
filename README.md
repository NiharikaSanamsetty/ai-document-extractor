# AI Document Extractor

A small, working **intelligent document processing** app: upload an invoice,
receipt, or contract (PDF, TXT, or Markdown) — or paste the text — and get
back **clean structured JSON**: document type, parties/company, dates,
invoice number, subtotal/tax/total, line items, and key terms.

Every extracted field comes with a **confidence score** and an **evidence
snippet** — the exact line of the document the value came from — so a human
can verify any value in seconds instead of trusting a black box.

It runs **with no API key at all**. Out of the box it uses explainable
rule-based extraction written in plain Python (labelled-field patterns,
money/date parsers, keyword scoring, arithmetic cross-checks). If you set an
`OPENAI_API_KEY`, it optionally upgrades to LLM structured extraction with a
strict JSON schema prompt.

> Demo instantly: start the app, click **Try sample invoice** or
> **Try sample contract**, and watch the fields, line items, and JSON appear.

## Screenshots

![AI Document Extractor home screen with upload, paste, and sample options](screenshots/01-home.png)

![Sample invoice extraction with fields, confidence scores, evidence, line items, and JSON](screenshots/02-invoice-extraction.png)

---

## What it does

- Upload PDF / TXT / MD documents, or paste document text directly
- Classifies the document as **invoice**, **receipt**, **contract**, or
  **unknown** (keyword scoring — and it says "unknown" rather than guessing)
- Extracts structured fields: vendor/company, bill-to, contract parties,
  invoice/receipt number, issue/due/effective/end dates (normalised to ISO
  `YYYY-MM-DD`), currency, subtotal, tax, total/amount due, and more
- Extracts **line items** (description, quantity, unit price, amount)
- Extracts **key terms** from contracts: payment terms, term & renewal,
  termination, confidentiality, liability, governing law, monthly fee
- Every field carries `value`, `confidence`, and `evidence`
- **Cross-checks the arithmetic**: if subtotal + tax ≠ total, or the line
  items don't sum to the subtotal, it warns instead of silently trusting
  the numbers; when the maths checks out, confidence goes up
- Clean single-page web UI with a field table, line-item table, key-terms
  table, pretty-printed JSON, and copy/download buttons
- Optional OpenAI mode (LLM structured extraction) when `OPENAI_API_KEY` is
  set, with automatic fallback to local rules if a call fails

## Stack (what the code actually uses)

| Piece | Technology |
|---|---|
| Backend API | Python 3.10+ with **FastAPI** + Uvicorn |
| PDF reading | **pypdf** (page-by-page text extraction) |
| Extraction (default) | **Rules + heuristics in plain Python** (`app/extractor.py`): labelled-field regexes, money/date parsers, keyword document-type scoring, line-item column patterns |
| Confidence | Heuristic score in [0, 1]: explicit labels score highest, inferred values lower, arithmetic cross-checks adjust it. Not a calibrated probability |
| Extraction (optional) | OpenAI chat model (`gpt-4o-mini` by default) with a JSON-schema prompt, via the standard library — no extra SDK needed |
| Frontend | Plain HTML/CSS/JavaScript, no build step |
| Tests | Plain-Python test script, also pytest-compatible |

**Not used yet (planned integrations):** LangChain, OCR for scanned-image
PDFs, a persistent database/history of extractions, user accounts/auth, and
cloud deployment. See [Future improvements](#future-improvements).

> **Honesty note on OpenAI mode:** it is implemented carefully (strict JSON
> prompt, evidence required per field, fallback to local rules on any error)
> but was **not live-tested** during development because no API key was used.
> The local rule-based mode is the tested default.

## How extraction works, step by step (simple version)

Think of it like a careful clerk with a highlighter: first work out what
kind of document it is, then look for labelled values, then double-check
the maths before handing you the form.

```mermaid
flowchart LR
    A[Upload / paste document<br/>PDF / TXT / MD / text] --> B[Read as text<br/>pypdf for PDFs]
    B --> C[Classify document type<br/>keyword scoring]
    C --> D[Extract labelled fields<br/>invoice no, dates, totals...]
    D --> E[Extract parties,<br/>line items, key terms]
    E --> F{Arithmetic<br/>cross-checks pass?}
    F -- No --> G[Warn the user<br/>show the mismatch]
    F -- Yes --> H[Structured JSON<br/>value + confidence + evidence]
    G --> H
```

1. **Document loading** (`app/documents.py`) — the file is read as text;
   PDFs are read page by page with pypdf and joined in reading order.
2. **Classification** (`classify` in `app/extractor.py`) — each document
   type has a keyword list ("bill to", "amount due" → invoice; "governing
   law", "hereby" → contract). The highest score wins; no score means
   `unknown`, never a guess.
3. **Labelled fields** — patterns like `Invoice Number:`, `Due Date:`,
   `Subtotal:`, `Tax (8%):`, `Total:` capture the value after the label.
   Money is parsed to a float with its currency; dates in several formats
   (`December 1, 2026`, `2026-12-01`, `12/01/2026`) are normalised to ISO.
4. **Parties** — contracts: the `between X ("Provider") and Y ("Client")`
   pattern. Invoices: `From:`/`Vendor:` and `Bill To:` labels, with the
   letterhead first line as a lower-confidence fallback.
5. **Line items** — rows split into columns by spacing/tabs; a row with a
   description, quantity, unit price, and amount becomes a line item.
   Header and total rows are excluded.
6. **Key terms** — lines mentioning payment terms (Net 30, late fees),
   termination, confidentiality, governing law, renewal, liability, etc.
   are surfaced with their full evidence line.
7. **Cross-checks** — subtotal + tax must equal the total, and line items
   must sum to the subtotal. A mismatch produces a warning; a match raises
   the total's confidence to 0.98.
8. **Refusal path** — empty/tiny input, or text with no recognisable
   structure, returns `unknown` with empty fields and a clear warning.
   Nothing is invented to fill gaps.

## Setup and run

You need Python 3.10 or newer. No API key is required.

### macOS / Linux

```bash
cd ai-document-extractor
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

### Windows (PowerShell)

```powershell
cd ai-document-extractor
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Then open **http://127.0.0.1:8000** in your browser and click
**Try sample invoice**.

### Optional: OpenAI mode

Copy `.env.example` to `.env` (or export the variables in your terminal) and
set your own key. Never commit a real key to git.

```bash
export OPENAI_API_KEY="your-key-here"   # macOS/Linux
uvicorn app.main:app --reload
```

The UI shows which mode is active (`local-rules` or `openai`). If an OpenAI
call fails, the app falls back to local rules and says so in the warnings.

## Sample documents

Both samples are fictional and included only so you can demo instantly.

**Sample invoice** (`sample/sample_invoice.txt`) — Brightpath Studio LLC
billing Acme Retail Group. Expected extraction:

- Type: `invoice`, invoice number `INV-2026-1042`
- Issue date `2026-12-01`, due date `2026-12-31`
- 3 line items summing to subtotal `1649.00`, tax `131.92`,
  total `1780.92` USD — cross-check passes, no warnings

**Sample contract** (`sample/sample_contract.txt`) — a services agreement
between the same fictional companies. Expected extraction:

- Type: `contract`, parties `Brightpath Studio LLC` and `Acme Retail Group`
- Effective date `2027-01-01`, end date `2027-12-31`
- Key terms: payment terms, monthly fee, term & renewal, termination,
  confidentiality, liability, governing law

## API

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/` | Web UI |
| `GET` | `/api/health` | Status, mode, available samples |
| `POST` | `/api/extract/file` | Upload a PDF/TXT/MD file (multipart form) → structured JSON |
| `POST` | `/api/extract/text` | `{"text": "..."}` → structured JSON |
| `POST` | `/api/sample/{name}` | Extract a built-in sample (`invoice` or `contract`) |

Example response shape (abridged):

```json
{
  "document_type": {"value": "invoice", "confidence": 0.97, "evidence": "INVOICE"},
  "mode": "local-rules",
  "fields": {
    "invoice_number": {"value": "INV-2026-1042", "confidence": 0.95,
                       "evidence": "Invoice Number: INV-2026-1042"},
    "total_amount": {"value": 1780.92, "confidence": 0.98,
                     "evidence": "Amount Due: $1,780.92"}
  },
  "line_items": [
    {"description": "Brand design services", "quantity": 10,
     "unit_price": 120.0, "amount": 1200.0, "confidence": 0.9,
     "evidence": "Brand design services 10 $120.00 $1,200.00"}
  ],
  "key_terms": [],
  "warnings": []
}
```

## Project structure

```
ai-document-extractor/
├── app/
│   ├── main.py        # FastAPI endpoints + serving the UI
│   ├── extractor.py   # classification, field/line-item/key-term extraction,
│   │                  # money & date parsers, cross-checks, optional OpenAI
│   └── documents.py   # PDF/TXT/MD loading
├── static/
│   └── index.html     # single-page UI (plain HTML/CSS/JS)
├── sample/
│   ├── sample_invoice.txt    # fictional invoice for instant demo
│   └── sample_contract.txt   # fictional contract for instant demo
├── tests/
│   └── test_extractor.py     # parsing, extraction, refusal tests
├── requirements.txt
├── .env.example       # optional OpenAI settings (no real key)
└── LINKEDIN.md        # LinkedIn project entry, post draft, interview Q&A
```

## Run the tests

```bash
python -m tests.test_extractor
# or, if pytest is installed:
pytest
```

Tests cover money/date parsing, invoice and contract classification, field
and total extraction, line items, key terms, evidence/confidence on every
field, the arithmetic cross-check warning, and empty/gibberish refusal.
They always use local mode, so they need no API key and no network.

## What I learned / interview talking points

- **Extraction is a trust problem, not just a parsing problem.** Returning
  a value alone forces the user to re-check the whole document. Returning
  value + confidence + evidence lets them verify in seconds and only review
  the low-confidence fields.
- **Rules first, LLM second.** Labelled fields ("Total:", "Due Date:") are
  extracted reliably and explainably with patterns. An LLM helps with messy
  layouts and unusual wording, so the code supports both behind one
  interface, with the LLM required to quote evidence too.
- **Validate with arithmetic.** Subtotal + tax = total and line-items-sum =
  subtotal are free consistency checks that catch OCR/layout mistakes.
  Failing loudly (a warning) beats returning a confident wrong number.
- **Normalise early.** Dates become ISO strings and money becomes floats
  with a currency code at extraction time, so downstream systems never have
  to re-parse "December 1, 2026" or "$1,780.92".
- **Know when to say unknown.** If the document doesn't look like an
  invoice/receipt/contract, the app returns `unknown` with empty fields
  instead of hallucinating structure that isn't there.
- **Evaluation ideas:** build a labelled set of sample documents with known
  field values, measure per-field precision/recall, and compare rule-based
  vs LLM extraction on the same set — including how often each one is
  confidently wrong.

## Future improvements

- **OCR** (e.g. Tesseract) so scanned-image PDFs and photos of receipts work
- **LangChain integration** for document loaders and structured-output
  chains (planned — not used in the current code)
- **Table-aware PDF extraction** for multi-column invoice layouts
- **More document types**: purchase orders, bank statements, resumes
- **Extraction history**: store results in a database with search
- **Human-in-the-loop review UI**: click a field, see it highlighted in the
  original document, correct it, and feed corrections back as eval data
- **Deployment**: containerise with Docker and deploy the FastAPI app

## Notes and limits

- Local rules work best on text-based documents with recognisable labels
  and column spacing. Heavily designed PDFs whose text extraction scrambles
  column order may extract fewer line items — the evidence snippets make
  this visible rather than silent.
- Slash dates like `12/01/2026` are assumed to be US format (MM/DD/YYYY).
- Confidence scores are heuristics about how a value was found, not
  calibrated probabilities.
- Scanned-image PDFs contain no text layer and need OCR (planned).
- The sample invoice and contract are fictional and included for
  demonstration only.
