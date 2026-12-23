# AmendTrace

**The contract as it reads today, with proof.**

AmendTrace applies a chain of legal amendments to an original agreement and shows the current text of any section, with the exact amendment behind every change. It is an API plus a Word add-in, built on public SEC filings.

> **Status: not built yet.** This README is the build plan. Start at [Build order](#build-order) and tick steps off as they pass.

## The problem

Large agreements are changed by separate amendment documents. To know what the contract says now, someone has to apply every amendment by hand.

An illustrative example:

| | Text of Section 2.01(b) |
|---|---|
| Original agreement | "...shall not exceed **$50,000,000**..." |
| Amendment No. 1 | "Section 2.01(b) is hereby amended by replacing $50,000,000 with $75,000,000." |
| What AmendTrace shows | "...shall not exceed **$75,000,000**...", linked to the sentence in Amendment No. 1 |

A lawyer clicks a section in Word and sees its current text, its text on any past date, and which amendment changed which words.

## Three rules that shape everything

1. **Never guess.** An instruction that can't be applied with certainty goes to a review queue with a reason code.
2. **The LLM proposes, code decides.** Every proposed edit needs a word-for-word source quote and must pass the validator. The model never writes contract text; new text is copied from the amendment.
3. **Same input, same output.** The apply engine is a pure function with no network or database access.

## How it works

```mermaid
flowchart TD
    SEC[SEC EDGAR] --> C[Filing collector]
    C -->|original| P[Section tree parser]
    C -->|amendments| G[Lark grammar]
    G -->|parsed| V[Validator]
    G -->|not parsed| L[LLM fallback]
    L --> V
    V -->|accepted| A[Apply engine]
    V -->|uncertain| R[Review queue]
    R -->|accepted or corrected| A
    P -->|version 0| A
    A --> DB[(PostgreSQL)]
    DB --> API[FastAPI]
    API --> W[Word add-in]
```

| Component | Job |
|---|---|
| **Filing collector** | Finds and downloads the agreement and its amendments. Saves files by SHA-256, so a rerun adds nothing. |
| **Section tree parser** | Turns HTML into article > section > clause > subclause > paragraph, with paths like `2.01/b/ii`. Uses numbering first, indentation as a tie-breaker, and records source positions. |
| **Instruction extractor** | Turns amending sentences into typed operations. The grammar runs first; only what it rejects goes to the LLM, which must return the same schema. |
| **Validator** | Accepts an operation only if the target exists, the old text appears exactly once in it, and the source quote is in the amendment. |
| **Apply engine** | `apply(tree, operations) -> tree, applied, failed`. Copies only changed nodes, so old versions stay readable. |
| **API and add-in** | Serves section text by date, with its change history and any uncertainty flag. |

**Operations:** `REPLACE_TEXT`, `REPLACE_NODE`, `INSERT_AFTER`, `DELETE_NODE`, `ADD_DEFINITION`

**Review reasons:** `TARGET_MISSING`, `TEXT_NOT_UNIQUE`, `QUOTE_MISMATCH`, `UNSUPPORTED`

If any operation in an amendment is unresolved, the sections it may touch are marked `uncertain`.

## Tech stack

| Tool | Why |
|---|---|
| Python 3.12, FastAPI | Strong text tools; one language for parsing, engine and API |
| lxml, Beautiful Soup | Read messy SEC HTML while keeping paragraph boundaries |
| Lark | Predictable, testable grammar for common amendment phrases |
| LLM API with JSON schema output | Handles phrasing the grammar misses; sits behind one interface so tests can replay saved responses |
| PostgreSQL 16 | Documents, operations, versions and full-text search in one place |
| TypeScript, React, Office.js | Side panel inside Word, plus the review screen |
| Docker Compose, Pytest, Hypothesis, Playwright, GitHub Actions | One-command startup; tests and evaluation on every push |

## Start here

### Scope

| | First version (about 2 weeks part time) | Full version (about 5-6 weeks part time) |
|---|---|---|
| Documents | One agreement, three amendments | Any registered agreement |
| Operations | Replace text, replace section | All five |
| Interface | Plain web page | Word add-in and review screen |

Build the first version end to end before widening it.

### You will need

- Python 3.12, Node.js (current LTS) and Docker
- An LLM API key, from step 5
- A copy of Word that can load add-ins for testing, from step 8

### Configuration

Keep these in a local `.env` that is **never committed**. Commit a `.env.example` with blank values instead.

| Variable | Purpose | Needed from |
|---|---|---|
| `SEC_USER_AGENT` | Contact string the SEC requires on every request | Step 1 |
| `LLM_API_KEY` | LLM fallback | Step 5 |
| `DATABASE_URL` | PostgreSQL connection | Step 6 |

### Suggested layout

```text
AmendTrace/
├── backend/
│   ├── amendtrace/
│   │   ├── collector/    # SEC downloads, hash storage
│   │   ├── parser/       # HTML to section tree
│   │   ├── extractor/    # Lark grammar, LLM fallback
│   │   ├── validator/    # accept, or review with a reason
│   │   ├── engine/       # pure apply function
│   │   ├── storage/      # PostgreSQL schema and queries
│   │   └── api/          # FastAPI routes
│   └── tests/fixtures/   # filings that broke the parser, saved LLM replies
├── web/                  # review screen
├── addin/                # Word side panel
├── eval/                 # hand-labeled cases, scoring script
├── data/                 # downloaded filings (gitignored)
└── docker-compose.yml
```

## Build order

Don't start a step until the one before it passes its check.

- [ ] **1. Collect one chain.** Download one agreement and at least three amendments.
  *Done when:* a second run downloads nothing new.
- [ ] **2. Parse the tree.** Write a command that prints the section tree.
  *Done when:* 20 hand-picked sections match the source.
- [ ] **3. Build the apply engine.** Write operations by hand in JSON and apply them.
  *Done when:* the output matches a version you edited yourself.
- [ ] **4. Add the grammar.** Cover replace, insert and delete phrases.
  *Done when:* a command prints accepted operations and lists every sentence it couldn't parse.
- [ ] **5. Add the LLM fallback and validator.** Send only unparsed sentences.
  *Done when:* a fake quote is rejected with `QUOTE_MISMATCH`.
- [ ] **6. Add storage and the API.** Save versions and serve text by date.
  *Done when:* a section returns different text before and after an amendment date.
- [ ] **7. Add the review screen.** Show the source quote beside the proposed edit.
  *Done when:* correcting one item rebuilds all later versions.
- [ ] **8. Add the Word panel.** Load it using Microsoft's current add-in guide.
  *Done when:* selecting a section shows its current text and source.
- [ ] **9. Run the evaluation in CI.** Score grammar only, LLM only, and both.
  *Done when:* a change that lowers the score fails the build.

**Label evaluation cases before step 4**, split them into dev and test, and don't look at the test split while writing rules or prompts.

**For the first version:** do steps 1-6 with the two replace operations, then add a plain page that calls the API.

### SEC access rules

- Filing index: `https://data.sec.gov/submissions/CIK##########.json`, with the company number (CIK) padded to 10 digits
- Stay under 10 requests per second
- Send the `User-Agent` header on every request

## Data model

| Table | Key columns | Notes |
|---|---|---|
| `source_document` | `agreement_id`, `kind`, `sequence_no`, `effective_date`, `sec_url`, `sha256`, `raw_path` | `sha256` unique; `(agreement_id, sequence_no)` unique because order decides the result |
| `section_node_version` | `agreement_id`, `node_path`, `heading`, `body`, `parent_path`, `valid_from`, `valid_to`, `created_by_op_id` | `valid_to` null means current; only changed nodes get new rows; index on `(agreement_id, node_path, valid_from)` |
| `amend_operation` | `source_document_id`, `ordinal`, `op_type`, `target_path`, `old_text`, `new_text`, `source_quote`, `source_start`, `source_end`, `extractor`, `status` | `(source_document_id, ordinal)` unique; status is accepted, review or rejected |
| `review_item` | `operation_id`, `reason_code`, `decision`, `corrected_operation`, `reviewer`, `decided_at` | Decisions are inserted, never edited |
| `eval_case` | `amendment_sha256`, `instruction_text`, `expected_operation`, `split` | Labeled by hand; split is dev or test |

### Settle before writing the schema

The tables above don't yet cover everything the design needs:

- [ ] **Permanent node id.** Renumbering needs a stable `node_id` on `section_node_version`, with the path treated as a value that changes.
- [ ] **Version pointer.** Rebuilds swap a "current version" pointer, so agreements and their versions need tables.
- [ ] **Decision history.** Insert-only decisions fit better in a `review_decision` table, separate from `review_item`.
- [ ] **Uncertainty.** Decide whether `uncertain` is stored or computed from open review items.
- [ ] **Jobs.** `POST /agreements` returns a `job_id`, which needs a table and a way to check status.
- [ ] **"Each place it appears".** `REPLACE_TEXT` needs a flag that allows several matches.
- [ ] **Text not found.** Zero matches and several matches are different problems. Consider adding `TEXT_NOT_FOUND`.

## API

| Endpoint | Returns | Errors |
|---|---|---|
| `POST /agreements` | `202` with `agreement_id`, `job_id` | `400` non-SEC URL, `409` already registered |
| `GET /agreements/{id}/sections/{path}?as_of=YYYY-MM-DD` | Path, heading, body, date, `uncertain`, list of changes | `404` section didn't exist then, `422` bad date |
| `GET /agreements/{id}/diff?from=DATE&to=DATE` | Added, removed and changed sections with word-level differences | `422` if `from` is after `to` |
| `POST /review-items/{id}/decision` | New version number | `409` already decided, `422` correction fails validation |

Example section response (illustrative):

```json
{
  "path": "2.01/b",
  "heading": "Commitments",
  "body": "...shall not exceed $75,000,000...",
  "as_of": "2024-06-30",
  "uncertain": false,
  "changes": [
    {
      "operation_id": 17,
      "amendment_number": 1,
      "source_quote": "Section 2.01(b) is hereby amended by replacing $50,000,000 with $75,000,000."
    }
  ]
}
```

## Hard parts

| Problem | Approach |
|---|---|
| The same words appear many times | Search only the named section and require exactly one match, unless the instruction says each place it appears. More goes to review, which beats a wrong contract. |
| Made-up LLM edits | Compare the quote with the amendment after normalizing spaces and quote marks, then check the target and old text in code. |
| Renumbering: deleting (c) turns (d) into (c) | Give nodes permanent ids. Resolve labels against the version in force just before each amendment. |
| A late correction to an early amendment | Rebuild from version 0 in one transaction, then swap the pointer. Slower than patching, but much easier to prove correct. |
| Messy HTML: split words, layout tables | Build a normalized text layer that maps back to source positions. Save every file that breaks the parser as a fixture. |

## Testing

- **Unit:** every operation type, including missing targets and repeated text
- **Property (Hypothesis):** no operations means no changes; untouched sections stay identical
- **Real-world:** compare with a filed amended and restated agreement where one exists. Review differences by hand, since restatements can add new changes.
- **LLM:** saved responses in CI, live calls run separately
- **Browser (Playwright):** the review screen, including two reviewers deciding the same item

## Results

To be filled in from real runs on the unseen test split.

| Metric | Grammar only | LLM only | Both |
|---|---|---|---|
| Precision (correct accepted / all accepted) | - | - | - |
| Recall (correct accepted / all labeled) | - | - | - |
| Review rate | - | - | - |

Also track review rate by reason code, LLM cost and time per amendment, and p95 section lookup time (measured with Locust).

## Not legal advice

AmendTrace is a portfolio project that uses public filings. Check its output against the source documents before relying on it.
