# Architecture

## Processes

```
browser ──> Streamlit UI ($PORT, public) ──HTTP──> FastAPI (127.0.0.1:8000, internal) ──> pipeline
                                                         │
                                                         ├──> SQLite (documents, corrections)
                                                         └──> exports (JSON, CSV zip, Excel)
```

In Docker both processes run in one container (`start.sh`), and the container stops if either exits so the
platform restarts it. Only the UI port is published; the API is reachable inside the container.

## Pipeline

`bankdoc/pipeline.py::process(data, filename, engine, doc_type, llm, builtin)`

| Step | Module | Output |
|---|---|---|
| Upload checks | `engines.check_pdf` | size ≤ 10 MB, starts with `%PDF`, opens in pdfium, ≤ 20 pages |
| Read | `engines.LiteEngine` / `engines.DoclingEngine` | `ParsedDocument`: lines of positioned segments, engine tables, OCR page list, timings |
| Classify | `classify.classify` | type, confidence, scores, evidence keywords |
| LLM classify (only if unknown) | `llm_map.classify_type` | type chosen from the five, confidence 0.5 |
| Extract | `extract.extract` | `FieldValue` per field (value, raw, confidence, source, status), tables as row dicts |
| LLM label mapping (only if a required field or a table is missing) | `llm_map.map_labels` → `extract.extract(extra=...)` | extra labels for this document; only missing fields and empty tables are filled |
| Validate | `validate.validate` + `pipeline.apply_validation` | check results; field statuses ok / review / missing |

### Shared intermediate form (`layout.py`)

* `Segment(text, x0, x1, conf)`: a run of words with no large horizontal gap. Coordinates in PDF points.
* `Line(page, top, bottom, segments)`: segments whose vertical centres are within a few points.
* `ParsedDocument(engine, pages, ocr_pages, lines, tables, texts, timings_ms)`.

Both engines produce it, so the extraction rules do not care whether text came from a text layer, from
RapidOCR, or from Docling.

### Lite engine

* Pages with > 20 characters in the text layer: pdfplumber words → `group_lines`; ruled tables from pdfplumber.
* Other pages: render with pypdfium2 at 2.4×, estimate skew by projection profile (−2°..+2°, 0.1° steps, applied
  if ≥ 0.15°), rotate, run RapidOCR, scale the boxes back to points, `group_lines` with a slightly larger gap.

### Docling engine

Inherits the lite engine and adds Docling's conversion (layout model, TableFormer with cell matching, RapidOCR
options) for its tables and text items. Docling tables are used first when their header maps to the schema.
On rotated scans Docling sometimes merged the header block and the item table into one table, which is why the
positional layer remains the fallback rather than being replaced.

### Extraction details

* **Vocabulary** (`extract.FIELD_LABELS`, `FS_ROWS`, `COLUMN_LABELS`) is built from layouts A and B only.
* **Key/value candidates**, in order: text after a colon; the next segment on the line; the rest of the segment
  after the label; the segment directly below. Values are parsed by kind; ID fields have their own parsers
  (12-digit registration numbers, masked account numbers).
* **`merge_wrapped`** joins a line into the one above when every segment starts at the x of a segment above and
  the gap is less than a line height ("Balance Brought" / "Forward").
* **Tables** (`positional_table`): find the header (best of up to 3 lines, also matching wrapped and squashed
  header text), build column bands from each header cell's x0 − 6 pt, split segments that cross a band boundary
  at the nearest word gap, keep a row when its anchor column (date, amount, name or reference) parses, attach
  text-only lines to the nearest row within 14 pt, stop at the first known label after the table, and skip
  repeated headers on later pages.
* **Bank statements**: debit and credit are swapped when the running balance shows they were read into the
  wrong columns.
* **Financial statements**: the current-year column is the one under the most recent year in the header.

### Field status

| Status | When |
|---|---|
| ok | value found, confidence ≥ 0.8, no failed check involves it |
| review | confidence < 0.8 (OCR, fuzzy label, LLM-mapped label) or involved in a failed check |
| missing | no value |
| corrected | set by a reviewer (confidence 1.0) |

## Storage (`store.py`)

```sql
documents(id, doc_id, filename, uploaded_at, engine, doc_type, pages, ocr_pages, status, result_json, pdf, updated_at)
corrections(id, document_id, at, reviewer, target, old_value, new_value, note)   -- append-only
```

`target` is `field:<name>`, `cell:<table>:<row>:<column>`, `type` or `approve`. Two triggers raise on
`UPDATE` or `DELETE` of `corrections`. A correction re-parses the reviewer's input by kind (typed formats such as
`34000` or `RM 1,200.50` are accepted), re-runs every check, and stores the new result.

## LLM label mapping (`llm_map.py`)

1. Targets: missing fields (statement and report periods are asked as one "period" label; tax amount and rate as one
   "tax" label) and, for empty tables, every column.
2. Snippets: short text pieces from the page that could be labels. Removed: dates, amounts, company and bank names,
   table body rows, wrapped text between rows, and any text printed right after a label on a key/value line.
3. One request with a JSON schema: each target's value is `enum[snippets] | null`. Ollama uses `format=<schema>`,
   temperature 0; OpenAI-compatible APIs use `response_format: json_schema`.
4. Post-checks: a snippet chosen twice is dropped; a field's label must be followed by a value of its kind.
5. The chosen labels are added to this document's vocabulary and `extract` runs again; only previously missing
   fields and empty tables are taken from the second pass. Mapped values are marked "label mapped by LLM" at 0.75×
   confidence.

Any exception (no server, timeout, invalid JSON) is caught; the rule-based result is kept and the error recorded
in `result.assist`.

## Synthetic data (`synth.py`)

* Five builders (one per type) produce the printed text and the ground truth from one `random.Random(seed)`.
* Three layouts: A (colon labels, grid tables, dd/mm/yyyy), B (key/value table, plain tables, "1 Sep 2026"),
  C (stacked capitalised labels, zebra tables, "1 September 2026", different wording). C is used only in the test set.
* Scans: rasterise at 150 dpi, rotate by up to ±1.2°, blur, add noise, JPEG-compress, wrap as an image-only PDF.
* About a quarter of documents get one injected inconsistency, recorded with the checks expected to fail.
