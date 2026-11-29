# Orchard architecture revision

**Status: proposed design, 27 November 2026.** The source audit covers `4083072`. This document does not describe an already-implemented refactor or change the installed app.

The [detailed background-recognition architecture](../reports/Orchard%20background%20recognition%20architecture.md) records current source evidence, process/ownership diagrams, storage and job contracts, resource estimates, migration rules, benchmarks and book references.

The core decisions are to keep recognition automatic after one-time setup, preserve one-time People consent and the existing Quit lifecycle, give one app-wide coordinator responsibility for resource admission, and keep browsing independent of complete recognition. Originals remain intact; SQLite remains the transactional catalog. Names and confirmed decisions are authoritative data, distinct from replaceable recognition artifacts. Work descriptors, decoded pixels, vector blocks and browser pages have different bounds.

Implementation stays within the original performance/UI roadmap: instrument and bound existing work; remove full-collection page materialization; add durable stage/version ownership and safe migrations; compare existing threads with one owned recognition worker; introduce memory-mapped storage only if measured costs justify it. Numerical settings in the report are tuning candidates, not validated guarantees.

The supplied software-design book was reviewed selectively with exact PDF-page references. No runtime, requirements, model, original-photo or personal-index changes were made during the architecture review.

**Implementation update, 29 November 2026:** validation tools and the first saved
People decision layer are implemented separately from the remaining proposal.
[Saved People corrections](people-decisions.md) documents additive provenance,
deferral and bounded, conflict-aware Undo. The resource coordinator, stage scheduler,
model-upgrade reconciliation and storage alternatives above remain proposed.

The next [background People implementation](background-people.md) adds bounded
reference-bank matching, conservative automatic regrouping and shared compute
admission. It does not complete the proposed memory/I/O governor, ANN alternatives
or representative accuracy acceptance.
