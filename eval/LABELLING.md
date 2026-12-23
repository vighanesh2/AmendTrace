# How to label amendments

Each case pairs one instruction in an amendment with the edits a careful lawyer would make. Label only from the amendment's words. Don't run AmendTrace or read its grammar while labelling.

`cases/dev.json` is used while writing rules. `cases/test.json` is for scoring only: don't read it while writing rules or prompts.

## Format

```json
{
  "document": "blackrock-2",
  "instruction": "(a) Section 1.1 of the Credit Agreement is hereby amended by deleting ...:",
  "expected": [
    {
      "op_type": "REPLACE_NODE",
      "target_path": "1.1/def:maturity-date",
      "part": "",
      "old_text": "",
      "new_text": "“Maturity Date” means ..."
    }
  ]
}
```

`instruction` is the amending sentence, copied exactly, without the quoted replacement text that follows it. If a lead-in covers several items ("Section 1.1 is amended by: (i) ... (ii) ..."), make one case per item and copy only the item. One case can expect several edits.

## Fields

**`target_path`**

| The amendment says | Path |
|---|---|
| Section 2.01 | `2.01` (keep the digits as written) |
| Section 3.1(a)(ii) | `3.1/a/ii` |
| definition of "Maturity Date" in Section 1.1 | `1.1/def:maturity-date` |
| a definition, with no section named | `def:maturity-date` |
| Article II | `article-ii` |

For a definition: lowercase, drop `’`, and turn every other run of characters that aren't letters or digits into one `-`. "L/C Commitment" becomes `l-c-commitment`.

**`op_type`**

| Instruction | `op_type` | Notes |
|---|---|---|
| Replace or delete some words | `REPLACE_TEXT` | `old_text` is the words to remove; `new_text` is empty for a deletion |
| Replace a sentence, proviso, inline clause or table | `REPLACE_TEXT` | leave `old_text` empty and set `part` |
| Add words | `INSERT_TEXT` | `old_text` is the words they follow, or empty for the end |
| Replace a whole section, definition or lettered clause | `REPLACE_NODE` | |
| Add a new section or lettered clause | `INSERT_AFTER` | target is the one it follows |
| Add a definition | `ADD_DEFINITION` | target is the section, such as `1.1`; one edit per definition |
| Remove a whole section, definition or clause | `DELETE_NODE` | |
| Anything else | `UNSUPPORTED` | leave every other field empty |

- Words inserted **before** something: `INSERT_TEXT` with `part` set to `before`.
- New section or clause at the end of an article or section, with nothing named that it follows: `INSERT_AFTER`, target the article or section, `part` set to `end`.
- "Each place it appears": set `part` to `all`.

**`part`** points inside the target when the amendment describes a place instead of quoting it: `sentence:first`, `sentence:last`, `clause:i`, `proviso:first`, `table`, `before`, `end`, `all`. Otherwise it's empty.

**`new_text`** is the replacement copied from the amendment:

- Drop the outer quotation marks, and turn `‘Term’` into `“Term”`.
- Put a newline between paragraphs. In a table, put ` | ` between cells and a newline between rows.
- Join a sentence split by a page break and drop the page number.
- If a full stop or comma sits inside the closing quotation mark only because the sentence ends there ("replacing it with “Philippe Matsumoto.”"), leave it out.

## What counts as an instruction

Include every numbered or lettered item that changes the agreement, including `UNSUPPORTED` ones: schedules, exhibits, the cover page, a whole-agreement replacement, and conditional changes. Leave out recitals, conditions, representations, fees and signatures.
