# Background People grouping

This implements the next recognition milestone within the existing Intel app,
using the existing YuNet/SFace models, 128-dimensional embeddings and SQLite.
It does not add an attribute detector for makeup, glasses, expression or pose.
Different appearances are represented by diverse embedding examples of a person.

## Comparing a growing library

`face_references` is a rebuildable disk-backed bank of at most 16 examples per
identity. Selection prefers explicit confirmations, then legacy saved examples,
then automatic examples, retaining diverse directions when space is limited.
Original face records remain intact. Adding a face updates a clean bank
incrementally; edits, Undo and removals invalidate affected banks with SQL triggers.
Rebuilding saves its cursor every 128 faces, so pause/restart retains completed
pages. A model/policy version owns the generated bank separately from user data.

Candidate lookup scans these banks in blocks of up to eight identities/128
references, comparing at most 128 query faces at a time. Only the top two identities
per query are retained. This is exact cosine search **over the reference bank**,
not exhaustive search over all original embeddings and not a sublinear ANN index.
Work grows with identities and their retained references. At very large identity
counts an ANN alternative requires a separate benchmark and candidate-recall test;
there is no constant-time or unlimited-library performance claim.

Automatic named-person candidates retain the cosine >= 0.75 / margin >= 0.12
path for saved references. A lower-score path (cosine >= 0.50) requires an
explicitly confirmed reference to agree with the best identity across all saved
named references, and requires a margin >= 0.12 in both comparisons. Legacy-only
references do not gain this lower threshold. Strong anonymous evidence is kept
with its unnamed fragment first, so regrouping can inspect its whole membership
before transferring it. An inconsistent strong anonymous bank does not fall
through to a weaker name. Automatic incoming matches cannot become anchors for a named person
until confirmed, preventing progressive drift through unconfirmed matches. Legacy
saved references remain usable without inventing historical confirmation.

Unknown-person clustering requires cosine >= 0.90, margin >= 0.12, and similarity
>= 0.75 to every retained reference in the anonymous destination. This restrains
single-link chains. Close competing identities, weak evidence, invalid vectors and
mixed groups remain unresolved. These thresholds are conservative engineering
starting points, not calibrated probabilities or proof of real-world accuracy.

Policy `diverse-references-v2` rebuilds only the generated reference banks and
queues existing unnamed fragments. Names, original embeddings/crops, explicit
confirmations, separations, deferrals and Undo records are retained. The existing
YuNet/SFace model version is unchanged; no model download, fingerprint conversion
or full photo reindex is required.

The fixed public-photo worker replays on 2 December 2026 improved known-person
acceptance from 189/210 to 210/210 on AT&T/ORL and from 4/12 to 11/12 on the color
event pilot, with no wrong-name assignments observed across 108 unknown-person
test photos. The remaining color target was not detected. These are limited,
photo-held-out development checks, not independent representative calibration:
the color pilot informed this change, training/event overlap is uncertain, and
lookalike coverage is insufficient to claim a zero false-match risk. Numeric
lookalike, legacy-rival, anonymous-chain, unconfirmed-anchor and migration tests
cover policy safeguards separately. No probabilities or universal accuracy
percentage are inferred from the observed scores.
The [OpenCV SFace example](https://github.com/opencv/opencv_zoo/blob/main/models/face_recognition_sface/sface.py)
uses a different demonstration threshold; that number cannot certify this app's
alignment, reference selection or automatic group policy. The existing lower review
threshold remains separate from automatic assignment.

## Revisiting existing groups

A persisted, deduplicated job queue revisits unnamed groups after setup, new
reference evidence and manual corrections. A complete group moves only if every
active face agrees on the destination. Named source identities and confirmed
unnamed faces are never silently merged into another person. Shared-photo
contradictions, remembered separations, unchanged deferred matches and Undo holds
block automatic merging. Explicit user actions can still resolve these groups.

Comparisons run in a read snapshot outside the People mutation lock. Before a
short transaction publishes the result, a database change epoch is checked.
Intervening identity, face, correction or photo-removal edits discard the stale
result. Face IDs, original embeddings and crops survive a group move. A reversed
correction holds restored unnamed groups against immediate automatic repetition;
changed source evidence or an explicit user action can resolve them later.

The worker processes existing embeddings even when no photos need detection and
without loading/downloading a model. It pauses and stops with existing People and
library lifecycle controls. Completed reference pages and group jobs survive
restart. Uncertain groups remain available for optional review; there is no
blocking prompt for each detected face. People shows “Grouping similar faces”
while this runs and removes suggestion cards whose groups were already resolved.

## Keeping browsing responsive

The encoder owns one shared admission queue across libraries. Face inference,
reference matching, semantic inference and model loading use it. Interactive
search/review gets priority between small compute turns; after four foreground
turns, a waiting background job gets a turn. Reentrant ownership prevents nested
model loading from deadlocking or releasing an outer turn early. A native model
call already in progress cannot be preempted.

Background matching uses bounded matrices and does not retain every library face
in RAM. Manual review still checks all original exemplars, streamed in blocks of
128 queries and 256 references, and retains at most 24 suggestion cards. It runs
without the People mutation lock. WAL read snapshots preserve concurrent writers;
see [SQLite's concurrency documentation](https://www.sqlite.org/wal.html).

This is shared **compute admission**, not a complete CPU/RAM/I/O governor. Model
resident memory, semantic-index materialization, thumbnail decoding, photo hashing,
UI People-card pagination, thermal/battery adaptation and native Quit cleanup
remain separate work. Recognition quality requires photo-disjoint labeled testing
covering angle, expression, glasses, makeup, age, lighting and lookalikes. Numeric
embedding fixtures test policy mechanics; stored assignment consistency checks are
not independent ground truth. Use the existing recognition scorecard for measured
accuracy before relaxing automatic thresholds.

Automatic grouping has its own persisted Undo stack, separate from manual
corrections. Both stacks share an 8 MiB budget, with up to 20 entries each. An
automatic merge too large to retain safely is left for explicit review. Automatic
Undo uses the same conflict checks and protects restored groups from immediate
re-merging.
