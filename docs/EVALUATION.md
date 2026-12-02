# Evaluation

## Method

[`eval/run_eval.py`](../eval/run_eval.py) processes every PDF of a set through the same pipeline as the app and
compares the result with the generator's ground truth (`data/<set>/truth.json`). The pipeline never reads the
ground truth.

| Metric | Definition |
|---|---|
| Type accuracy | predicted document type equals the true type |
| Field accuracy | extracted value equals the printed value: dates as ISO dates, amounts within 0.01, text case- and whitespace-insensitive. Missing counts as wrong |
| Row recall | truth rows reproduced exactly (rows aligned in order with a sequence matcher on the first two columns) |
| Cell accuracy | correct cells over all truth cells |
| Errors caught | documents with an injected inconsistency where every expected check failed |
| False alarms | clean documents where any arithmetic check failed |
| Wrong fields flagged | of the wrong fields, how many were already marked review or missing |
| Seconds per document | wall time of `process()` including OCR and any LLM call |

## Sets

| Set | Seed | Documents | Layouts | Scanned | With an injected error |
|---|---|---|---|---|---|
| dev | 11 | 40 (8 per type) | A, B | 10 | 13 |
| test | 4049 | 60 (12 per type) | A, B, **C** | 20 | 16 |

Layout C changes the wording of almost every label, stacks labels above values, prints long dates and uses
different table styles. Nothing from layout C was used to write the rules.

## Protocol and what happened, in order

1. Rules developed and debugged on the dev set until it was clean (all fixes listed in the commit history).
2. **Test run 1** (rules only, lite and docling): 74.7% of fields; layout C 25% of fields and 0 table rows.
   Saved in [`eval/results/history/`](../eval/results/history).
3. Decision: do **not** add layout C wording to the rules (that would be fitting the test set). Instead build the
   LLM label-mapping fallback.
4. The LLM step was tuned on the dev set with `--llm-only`, which removes the built-in vocabulary so every label is
   "unseen". Prompt and filter variants were compared on dev only; the best (82.2% of fields) was frozen. Results
   are deterministic at temperature 0 (the frozen configuration reproduced exactly).
5. **Test run 2** (rules + LLM fallback, lite and docling, plus LLM-only for reference). These are the last test runs.

Because run 1's result motivated the LLM step, run 2 is not a fully blind estimate of a new method. It is still the
only measurement of the LLM step on held-out data.

## Results

| Set | Engine | Labels | Type | Fields | Table rows | Cells | Errors caught | False alarms | Wrong fields flagged | p50 s/doc |
|---|---|---|---|---|---|---|---|---|---|---|
| Dev | lite | rules | 100% | 100% (400/400) | 99.5% (366/368) | 99.7% | 13/13 | 0/27 | n/a | 0.03 |
| Dev | docling | rules | 100% | 100% | 100% | 100% | 13/13 | 0/27 | n/a | 3.98 |
| Dev | lite | LLM labels only | 100% | 82.2% | 83.4% | 94.0% | 12/13 | 1/27 | 71/71 | 1.33 |
| Test run 1 | lite | rules | 98.3% | 74.7% (448/600) | 60.3% (332/551) | 60.5% | 12/16 | 1/44 | 130/152 (85.5%) | 0.04 |
| Test run 1 | docling | rules | 98.3% | 74.7% | 61.2% | 61.2% | 12/16 | 0/44 | 130/152 (85.5%) | 2.72 |
| Test run 2 | lite | rules + LLM | 100% | 81.2% (487/600) | 76.2% (420/551) | 76.9% | 13/16 | 1/44 | 99/113 (87.6%) | 1.04 |
| Test run 2 | docling | rules + LLM | 100% | 81.2% | 92.9% (512/551) | 95.0% | 13/16 | 0/44 | 99/113 (87.6%) | 3.95 |
| Test run 2 | lite | LLM labels only | 100% | 66.0% | 61.0% | 73.5% | 12/16 | 4/44 | 204/204 | 1.40 |

### Test set by group (fields / table rows)

