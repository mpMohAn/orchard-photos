# Recognition validation tools

These development tools establish the first architecture milestone. They do not
change recognition thresholds, models, production storage or the installed app.
They are excluded from app packaging. No extra packages or model downloads are
required. Use the project Python environment (`.venv/bin/python`; on Windows,
`.venv/Scripts/python.exe`).

## Check saved assignments against every API page

```
npm run check:people -- --database /path/to/library-id/library.sqlite
npm run check:people -- --database /path/to/library-id/library.sqlite --url http://127.0.0.1:4400
```

The database is required explicitly; the tool never discovers or opens your
personal library automatically. The first command checks catalog references
only. It does **not** certify API/search/UI correctness. With `--url`, the tool
compares distinct non-ignored assigned content IDs against every person-gallery
page and every complete saved-name search page. Names shared by multiple groups
are normalized with NFKC, whitespace collapsing and casefolding, then compared
against their combined membership. Exact copies count as one content image;
multiple file occurrences remain separate in the catalog.

The API library ID must match the catalog parent directory name. For an explicitly
copied catalog, supply `--library-id ID`. `--page-size 2` is useful when testing
pagination on a small fixture. `--max-pages` bounds requests per collection.

Only `/api/status` and `/api/images` are requested. `/api/people` is deliberately
avoided because the current People status implementation performs cleanup.
SQLite uses `mode=ro` and `query_only`; no application repair, model initialization,
server launch or POST occurs. Normal SQLite read locks/shared-memory coordination
can still occur. Connections close after the metadata snapshot. Vectors, crops
and original images are not read. Proxies and redirects are disabled for these
local requests, and response bodies are bounded.

Catalog metadata fingerprints and API identity/revision/counts are checked before
and after. A changing library returns **inconclusive**, rather than calling a
normal indexing update corruption. This is a settled-state diagnostic, not a
transaction spanning the HTTP server and SQLite. The in-memory expected-ID sets
scale with assignments; the tool is not the proposed production bounded-query
implementation. Run it intentionally, not on every UI poll.

Output contains aggregate counts, mismatch categories and ordinal group/name
references, not names, paths, crops or vectors. Exit codes: `0` pass, `1` stable
mismatch, `2` inconclusive or invalid/unavailable input. No automatic repair is
provided. A missing/duplicate/truncated page is a failure, not a silent pass.
The checker validates the backing API used by the gallery; rendered UI behavior
continues to need Playwright coverage.

## Score recognition stages separately

Try the deliberately imperfect, entirely synthetic observation example:

```
npm run score:recognition -- --truth tests/fixtures/recognition/truth.json --predictions tests/fixtures/recognition/predictions.json
```

It reports one missed small face and end-to-end known-person recall of 0.5.
That is an evaluator example, **not Orchard's measured recognition accuracy**.

Both inputs have `version: 1` and an `images` array. Ground truth additionally
lists `enrolled` pseudonymous identities. Every truth image has a unique `id`,
`split` (`enrollment` or `evaluation`) and `faces`. A truth face contains
`identity` and a normalized `[left, top, right, bottom]` box in the **upright**
image coordinate system; optional `size` is `small`, `medium` or `large`.
Define those size bins in the dataset protocol; they are manual annotations,
not an automatic universal threshold. Every enrolled identity needs an
annotation in the enrollment split. Every evaluation image, including images
with no detections, must occur exactly once in predictions. Predictions contain
`box`, optional assigned `identity`, and optional `group`. A missing group means
an ungrouped singleton, not one shared unknown group. No enrollment predictions
are accepted as evaluation results.

The evaluator matches boxes one-to-one, maximizing eligible match count and then
IoU. `--iou` defaults to 0.5. It reports detection precision/recall and size-bin
recall; correct/wrong/unassigned known identities; false naming of unknown or
spurious faces; end-to-end known recall; and pairwise grouping precision/recall,
fragmented identities and mixed groups. Grouping metrics cover **detected** faces;
detection recall separately accounts for missed faces. `null` means the metric
has no denominator. Counts and protocols matter more than a single score.

## Run the current pipeline on a labeled local slice

```
npm run score:recognition -- --truth /path/to/fixture/truth.json --models /path/to/verified/face-models
```

Add a relative `path` to each truth image. Paths must resolve within the manifest
directory, including symlinks. The supplied face-model directory must already
contain the exact two models verified by Orchard. Missing/mismatched models fail;
no download is attempted. Use a small slice (maximum 2,000 images), with explicit
permission or a suitable license. Keep private images/labels outside Git.

The runner uses the existing `FaceEncoder` detector/alignment and `People._store`
in a disposable in-memory catalog. Only enrollment annotations attach names to
detected enrollment examples. Held-out annotations are used only for scoring;
evaluation predictions can expand groups in manifest order, as incremental
production grouping does. A count of undetected enrollment faces is reported.
Cross-split identical image bytes are rejected; distinct events, near-duplicate
leakage and representative identities still require a carefully designed dataset.
The runner never opens the production catalog or saves face crops/vectors.

Timing excludes model load and input hashing. This runner does not validate the
suggestion/merge UI, OpenCV preprocessing parity or document classification.
Externally supplied predictions can compare alternatives, but cannot prove how
those predictions were generated. A successful score command validates inputs;
it does not impose an arbitrary universal accuracy pass threshold. Choose
acceptance gates on calibration data and report held-out results separately.

## Regression checks

```
.venv/bin/python -m unittest tests.test_recognition_tools
```

Coverage includes real isolated HTTP requests, all-page Unicode/shared-name
membership, ignored faces/copies, injected missing/foreign/duplicate/truncated
results, changing revisions, generated assignment/name/separation replay and
reopen persistence, read-only orphan reporting, matching versus exhaustive small
cases, false detections/merges/splits, redaction, offline model validation and
cross-split leakage. These deterministic tests validate the tools; representative
recognition quality remains a separate measurement.
