# Orchard — Original Product Roadmap

This is the agreed scope for improving both the native Intel macOS application and Orchard itself. Follow these six phases. Do not substitute a launcher-only project, count existing features as new work, or change the scope or sequence without the user's explicit approval.

Source: [Original planning conversation](https://chatgpt.com/share/6ae210f5-0158-83e8-bef2-a447f7b37c65), including the original-plan screenshot supplied by the user.

Status updated on 2026-11-09. Implementation, automated validation, manual acceptance, and release are tracked separately below.

## Approved review update — 2026-11-09

The user asked for a Google Photos-inspired layout, clearer visual search, useful selection/Trash and Finder actions, and a fix for the slow similarity view. The similarity view is retained and renamed **Visual Explore**. It is not a geographic map. Existing architecture, local processing, and compatibility pins are retained.

The review implementation adds prominent sidebar search/explore navigation and search-by-image access, saved-search naming, compact indexing controls, tighter photo spacing, and selection/folder Trash review. Folder-wide review lists all indexed originals in the folder/subfolders, independently of loaded thumbnails, up to 5,000 files per explicit confirmation. The native journaled Trash workflow is extended; no automatic or permanent deletion is added. Personal-photo moves and installation changes were not performed.

The renderer no longer continuously redraws while thumbnails are loading. Retina canvas resolution is capped at 1.5×, atlas sheets decode at most two at a time, and aborted view loads release their bitmaps. A 3,000-point synthetic browser regression records zero idle draw calls over 300 ms with held thumbnail requests. This does not establish real-library frame-rate or first-layout performance. First layout still computes in the background.

Validation passed 100 focused Python tests (API, duplicates, library, searches, layout), frontend lint/type checks and build, and serial browser smoke including light/dark views and 320/375/414/768 px layouts. Ruff is not installed in this environment. Native Trash/Put Back and representative-library performance acceptance remain pending.

## Product goal

Build a polished, dependable Intel Mac photo application by extending Orchard's existing architecture, improving large-library performance, modernizing photo-management interactions, adding safe duplicate review and cleanup, and improving local search.

Preserve the working foundation rather than rewriting it. Folder/Photos-library selection, thumbnail browsing, full-size previews, filename and semantic/image search, timeline/map browsing, filters, and similar-image grouping already exist. These are baseline capabilities to preserve, not new milestones to claim as delivered.

## Phase 1 — Native Intel Mac application

Extend `scripts/install-app`, `scripts/build-app`, and `server/window.py`.

- Provide a proper Intel `.app` bundle, custom icon, and Dock integration.
- Launch without an open Terminal.
- Start the app-owned server on launch and stop it cleanly on quit.
- Prevent duplicate app-owned servers and bring the existing window forward.
- Remember the selected photo folder/library and preserve indexes and caches.
- Show actionable startup/permission errors and privacy-preserving diagnostics.
- Include launch-at-login as an optional setting, as described in the original plan.
- Validate launch, shutdown, relaunch, permissions, and index persistence.

**Deliverable:** A reliable Dock-launchable Intel `Orchard.app`.

**Current status:** Substantially implemented in PR #2. Intel packaging, lifecycle safeguards, diagnostics, and CI were added. CI passed on Intel Mac, Apple Silicon, Windows, and Linux, alongside lint, web, and UI checks. Isolated desktop tests covered Finder launch, the folder picker, Cmd+Q, window close, user-performed Dock Quit and sleep/wake, restored library identity/counts, and unchanged generated originals.

**Review follow-up:** Optional launch-at-login is implemented in Info, off by default. It writes a per-bundle/per-data-directory user LaunchAgent only when enabled, for the next graphical login. Disabling removes that agent. Temporary mounted/translocated bundles cannot enable it. Tests use temporary homes and simulated browser responses; the user's login settings were not changed. Real logout/login acceptance remains pending.

**Remaining limitations:** Fresh macOS privacy-prompt denial and Photos permission/integration were not verified. Dock cold launch/icon count was not verified. Desktop testing used a configuration-isolated review bundle, not an untouched release DMG. Merge, installation, and release are separate approval steps.

## Phase 2 — Intel performance

- Benchmark scanning and AI indexing throughput on the Intel Mac.
- Measure CPU and memory use, first-gallery response, thumbnail loading, and search latency.
- Add configurable indexing/resource limits and adjustable CPU usage.
- Add indexing pause/resume and predictable background operation for large libraries.
- Improve thumbnail/cache responsiveness where measurements identify a bottleneck.
- Preserve completed indexing work across pauses and restarts.

**Deliverable:** Measurable, predictable performance with large photo libraries.

**Current status:** Baseline and visual-indexing controls implemented on `feature/intel-performance`, ready for review. Added a repeatable generated-image benchmark, persisted pause/resume, and configurable inference CPU threads (applied on app restart), with controls in Info. Local validation passed 184 Python tests, the Playwright smoke scenario, lint/type checks, and the frontend build. Three real-model benchmark runs per CPU profile are recorded in [docs/performance.md](docs/performance.md). These changes are not yet merged or installed, and do not establish representative large-library acceptance.

**Remaining acceptance:** Review PR #5 and validate representative-library behavior during real-model indexing. Generated 10,000-image scanner and browser checks are complete and recorded in [docs/performance.md](docs/performance.md). The CPU setting limits inference threads. Scanner resource controls and further cache changes require measured justification. Personal-photo access requires explicit authorization.

## Phase 3 — Modern photo-management UI

- Introduce a folder/library sidebar and better gallery navigation/layout.
- Improve image-preview interactions, sorting, and keyboard navigation.
- Add selection tools.
- Add a visible indexing activity panel with progress and the Phase 2 controls.
- Support the original plan's unified multi-folder browsing direction, including the necessary indexing, database-query, and UI-state changes. A cosmetic folder selector alone does not complete unified browsing.

**Deliverable:** A more polished and capable photo-browsing experience.

**Current status:** Implemented for review on `feature/library-workspace` in PR #6. The responsive sidebar provides folder navigation and combined workspaces. Sorting supports newest/oldest, filename, and file size, with saved preferences. Selection includes select-loaded/clear and keyboard shortcuts. The viewer adds a thumbnail strip, a details toggle, Z to switch zoom, and Home/End to navigate to the first/last loaded image. Real indexing activity and persisted pause/CPU settings remain visible.

**Combined-folder behavior:** Add a folder through the sidebar's plus button. Up to 16 separate, non-overlapping image folders share a catalog, filters, filename/description/image search, date timeline, and map infrastructure. Root names namespace file paths, including roots with the same basename. Exact copies share an image record while retaining their original locations. Removing a source changes the workspace. Each distinct folder set has its own cache and initial indexing pass. Existing single-folder cache identities are retained. Workspace paths are saved atomically and restored on app startup. An unavailable root stops rescanning and retains the previous catalog until it reconnects. Apple Photos opens separately.

**Validation:** Phase 3 passed 193 Python tests and [GitHub CI](https://github.com/mpMohAn/orchard-photos/actions/runs/42191815565). Generated-data browser tests cover sorting persistence, cross-folder navigation/search, original preview paths, source addition/removal, preview controls, light/dark themes, and responsive layouts. Python tests cover duplicate identity, stable paging/sorts, overlapping-root rejection, failed saves, unavailable drives, platform-safe paths, and real-process workspace restoration. A six-image, two-folder offline smoke test indexed every image using the existing real model cache and passed description/image queries. These checks use isolated generated data.

**Remaining acceptance:** Representative personal-library testing and native desktop review of this UI remain pending. Phase 3 is implemented for review and has not been merged or installed.

## Phase 4 — Duplicate management

- Distinguish exact duplicates from visually similar photos.
- Provide side-by-side comparison and explicit selection of copies to keep or remove.
- Show storage/recoverable-space estimates.
- Add reviewed, confirmed moves to macOS Trash and a documented recovery workflow.
- Never delete automatically or permanently purge originals.

**Deliverable:** Safe duplicate review and cleanup, with user control and recoverability.

**Current status:** Implemented for review on `feature/duplicate-review`. The sidebar opens exact-copy and similar-photo categories with group navigation, side-by-side previews, dimensions, original paths, and logical extra-file size estimates. Files default to keep. Cleanup requires a selected subset, a server-generated review, a verified keeper, a confirmation checkbox, and an explicit final move action.

**Cleanup behavior:** macOS folder libraries use native Trash. Apple Photos and other platforms provide read-only review. Each review permits up to 50 files and expires after ten minutes. Content hashes and file identity are checked again before moves. Symlinked and hard-linked files are read-only. A durable per-catalog journal records progress and resulting Trash locations. Repeated confirmations return saved outcomes. Partial and interrupted operations stop for review and manual recovery. [Recovery instructions](docs/using-orchard.md#duplicate-review) describe Put Back, recorded locations, and rescanning.

**Validation and remaining acceptance:** All 208 Python tests, browser smoke, lint/type checks, and the frontend build passed locally. Automated tests cover exact/similar classification, unchanged-file and keeper checks, explicit confirmation, partial failures, journal failures, interruption, repeated requests, and combined-folder source identity. Browser tests cover comparison, keep selection, cancellation, confirmation, results, and mobile layout. Automated filesystem moves use generated files and a simulated Trash location. Browser move requests are intercepted. Native macOS Trash/Put Back acceptance and representative-library review remain pending.

## Phase 5 — Smarter local search

- Combine semantic similarity with filenames, dates, and other available metadata.
- Improve result ranking and search usability for objects, scenes, colors, and descriptions.
- Add search suggestions and saved searches.
- Treat face grouping/person identification as a separate exploration requiring explicit privacy decisions; do not imply that semantic search already identifies people.
- Keep photo processing local and avoid cloud-service dependencies.

**Deliverable:** Better photo discovery without uploading personal photos.

**Current status:** Implemented for review on `feature/search-distribution`. Combined search merges the existing thresholded semantic candidates with filename/camera matches and bounded metadata bonuses. Explicit date, year, camera, file type, filename/path, and folder operators narrow the current filters. Search tools provides catalog-derived suggestions and up to 100 named searches per workspace, retaining mode, filters, and order. No cloud dependency was added. Face/person identification remains a separate privacy decision.

**Validation and remaining acceptance:** The 218-test regression suite, frontend build, static checks, and browser smoke passed locally. Generated-data tests cover parsing, literal filenames, stable combined ranking, saved-search persistence, and UI restore/remove flows. A six-image, two-folder offline real-model check passed combined description search, metadata filters, and image matching. The ranking bonuses are heuristic. Representative-library relevance evaluation remains pending.

**2026-11-09 review fix:** Combined search now ranks all matching members before collapsing similar-photo groups. A regression test covers a matching non-cover image, competing semantic matches, and filename fallback. The follow-up passed 77 focused Python tests (search, login, API, duplicates, indexing, workspace), browser smoke, frontend lint/type checks, and the production build. Ruff is unavailable in the current environment; a fresh full-suite result is not claimed. The earlier Intel DMG predates these fixes and must be rebuilt before artifact acceptance.

## Phase 6 — Distribution

- Produce a distributable Intel DMG.
- Automate x86_64 builds and packaged smoke tests.
- Test installation on a fresh environment.
- Document and rehearse upgrades and rollback while preserving libraries, indexes, and caches.
- Complete release acceptance before proposing replacement of the working installation.

**Deliverable:** A tested, distributable Intel Mac application with a safe upgrade path.

**Current status:** Distribution implementation is ready for review on `feature/search-distribution`. The Intel builder produces an ad hoc signed, self-contained DMG, a SHA-256 sidecar, and a source/runtime manifest. Release automation retains native x86_64 coverage and adds a temporary fresh-setup/upgrade/rollback rehearsal with archived reports. A local cached-package build validates requirement pins and native architectures before reuse.

**Validation and remaining acceptance:** The final 66 MB Intel DMG passed signature, checksum, source-manifest, bundled Python 3.13.16, ONNX Runtime 1.23.2, and toolkit checks. Packaged combined-text and uploaded-image queries passed with real offline models. Fresh-home setup and upgrade/rollback against the older review bundle preserved catalog identities, two embeddings, saved searches, indexing settings, and generated originals. [Artifact evidence](docs/benchmarks/2026-11-06/phase6-artifact.json) and [distribution rehearsal](docs/benchmarks/2026-11-06/phase6-distribution.json) record the results. This tests isolated HOME/data and temporary installation paths on this Mac. Fresh physical-Mac, Gatekeeper, native privacy, published-release, and user-approved replacement acceptance remain pending.

## Execution and safety rules

1. Continue from this roadmap. Phases 5 and 6 now have reviewable implementations. Prepare the combined review and finish the listed acceptance work before release. Keep earlier gaps, including real login-launch and native Trash/permission acceptance, visible.
2. Preserve the existing architecture and functionality. Make targeted changes rather than an unsolicited rewrite or broad code reorganization.
3. Keep the Intel ONNX Runtime 1.23.2 compatibility change until a replacement is explicitly justified and validated with both pinned image and text models. Verify other platforms when dependency changes affect them.
4. Work on development branches with isolated test builds/data. Do not replace or modify the user's working Orchard installation automatically.
5. Originals remain read-only by default. The explicit, confirmed duplicate/selection/folder Trash workflow is the approved exception; it does not authorize background deletion or permanent deletion.
6. Merge, installation/replacement, release publication, personal-photo access, and consequential file actions require the relevant explicit user authorization. Saving this roadmap does not authorize those actions.
7. Keep development automation separate from the photo app. Use the existing local Codex/ChatGPT setup within plan limits; do not introduce paid APIs, paid runners, or extra-cost services without approval. Batch routine implementation, checks, and reporting to minimize manual handoffs.
8. Maintain progress against concrete requirements and evidence. Separate implemented, tested, shipped, and unverified work. Do not invent an overall completion percentage or count existing features as newly delivered.
9. Keep remaining limitations documented and distinguish generated-data tests from representative-library and real-desktop acceptance.

## Current execution order

1. Review the Phase 5 search implementation and Phase 6 Intel DMG, manifests, checksums, and test reports.
2. Complete remaining representative-library and native desktop acceptance, including Trash recovery and permission prompts, with the applicable authorization.
3. Validate the optional launch-at-login setting with a real logout/login before calling the original plan fully complete.
4. Approve merge, installation/replacement, and release publication separately.

## Progress summary

| Phase | Status |
| --- | --- |
| 1. Native Intel Mac application | Substantially implemented and tested; remaining items listed above |
| 2. Intel performance | Baseline, controls, and generated 10,000-image scanner/browser checks verified; representative-library acceptance remains |
| 3. Modern photo-management UI | Sorting, previews and combined-folder browsing implemented for review; representative-library/native acceptance remains |
| 4. Duplicate management | Review/confirmation/journal implemented; native Trash and representative-library acceptance pending |
| 5. Smarter local search | Combined ranking, metadata filters, suggestions and saved searches implemented for review; representative relevance evaluation pending |
| 6. Distribution | Final Intel review DMG and isolated setup/upgrade/rollback validated; fresh physical-Mac/Gatekeeper and release acceptance remain |

Update this file as evidence changes. Scope changes must be explicitly approved by the user and recorded here; do not silently replace this plan with a different one.

## Review checkpoint — 2026-11-10

The user approved a closer Google Photos browsing/selection flow and opt-in local People grouping. The selection pass adds thumbnail checkmarks, Shift-click ranges among loaded photos, a top selected-count toolbar, and visible folder-wide selection before Trash review. The previous “Review all photos in this folder for Trash” command has been replaced. Existing native Trash verification/journaling is retained.

People grouping was approved at this checkpoint and implemented in the 2026-11-11 follow-up below. It requires detection, alignment, local face embeddings, editable groups/names, opt-in/pause/clear controls, licensing and Intel validation. Pet grouping, cloud backup/sharing, advanced AI edits, and Locked Folder are not implemented. No installed app or personal-photo data has been modified.

## Preview follow-up — 2026-11-11

Small originals keep their native display dimensions in the gallery, and rows containing only small images stay compact. Tiny tile selection controls leave the photo centre available for opening. The viewer starts with details collapsed, uses a dark photo stage, animates from the thumbnail where available, fades between images, and fades on close. Reduced-motion preference bypasses transitions. Build, ESLint and TypeScript checks pass. Browser regression covers 48-pixel originals, selection, preview navigation and details controls. The People implementation and Intel validation are recorded below. The earlier DMG predates these changes.


## People implementation — 2026-11-11

The approved local People feature is implemented. The sidebar opens a dedicated People page with circular face portraits, names and photo counts, a person gallery, editable names, group merging, individual-face separation and false-detection dismissal. Named people can be found using `person:"Name"` in the main search. The layout follows the supplied Google Photos reference and adapts to narrow windows.

Processing is opt-in per library. Setup downloads approximately 39 MB of hash-verified YuNet and SFace models. Detection, alignment and embeddings run locally through the existing Intel ONNX Runtime 1.23.2 dependency, with two CPU threads and one image processed at a time. Work yields to scanning and visual indexing. Pause/resume and per-image checkpoints preserve progress across restarts. Explicit confirmed clearing removes this library's face crops, embeddings, names and groups and turns processing off. An incompatible model version preserves existing data and requires explicit clearing before re-enabling.

Validation includes 112 focused Python tests, frontend lint/type/build checks, responsive People browser coverage, real inference and named-search checks using two public OpenCV sample images, and a 50-image public-sample-variant Intel workload. The workload completed in 7.46 seconds including pause and restart, with gallery API median 4.44 ms, p95 5.72 ms and sampled peak server memory 169.76 MB. [Inference report](docs/benchmarks/2026-11-11/people-inference.json) and [performance report](docs/benchmarks/2026-11-11/people-performance.json) record the scope and limitations.

Representative-library accuracy, large People collections and native user acceptance remain open. Automatic grouping is conservative and can miss or split matches. Correction controls are part of the delivered workflow. Pet grouping and the other previously excluded features remain outside this implementation.


The final performance follow-up keeps model sessions unloaded when naming or correcting completed groups and skips model loading on scans with no pending photos. A dedicated regression test verifies that naming does not restart processing. Eight People tests pass. GitHub CI also validates the complete platform suites, lint, web build and browser flow. Native Trash simulation runs on supported POSIX test platforms, while Windows retains coverage for the other features and the browser checks its available folder-reveal action.


## Review fixes — 2026-11-11

The user requested direct face naming/matching, prompt updates for new downloads, and the right-hand preview details/duplicate information. Each detected face now has **Name or match person**, opening a portrait-and-name picker for existing groups or a new name. Group-level **Same person? Merge groups** uses the same visual picker. Assignment updates the existing face record and invalidates person-photo caches.

Regular-folder monitoring now probes directory metadata between periodic full reconciliations, debounces changes, discovers newly created subfolders, and retries incomplete downloads after their file metadata changes. Continuous additions have a bounded debounce, and the index directory is excluded from probes. Probe frequency adapts to the cost of checking large/slow folder trees. The generated-file normal-entry test observed 0.951 seconds for a new image, 2.067 seconds after a partial download completed, and 1.995 seconds for a new subfolder. These measurements cover a small local generated library. Apple Photos retains periodic reconciliation.

Preview details now open by default. File metadata and exact-duplicate locations are visible without expanding another disclosure, alongside the existing near-duplicate previews. The animated dark viewer and native-size small-image rendering remain available. Browser tests cover default details, exact duplicate locations, individual face assignment/new-name submission, group matching, and responsive layouts. Focused Python regression and lint/build checks pass. A new Intel review artifact is required for these changes.


The follow-up catches downloads that finish before the next metadata probe by comparing their current metadata with the failed scan's recorded size and modification time. A regression test covers this timing window. The final generated-library check observed a live gallery refresh in 3.107 seconds without reloading the browser. Its API checks measured 3.309 seconds for a new image, 6.93 seconds after download completion, and 2.792 seconds for a new subfolder during concurrent validation. The updated folder-update report records these results.


## People naming and indexing follow-up — 2026-11-12

The user reported missing assignment feedback after naming, unsorted named/unnamed people, and naming that left matching photos in separate groups. Face cards now show the assigned name and a checkmark. The person picker marks the current person. Named groups are alphabetized in both views with unnamed groups last. Naming an unnamed detected group defaults to all photos in that group. Reusing a normalized existing name combines its groups and returns the canonical person ID, keeping the selected gallery synchronized. Named-group corrections default to an individual face, with an explicit whole-group option. Manually separated groups remain separate unless the user names or matches them together.

Late status responses are prevented from reverting newer names or folder selections. Member refreshes are canceled/reissued after assignment changes. Browser regressions use actual People API actions against synthetic face rows, including delayed older responses, alphabetical order, selected-state feedback and group-name reuse.

The first performance changes use FIFO compute turns for each visual batch and each People image. Visual pause/checkpoint waits occur outside the shared compute turn. Face session creation waits for a turn after downloads complete. The fixed 50 ms per-image People sleep is removed, while face inference retains its two-thread runtime configuration. Checkpoints, cancellation, hashing and model identities are retained. A deterministic test proves People can progress while visual indexing is paused and receive a turn between visual batches.

All 254 Python tests and browser smoke passed, as did build/lint/type checks. A single preliminary 50-image public-sample comparison measured 8.853 seconds for the previous bundled build and 5.514 seconds for the development source, including pause/restart. Sampled peak CPU rose from 91.5% to 146.2%, while gallery API p95 was 8.17 ms and 6.96 ms respectively. This uses small public-image variants and different Python patch versions, so it is a smoke comparison. Final packaged comparison and representative-library throughput/accuracy acceptance remain to be recorded. [Baseline](docs/benchmarks/2026-11-12/people-scheduling-baseline.json) and [source candidate](docs/benchmarks/2026-11-12/people-scheduling-source.json) contain the results. The [research report](<reports/Faster Orchard indexing on Intel Macs.md>) provides the remaining experiment plan.

## Approved collection update — 2026-11-26

The user requested Select all / Deselect all in People possible matches and an automatic Documents category for photos of paperwork. Select all applies to the displayed batch (up to 24 groups); only Add selected saves assignments. Exact saved-name results continue to use assigned faces, not document text.

Documents reuses the current SigLIP 2 image embeddings, with contrasting paperwork and non-paperwork descriptions. Classification runs locally on opening the collection, caches results against the embedding matrix and updates when indexed images change. It does not add a second image-decoding/indexing pass or a model dependency. Results are conservative automatic suggestions, not OCR or PDF/Word-file indexing. Existing visual indexing must be enabled; setup, progress, errors, retry, pagination and normal image previews are provided.

The real model identified generated receipt, certificate and letter samples and excluded generated website and landscape samples. This small synthetic check is not a representative accuracy benchmark. Broader real-library document accuracy remains a review item. The affected catalog, visual-index, document and People backend suites passed (101 tests). Collection UI and batch-selection browser validation are recorded with the delivery evidence.

## Approved development workflow — 2026-11-27

The user requested a work plan, appropriate development tools, and small project-specific helpers. This changes development tooling first; installed-app changes remain separately tested in-place updates.

| Order | Workstream | Deliverable and acceptance | Status |
|---|---|---|---|
| 1 | Reproducible development | Storybook + MSW scenarios for People and Documents; focused real-backend workflow commands; axe accessibility check; read-only development doctor. Verify tools with generated data and keep them out of app packaging. | Installed and validated locally; hosted CI passed |
| 2 | Collection correctness | Reproduce then fix collection preview Next/Previous and pagination resets during People/document indexing. Tests must cover more than 80 photos, updates while browsing, loaded pages and the active photo. | Implemented and validated locally |
| 3 | Performance | Measure first and cached Documents loads, then evaluate a validated persistent text-feature cache and collection-query cost. Compare on the same Intel workload; retain index invalidation and avoid another image-processing pass. | Implemented and measured locally |
| 4 | UI refinement | Review isolated loading, empty, error, selection and narrow-screen states; add stable visual baselines once behavior is accepted. Adopt new UI primitives only for a demonstrated need. | State fixes installed; Mac/Linux references reviewed; final hosted comparison passed |

Storybook and MSW supply controlled scenarios, not proof of backend correctness. Real API and database tests remain necessary. Playwright traces should accompany failures. axe catches common automated accessibility failures; manual keyboard and screen-reader checks remain separate. The existing broad smoke test stays as integration coverage while focused workflows are introduced.

Useful small tools: the development doctor checks runtime/dependency availability and optionally probes the local API, catching the static-preview-without-backend failure. Existing generated-library fixtures should be reused for pagination and indexing benchmarks. A saved-assignment consistency checker and a repeatable performance report command can follow when their target bugs are reproduced. They must default to isolated data or read-only inspection and never repair personal face assignments automatically.

Penpot remains optional for visual planning. shadcn/ui is deferred to avoid an unsolicited styling migration. No additional AI app builder, database replacement or production monitoring service is required for these tasks.

## Collection stability follow-up — 2026-11-27

People and Documents previews now navigate their own collection, load the next page at a boundary, preserve the active image by ID and scope near-duplicate requests to the collection. Search shortcuts close collection previews cleanly. Background index changes announce available updates without clearing the gallery, moving its thumbnails or discarding loaded pages. Explicit Refresh applies the new snapshot. Cursor pagination follows the last displayed image, preventing a new image inserted ahead of the current page from causing duplicate/skipped results.

Fixed public Documents prompt vectors are cached atomically under the model cache, keyed by model revision, text encoder/token settings and prompt text. Reads validate size, shape, finite values and unit norms; corrupted/mismatched caches are regenerated, and a read-only cache remains usable for the session. Reading a valid cache does not wait on the model's inference lock. This cache contains no personal image or face data. New and removed images still invalidate the classification matrix.

A same-catalog comparison in two fresh processes measured 6.6382 seconds without the prompt cache and 0.1868 seconds with it, with identical classifications and neither model loaded in the cached process. This is one local comparison, not an accuracy or throughput benchmark. [Measurement](docs/benchmarks/2026-11-27/document-cache.json). Representative accuracy and larger-library acceptance remain open.

Validation for this follow-up: 106 affected backend tests, four focused collection workflows, the broad browser smoke and two isolated component/accessibility checks passed; build, lint and TypeScript checks passed. The 85-photo regressions insert another photo ahead of the page cursor while a preview is open, navigate across the 80-photo boundary, verify the active photo and thumbnail position, preserve loaded pages through further polling, and apply an explicit refresh. The opt-in 10,000-photo browser check remains separate and was not run in this follow-up.

## State recovery follow-up — 2026-11-27

The next UI-refinement pass fixes People request recovery before visual baselines. Failed suggestions now show an error and Retry matches rather than indefinitely saying Checking saved faces. People state-fetch errors have their own Retry People action and clear after successful retry or polling, without hiding errors from other actions. First-load photo requests show a loading status. Generated scenarios cover both recovery paths. Narrow-window checks cover selection, assigned-person indication, picker overflow, Escape/focus return and automated accessibility at 320, 375, 414 and 768 pixels.

The layout and styling system are retained. Documents' complete state review and visual baseline approval remain open; this follow-up does not mark the entire UI-refinement workstream complete.

## Documents state and visual follow-up — 2026-11-27

Documents now explains paused or failed indexing while keeping previously found results available. Refreshing an empty collection no longer announces an empty result until the new request finishes. Setup errors remain local to setup and do not leak into an indexed gallery. Controlled checks cover loading, empty, setup, preparing, paused, request failure/recovery, setup failure/retry, partial paused/failed indexing, and empty-result refresh. Narrow-window accessibility checks use 320 pixels; People selection/picker coverage retains 320/375/414/768 pixels.

Seven Mac visual references were inspected and reproduced without updates: Documents setup/loading/empty/error/partially paused/results and People selection. Seven separate Linux references were captured and inspected from GitHub; CI never automatically approves replacements. The commands and review policy are documented in tests/components/README.md.

The broad browser smoke and four real-backend workflows passed locally, and the app build passed. An existing folder test deadlock was fixed: its deliberately held status response is released before waiting for a scan's final count. Component/workflow CI steps run independently after earlier failures so diagnostics and visual references remain available. No recognition algorithm, dependency, runtime requirement or photo data changes are included.

Installed source `5341ad7` was verified in place: all 2,887 saved data files and named assignments preserved, catalog integrity and saved-name/gallery equality passed, 36 manifest hashes checked, and native Documents loaded successfully. Later baseline/test/documentation commits do not change installed application code. Final screenshot comparisons use the reviewed references; user acceptance and the broader accuracy/scaling items remain separate.

## Background recognition architecture review — 2026-11-27

The [architecture proposal](docs/architecture.md) and [detailed design](reports/Orchard%20background%20recognition%20architecture.md) refine Phase 2 performance and Phase 3 interactions while preserving all six original product phases. They specify automatic processing after one-time setup, app-global CPU/RAM/I/O admission, bounded job/decode/vector/page work, durable stage publication, SQL collection pagination and preservation of user identity decisions. Existing threads are the first implementation adapter; one owned recognition process and memory-mapped vector segments are benchmark-gated options. The proposal retains SQLite, current models, Intel ONNX compatibility, intact originals and Quit stopping app-owned work. It is not an implemented runtime change.

Final CI run [45983377835](https://github.com/mpMohAn/orchard-photos/actions/runs/45983377835) passed all seven checks for source `4083072`, including the reviewed Linux visual comparisons. Representative performance/recognition accuracy, native permissions and fresh-Mac release acceptance remain separate. This architecture review changed documentation only; no installation or personal data was changed.

## Architecture milestone 1 — 2026-11-29

Implemented development-only recognition validation: an explicit-catalog read-only
assignment/gallery/saved-name checker across all pages, plus a stage-separated
face scorecard with an optional offline runner using current models and grouping
code in a disposable catalog. Generated operation replay and injected stale,
missing, foreign and broken-page cases validate the diagnostics. The commands and
limits are in [recognition validation](docs/recognition-validation.md).

This establishes measurement infrastructure; it does not establish representative
recognition accuracy, implement the proposed decision journal/resource coordinator,
or change production matching, storage, requirements or the installed app.

The first hosted tooling run exposed an existing folder-switch blank-window crash:
response-body cancellation was converted to null, which reached the timeline.
The shared request helper now preserves AbortError and reports unreadable success
responses; the timeline ignores canceled completions. Nine focused workflows,
including an injected timeline-body abort, verify the fix. Runtime matching and
stored identity data are unchanged. This small runtime fix is delivered separately
from the development-only tools.

## Architecture milestone 2 — saved People decisions

Implemented additive assignment provenance, persisted “Not sure” suggestions and a
bounded correction journal with conflict-aware Undo. Existing assignments remain
unchanged by migration. The journal stores affected row deltas rather than complete
catalog snapshots; explicit face-data clearing removes its retained artifacts.
See [saved People corrections](docs/people-decisions.md) for transaction, retention
and conflict behavior. Resource admission and bounded collection work remain the
next architecture milestone; representative accuracy and native shutdown acceptance
remain open.

## Architecture milestone 3 — conservative background People grouping

Implements a versioned, disk-backed diverse reference bank (16 examples/person),
resumable 128-face rebuild pages, bounded cosine comparisons, stricter automatic
assignment and persisted reconsideration of unnamed groups. Named identities,
confirmations, separations, deferred suggestions, same-photo contradictions and
Undo holds are protected. Unconfirmed incoming matches cannot teach a named
identity and grow a chain of incorrect assignments. Weak cases remain reviewable.

One encoder-owned compute queue now spans libraries, model loading, semantic/face
inference and matching, with foreground priority and background fairness. Manual
suggestions stream all exemplars without holding the People mutation lock.
[Background People grouping](docs/background-people.md) states the implementation,
provisional thresholds and remaining limits. ANN search, full RAM/I/O budgets and
representative real-photo quality validation remain separate milestones.

## Architecture milestone 4 — measured Intel scan improvements

Installed background-recognition verification is complete for `15be286`: 1,005
existing face records, seven saved names and original face artifacts were preserved;
all 14 named-gallery/search comparisons passed, generated reference banks stayed
within 16 examples and grouping jobs completed. This is consistency validation,
not independent face-identity accuracy.

This milestone ports selected upstream scan scheduling and thumbnail encoding:
newest-first continuous worker refill, immediate first publication, bounded
one-second/128-record commits, WebP method 0 and an early approximately 300-image
search head start using our shared compute admission. Generated Intel before/after
measurements and reproduction are in [scan performance](docs/scan-performance.md).
Originals, current caches, People decisions and Intel requirements are preserved.
Representative recognition quality, preview gestures and native Quit acceptance
remain separate roadmap work.