| Group | Run 1 rules (lite) | Run 2 rules + LLM (lite) | Run 2 rules + LLM (docling) |
|---|---|---|---|
| Layout A | 99.0% / 97.1% | 99.0% / 97.1% | 99.0% / 100% |
| Layout B | 100% / 98.8% | 100% / 98.8% | 100% / 98.8% |
| Layout C | 25.0% / 0% | 44.5% / 41.5% | 44.5% / 82.5% |
| Digital | 71.8% / 54.5% | 79.5% / 80.8% | 79.5% / 92.2% |
| Scanned | 80.5% / 69.1% | 84.5% / 69.1% | 84.5% / 94.0% |

The LLM step ran on 20 of 60 test documents (the others had nothing missing), mapped 109 labels, and took a median
1.2 s per call with llama3.2:3b on CPU.

## Error analysis (test run 2, lite)

* **Layout C fields still missing (most of the gap).** The 3B model often answers `null` for labels it should map,
  and the kind check drops some of its answers. Required fields that stay missing send the document to review.
* **14 wrong values marked ok.** On layout C a stacked label ("NAME OF ACCOUNT HOLDER") and its value merge into one
  cell during wrapped-text joining; the rules then read the neighbouring cell, so the account holder becomes
  "ACCT. NO XXXX-XXXX-9852" and the company name becomes "REG. NO 1996...". Text fields have no arithmetic check, so
  nothing contradicts them. Two are OCR spacing errors on scans ("Wei JieRaj"). Found on the test set and
  deliberately left unfixed.
* **3 injected errors missed** (T003, T057, T058, all layout C): the balance or total the check needs was not
  extracted, so the check was skipped and the document was flagged for missing fields instead.
* **1 false alarm** (T007, layout A scan): OCR read a credit of 717.77 as 1.7. The document was right, the
  extraction was wrong, and the running-balance check pointed at the row.
* **Docling vs lite on tables.** With the same labels, Docling's TableFormer recovers 82.5% of layout C rows against
  41.5% for the positional parser, because its table structure does not depend on recognising every column
  header. Field accuracy is identical because fields come from the shared extraction rules.

## LLM sensitivity (dev, `--llm-only`)

| Variant | Fields | Rows |
|---|---|---|
| Plain snippet list, before filtering table rows and values | 61.2% | 85.9% |
| Snippets filtered (values, names, table rows) | 81.2% | 70.7% |
| Snippet + "text next to it" context in the prompt, separate calls for fields and columns, kind check | 72.0% | 8.2% |
| Single call, plain list, filtered, kind check, field hints (**frozen**) | **82.2%** | **83.4%** |
| Same without four field hints | 78.5% | 75.5% |

Small wording changes moved results by 4 to 8 points, and the "helpful" context variant made the 3B model return
`null` for most table columns. This is the main reason the LLM is a fallback that only maps labels.

## Deployed OCR setting

All results above use RapidOCR's default detector size. The 512 MB Docker image caps the detector input at 1280 px
(`BANKDOC_OCR_DET_MAX=1280`, see [DEPLOYMENT.md](DEPLOYMENT.md)) to stay within memory. This was measured
after the test runs above, with rules only and the lite engine. It is not used for any number in the results table.

| Set | Fields | Table rows | False alarms | Changed documents |
|---|---|---|---|---|
| Dev, default → capped | 100% → 99.8% (400 → 399) | 99.5% → 99.2% (366 → 365) | 0 → 0 | 2 scans |
| Test run 1 setup, default → capped | 74.7% → 75.0% (448 → 450) | 60.3% → 60.1% (332 → 331) | 1 → 0 | 5 scans |

Digital documents are unaffected, since the cap applies only to OCR. On scans it fixes some word-spacing errors
("Wei JieRaj") and loses a few rows in other places (a directors table on two registration scans). The net
effect is within a few values either way.

## Reproducing

```bash
python eval/run_eval.py --set dev --engine lite                     # ~10 s
python eval/run_eval.py --set test --engine lite --out-dir /tmp/x   # rules only = run 1
python scripts/compare_eval.py eval/results/history/test_lite_run1_rules_only.json /tmp/x/test_lite.json
python eval/run_eval.py --set test --engine docling --llm           # needs Docling and Ollama llama3.2:3b
```

CI repeats the rules-only dev and test runs on Linux and compares them with the committed files: digital
documents must match exactly; up to 3 differing values on scanned documents are tolerated, since ONNX Runtime
numerics differ slightly between platforms. Timings were measured on an Intel Core Ultra 5 225F (CPU only) with
other jobs running at the same time, so they vary between runs (Docling p50 2.7 to 4.0 s for digital documents).
