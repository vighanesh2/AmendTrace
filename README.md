# AmendTrace

**The contract as it reads today, with proof.**

AmendTrace applies a chain of legal amendments to an original agreement and shows the current text of any section, with the exact amendment behind every change. It is an API plus a Word add-in, built on public SEC filings.

> **Status: early build.** Steps 1-4 are done: AmendTrace downloads a real agreement, reads its amendments and applies them. The grammar is careful but narrow; next is the LLM fallback for wording it doesn't know. See [Build order](#build-order).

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
| **Validator** | Accepts an operation only if the target exists, the old text appears exactly once in it (or the instruction says each place it appears), and the source quote is in the amendment. |
| **Apply engine** | `apply(tree, operations) -> tree, applied, failed`. Copies only changed nodes, so old versions stay readable. |
| **API and add-in** | Serves section text by date, with its change history and any uncertainty flag. |

**Operations:** `REPLACE_TEXT`, `INSERT_TEXT`, `REPLACE_NODE`, `INSERT_AFTER`, `ADD_DEFINITION`, `DELETE_NODE`

**Review reasons:** `TARGET_MISSING`, `TEXT_NOT_FOUND`, `TEXT_NOT_UNIQUE`, `ALREADY_EXISTS`, `INVALID_TEXT`, `QUOTE_MISMATCH`, `UNSUPPORTED`

If any operation in an amendment is unresolved, the sections it may touch are marked `uncertain`.

## Tech stack

| Tool | Why |
|---|---|
| Python 3.12, FastAPI | Strong text tools; one language for parsing, engine and API |
| Python's built-in `HTMLParser` | Gives the exact source position of every character, which lxml and Beautiful Soup don't |
| Lark | Predictable, testable grammar for common amendment phrases |
| LLM API with JSON schema output | Handles phrasing the grammar misses; sits behind one interface so tests can replay saved responses |
| PostgreSQL 16 | Documents, operations, versions and full-text search in one place |
| TypeScript, React, Office.js | Side panel inside Word, plus the review screen |
| Docker Compose, Pytest, Hypothesis, Playwright, GitHub Actions | One-command startup; tests and evaluation on every push |

## Start here

### Scope

| | First version | Full version |
|---|---|---|
| Documents | One agreement, three amendments | Any registered agreement |
| Operations | All except delete | All six |
| Interface | Plain React page | Word add-in and review screen |
| Evaluation | Small hand-labeled set, scored by one command | Larger set, enforced in CI |

Build the first version end to end before widening it. The evaluation is in the first version on purpose: measured accuracy is the main claim of this project. Write the section view as a shared React component, so the Word panel reuses it.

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

### Run what exists

Install [uv](https://docs.astral.sh/uv/), copy `.env.example` to `.env`, and fill in `SEC_USER_AGENT`. Then, from `backend/`:

```sh
uv sync
uv run pytest
uv run amendtrace filings 1364742 --form 8-K    # a company's filings, by CIK
uv run amendtrace files 1364742 ACCESSION       # documents in one filing
uv run amendtrace fetch ../chains/blackrock.json   # download the chain
uv run amendtrace tree ../chains/blackrock.json    # print the section tree
uv run amendtrace tree ../chains/blackrock.json 1.1/def:maturity-date    # one section
uv run amendtrace history ../chains/blackrock.json 1.1/def:maturity-date # how it changed
uv run amendtrace extract ../chains/blackrock.json # edits read from the amendments, and what needs review
uv run amendtrace check ../chains/blackrock.json   # compare with the parties' own copy
uv run amendtrace score dev                        # accuracy on the practice documents
uv run amendtrace score test                       # accuracy on unseen documents, totals only
```

If the repo is on an exFAT drive, keep the virtual environment on your main disk:

```sh
export UV_PROJECT_ENVIRONMENT="$HOME/.venvs/amendtrace" UV_LINK_MODE=copy
```

A chain file lists the original and its amendments in effective date order:

```json
{
  "name": "Example Credit Agreement",
  "cik": "1364742",
  "original": {"url": "https://www.sec.gov/Archives/...", "effective_date": "2020-01-01"},
  "amendments": [
    {"url": "https://www.sec.gov/Archives/...", "effective_date": "2021-01-01"}
  ]
}
```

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
├── chains/               # which filings make up each agreement
├── web/                  # review screen
├── addin/                # Word side panel
├── eval/                 # hand-labeled cases, scoring script
├── data/                 # downloaded filings (gitignored)
└── docker-compose.yml
```

## The first agreement

`chains/blackrock.json` holds BlackRock's Five-Year Revolving Credit Agreement from 2011 and its first three amendments. One definition, "Maturity Date", changes every time:

| Document | Date | Maturity date, clause (a) |
|---|---|---|
| Original | March 10, 2011 | March 10, 2016 |
| Amendment No. 1 | March 30, 2012 | March 30, 2017 |
| Amendment No. 2 | March 28, 2013 | March 28, 2018 |
| Amendment No. 3 | March 28, 2014 | March 28, 2019 |

**Reference copy.** Amendment No. 4 attaches the full agreement with its changes marked. Dropping the inserted words and keeping the struck ones should give the text just before No. 4, to compare with our own result. It's downloaded as `reference` and never applied. Review differences by hand, since the parties may have made other edits.

**What these documents need from the design:**

- Most changes are to definitions in Section 1.1, so the parser makes each definition its own node.
- Amendment No. 1 adds a new Section 2.10 and new sentences, so inserting is needed from the start.
- Some changes replace whole tables or schedules, or edit the cover page. Those go to review until they're supported.
- Dates are the "dated as of" dates. Each amendment takes effect once its closing conditions are met, which could be later.

## How the parser decides

- **Clause level:** numbering first, then indentation. After `(h)`, an `(i)` at the same margin is a letter; further in, it's roman numeral one.
- **Page breaks:** a sentence cut off by a page is joined back together. If it's unclear, the parser makes a choice and prints a warning.
- **Text after a list:** a flush-left closing sentence belongs to the parent, not to the last item.
- **Out-of-order labels:** kept as plain text and reported, never forced into the tree.

The tests compare the tree with the raw HTML using separate code. They check that all 114 sections in the contents page are found, that only page numbers are left out, and that 20 hand-picked places are correct.

**Known limits:** headings must look like `SECTION 2.1` in capitals, which fits this agreement but not every one. Clauses written inside a sentence, such as "(a) March 10, 2016, (b) the date of...", stay as text and don't get their own node.

## Does the engine get it right?

The 22 hand-written operations in `eval/blackrock/operations.json` cover every change that Amendments 1-3 make to the terms. After applying them, the result is compared with the parties' own marked copy, one section or definition at a time:

| After | Sections and definitions that differ |
|---|---|
| Original | 17 |
| Amendment No. 1 | 13 |
| Amendment No. 2 | 13 |
| Amendment No. 3 | **2** |

The two that remain were checked by hand:

- **Rate table:** the amendment prints `≥ AA-`; the marked copy prints `> AA-`.
- **Section 13.1:** the amendment deletes only a person's name. The marked copy also drops their job title and leaves a blank line.

This tests the engine, not the reading of amendments: a person chose each operation (`check --hand`). Schedules, exhibits, the cover page and one conditional increase aren't covered, and are listed in the same file.

**A real drafting mistake.** Amendment No. 1 changes the definition of "Commitments", but the agreement defines only "Commitment". The engine reports `TARGET_MISSING` instead of guessing. The hand-written operation uses the target a reviewer would choose.

**Choices in the engine**

- Amounts match as whole numbers, so `$50,000,000` is never found inside `$50,000,000,000`.
- "Each place it appears" stops for review if the words also occur inside longer ones, such as "Lender" in "Lenders".
- Deleting a clause doesn't relabel the ones after it. Renumbering isn't supported yet.

## Can it read amendments?

Run on the three BlackRock amendments with no help, the grammar finds **21 of the 22** edits. The missing one is the "Commitments" mistake above, which it sends to review. The result differs from the parties' copy in 3 places instead of 2.

Those amendments were used to write the rules, so that number flatters it. The fair test is seven other amendments, two from later years of the BlackRock deal and five from other companies, labelled separately and kept out of sight while the rules were written:

| Grammar only | Practice (6 documents) | **Unseen (7 documents)** |
|---|---|---|
| Precision: correct / accepted | 75 of 75 | **10 of 10** |
| Recall: correct / labelled | 75 of 80 (94%) | **10 of 66 (15%)** |
| Overlooked: not applied and not sent to review | 0 | 3 of 45 instructions |

What this shows:

- **It made no wrong edits**, though 10 accepted edits is too few to promise that.
- **It doesn't generalise.** Lawyers phrase the same edit in many ways, and the rules cover the ones they were written from. That is the case for the LLM fallback in step 5.
- **Overlooked instructions are the most serious gap**, because nobody is told about them.

The labels were made by an AI agent that hadn't seen the grammar, following `eval/LABELLING.md`. They still need checking by a person. The totals were first scored with the rules frozen. A later safety fix, prompted by a practice document, sent more unclear instructions to review and left the unseen precision and recall unchanged.

**How it reads an instruction**

1. Split the amendment into instructions and the quoted wording that follows each.
2. Parse the instruction with a Lark grammar. The whole sentence must match, or it's refused.
3. Find places like "the first sentence" or "clause (i)" in the agreement itself.
4. Apply every edit in the instruction, or none of them.

## Build order

Don't start a step until the one before it passes its check.

- [x] **1. Collect one chain.** Download one agreement and at least three amendments.
  *Done when:* a second run downloads nothing new.
- [x] **2. Parse the tree.** Write a command that prints the section tree.
  *Done when:* 20 hand-picked sections match the source.
- [x] **3. Build the apply engine.** Write operations by hand in JSON and apply them.
  *Done when:* the output matches the marked copy the parties filed, apart from differences explained by hand.
- [x] **4. Add the grammar.** Cover replace, insert and delete phrases.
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

**For the first version:** do steps 1-6 without the delete operation, add a plain page that calls the API, and run the evaluation locally. Then do step 8 (Word panel), step 7 (review screen) and step 9 (CI), and add the delete operation.

### SEC access rules

- Filing index: `https://data.sec.gov/submissions/CIK##########.json`, with the company number (CIK) padded to 10 digits
- Stay under 10 requests per second
- Send the `User-Agent` header on every request

## Data model

| Table | Key columns | Notes |
|---|---|---|
| `agreement` | `name`, `cik`, `original_url`, `current_build_id` | `original_url` unique; `current_build_id` is the pointer that rebuilds swap |
| `build` | `agreement_id`, `build_no`, `created_at` | One full replay of the amendment chain; `(agreement_id, build_no)` unique |
| `source_document` | `agreement_id`, `kind`, `sequence_no`, `effective_date`, `sec_url`, `sha256`, `raw_path` | `(agreement_id, sequence_no)` and `(agreement_id, sha256)` unique |
| `section_node_version` | `build_id`, `node_id`, `node_path`, `parent_node_id`, `heading`, `body`, `valid_from`, `valid_to`, `created_by_op_id` | `valid_to` null means current; within a build, only changed nodes get new rows; index on `(build_id, node_path, valid_from)` |
| `amend_operation` | `source_document_id`, `ordinal`, `op_type`, `target_path`, `old_text`, `new_text`, `new_headings`, `match_mode`, `source_quote`, `source_start`, `source_end`, `extractor`, `status` | `(source_document_id, ordinal)` unique; `match_mode` is `one` or `all`; status is accepted, review or rejected |
| `review_item` | `operation_id`, `reason_code`, `created_at` | Open until it has a decision |
| `review_decision` | `review_item_id`, `action`, `corrected_operation`, `reviewer`, `decided_at` | Insert-only; `review_item_id` unique, so a second reviewer gets a `409` |
| `job` | `agreement_id`, `status`, `error`, `created_at`, `finished_at` | Ingestion progress |
| `eval_case` | `amendment_sha256`, `instruction_text`, `expected_operation`, `split` | Labeled by hand; split is dev or test |

### Design decisions

- **Nodes have permanent ids; paths are values.** `2.01/c` can become `2.01/b`, but its `node_id` never changes. Ids are derived from the source position or the operation that created the node, so they survive rebuilds.
- **A correction creates a new build.** Replay from version 0 in one transaction, then swap `current_build_id`. Earlier builds stay available for audit.
- **Dates are half-open.** A row applies from `valid_from` up to, but not including, `valid_to`. Amendments effective on the same day apply in `sequence_no` order.
- **Uncertainty is computed, not stored.** A section is uncertain if an open review item, effective on or before the requested date, targets it, its parent or its children. If the target can't be identified, every section is flagged from that date.
- **Every match is explicit.** `match_mode = all` is allowed only when the instruction says each place it appears. No match gives `TEXT_NOT_FOUND`; several give `TEXT_NOT_UNIQUE`.
- **Jobs run from PostgreSQL.** One worker claims rows with `FOR UPDATE SKIP LOCKED`, so no separate queue service is needed.

## API

| Endpoint | Returns | Errors |
|---|---|---|
| `POST /agreements` | `202` with `agreement_id`, `job_id` | `400` non-SEC URL, `409` already registered |
| `GET /jobs/{id}` | Status, and the error if it failed | `404` unknown job |
| `GET /agreements/{id}/sections/{path}?as_of=YYYY-MM-DD` | Path, heading, body, date, `uncertain`, list of changes | `404` section didn't exist then, `422` bad date |
| `GET /agreements/{id}/diff?from=DATE&to=DATE` | Added, removed and changed sections with word-level differences | `422` if `from` is after `to` |
| `POST /review-items/{id}/decision` | New build number | `409` already decided, `422` correction fails validation |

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

On the unseen documents. The LLM columns will be filled in from real runs in step 5.

| Metric | Grammar only | LLM only | Both |
|---|---|---|---|
| Precision (correct accepted / all accepted) | 100% (10 of 10) | - | - |
| Recall (correct accepted / all labelled) | 15% (10 of 66) | - | - |

Also track review rate by reason code, LLM cost and time per amendment, and p95 section lookup time (measured with Locust).

## Beyond public filings

This version handles public documents only. Confidential agreements would also need:

- Sign-in, with access checked per matter on every request
- A log of who viewed and decided what
- An approved LLM deployment with agreed data retention, or grammar-only mode
- Encryption and retention rules for stored files

## Not legal advice

AmendTrace is a portfolio project that uses public filings. Check its output against the source documents before relying on it.
