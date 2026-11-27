# Keep Orchard responsive during background recognition

**Design proposal, 27 November 2026.** Source reviewed: `4083072`. No runtime, installed application, personal library or requirement changes were made for this review.

**Orchard should discover and recognize new photos automatically after one-time setup, while keeping browsing independent of recognition progress. Much of that background behavior already exists.** The important revision is one authority for resource admission, bounded storage/query work, durable stage completion and preservation of user identity decisions. Today, processing batches are bounded, but a page request or vector-cache refresh can still materialize an entire collection. Dividing originals into chunks or adding model workers would not address that gap. Keep originals intact and retain SQLite; distinguish small work records, decoded-image memory, vector blocks and browser pages. Introduce the revised contracts incrementally, then compare the current thread-based implementation with one app-owned recognition process. All numerical budgets below are starting experiments, not measured improvements or release guarantees.

## Background recognition needs one resource owner

### Automatic work already exists; setup and identity decisions remain meaningful

`Library.scan()` starts visual indexing when its model is downloaded and starts the People worker after scanning. People requires a compatible model, enabled consent, an unpaused library and an available worker. The current watcher probes folder metadata, waits for stability and reconciles changes. Therefore, users do not need to select every image for recognition today; the product change is a clearer persistent analysis policy and predictable sharing of resources. ([Library orchestration](../server/library.py#L93), [People eligibility](../server/faces.py#L144), [watcher](../server/watcher.py#L52))

The intended normal flow is **add a source once → see a basic gallery → process eligible new/changed content automatically → publish results progressively**. Accepting the initial model download and enabling People once remain explicit choices. Existing disabled or paused choices must survive updates. Similarity cannot supply a real-world name by itself: the user names an identity, confirms uncertain matches and corrects mistakes; later processing can use those saved examples. Exact saved-person searches continue to use assigned faces, independently of filename or text evidence.

“Background” initially means Orchard is open, including minimized or unfocused. **Quit/window close should continue to stop app-owned workers and the server**, preserving the existing lifecycle. An optional service that continues after Quit would require its own visible on/off state, single-instance ownership, OS registration, shutdown and upgrade tests. It is a separate future feature, not an incidental consequence of this proposal. Apple likewise distinguishes discretionary app work from ongoing background services. ([Current cleanup](../server/api.py#L719), [Apple discretionary work](https://developer.apple.com/library/archive/documentation/Performance/Conceptual/power_efficiency_guidelines_osx/DiscretionaryTasks.html), [Apple ongoing processes](https://developer.apple.com/documentation/appkit/managing-ongoing-background-processes-in-your-mac))

| Concern | Current implementation verified in source | Proposed revision |
|---|---|---|
| Compute admission | Per-library FIFO `InferenceQueue`; visual/People/grouping share turns | App-wide coordinator covering foreground model requests, old/new libraries, decode and derived computations |
| Scanner | Up to eight decoder threads, 48-file batches, nominal 1 GiB decode reservation | Stream descriptors; admit decode by estimated bytes and CPU/I/O headroom; handle oversized inputs explicitly |
| Visual inference | Up to 16 photos per batch; shared encoder lock also used by queries | Adaptive short batches with foreground priority and bounded native thread pools |
| People | One-photo inference/commit; waits during scan/layout; worker owns face encoder lifetime | Fair service between visual and face jobs; retain durable per-photo outcomes and explicit decision precedence |
| Page retrieval | `after` cursor resolves against all matching rows loaded/sorted in Python | Indexed SQL keyset/projection queries with a defined published generation |
| Vector refresh | Fetch all BLOBs and stack a replacement matrix | Bounded reads/scoring or incremental single-owner snapshots; mmap segments only if measurement justifies them |
| Documents | Classification in 256-row compute blocks over the loaded matrix; results cached in memory | Incrementally publish membership from new/invalidated embeddings; opening Documents reads membership |
| Recovery | Persisted vectors and processed-face markers, cancellation/generation guards | Durable stage jobs, leases, classified failures and idempotent result publication |

The current queue, scanner reservation, full-vector reload and paging behavior are visible in [indexing.py](../server/indexing.py#L55), [scanner.py](../server/scanner.py#L35), [semantic.py](../server/semantic.py#L434), [embedding refresh](../server/semantic.py#L498), [Documents computation](../server/semantic.py#L520) and [collection queries](../server/library.py#L190). An 80-photo response is currently a bounded response, not proof of a bounded database/materialization path.

### Five logical owners hide scheduling and representation

These are ownership contracts within the local application, not a requirement for five new classes, services or processes. Keep code that shares storage-format knowledge together. A caller should not need to manage another owner's locks, rollback, model initialization or cleanup.

| Owner | Responsibility hidden from callers | Illustrative contract and invariant |
|---|---|---|
| Native shell and UI | Window lifetime, source access, user intent, gallery/preview state | `open_library`, `submit_decision`, `read_progress`; never wait for a whole recognition pass to browse |
| Catalog | Content/source identity, authoritative user decisions, migrations, serialized writes and publication | `publish(result, expected_versions)`; results and completion commit together or neither does |
| Work coordinator | Admission, fairness, resource reservations, leases, retries and cancellation | `request(stage, content_id, versions)`, `pause`, `cancel_library`; bounded outstanding work across the app |
| Recognition runtime | Verified model files, provider/session configuration, input representation, inference and residency | `run(task_descriptor)` returns version-tagged output; one authority owns live sessions |
| Query service | Stable collection pages, ranking, generation/cursor rules and bounded result caching | `page(scope, cursor, limit)`; read paths do not run maintenance or initialize an entire recognition pipeline |

A practical target topology is shown below. First implement the contracts with existing threads; introduce the child-process boundary only after comparing responsiveness, total memory and packaging/recovery costs. WebKit already has OS-managed subprocesses, so this is not a claim that the entire application has only two processes.

```mermaid
flowchart TB
    UI[Native window and React interface]
    API[Local API and query service]
    CAT[Catalog owner and serialized publication]
    DB[(Local SQLite catalog)]
    GOV[App wide work and resource coordinator]
    IO[Bounded discovery hash and decode work]
    WORK[One owned recognition runtime]
    CACHE[Versioned artifacts and model files]
    SRC[Original folders or Photos provider]
    UI -->|pages details and user decisions| API
    API -->|bounded reads| DB
    API -->|commands| CAT
    CAT -->|short transactions| DB
    CAT -->|durable pending stages| GOV
    GOV -->|CPU memory and I O permits| IO
    GOV -->|priority and bounded task descriptors| WORK
    SRC --> IO
    IO -->|complete staged artifacts| CACHE
    IO -->|version tagged results| CAT
    WORK -->|version tagged results| CAT
    WORK -->|verified weights and input artifacts| CACHE
    API -->|cached thumbnails and previews| CACHE
    API -->|interactive encoding request| GOV
```

The proposed recognition process owns live visual, text and face sessions; the API does not duplicate them. IPC carries IDs, versions and artifact references, not full-resolution images or a full embedding matrix. Isolation provides a recovery boundary and can reclaim native allocations when a worker exits. It also adds startup/IPC overhead and can increase total RSS, so it is not an automatic memory optimization. Keep a tested thread adapter during migration.

## Smoothness depends on aggregate budgets and different chunk types

### Foreground work gets priority without starving recognition

Scrolling, metadata pages and cached previews must not wait behind a full scan or recognition run. User model queries go ahead of queued background inference. An already-running native call is indivisible unless the exact runtime supports and correctly implements cancellation; a priority queue cannot preempt it by itself. Small adaptive batches reduce that blocking interval. Apple describes priority inversion when urgent work waits on low-priority work, and ONNX Runtime distinguishes operator-level pools, graph-level concurrency and spinning. Limiting one Python thread does not limit every native pool. ([Apple QoS](https://developer.apple.com/library/archive/documentation/Performance/Conceptual/EnergyGuide-iOS/PrioritizeWorkWithQoS.html), [ORT thread management](https://onnxruntime.ai/docs/performance/tune-performance/threading.html))

| Workload | Admission and location | Concurrency/fairness rule |
|---|---|---|
| Paint, selection, navigation | Native/UI foreground | No recognition or scan loop on the UI thread |
| Metadata page, cached thumbnail/preview | API foreground | Bounded request pool; reserved decode/memory headroom |
| Text/image encoding requested by user | Recognition foreground queue | First claim after current indivisible compute task; measured wait time reported separately |
| Listing, hashing, stable-download verification | Background I/O | Overlap inference only within I/O and CPU budget; bounded open files and descriptor count |
| Thumbnail/metadata/orientation decode | Background decoder | Byte reservation before work; one oversized input at a time if it can be handled safely |
| Visual embeddings and face extraction | Recognition runtime | One heavy background compute token; alternate eligible stages rather than finishing every visual photo first |
| Documents, near-duplicate updates, face matching | Derived-work queue | Bounded vector blocks; coalesce repeated invalidations; expensive rebuilds are discretionary jobs |
| User naming/merge/reject and result publication | Catalog writer | User commands prioritized; short transactions; no inference, file decoding or IPC waits inside a write transaction |

Use aging or deficit-based service credits so sustained imports do not starve existing face jobs. During interactive use, spend less continuous time in background native calls; when idle and on power, larger batches can improve throughput if measurements support them. A new library cannot allocate a second full budget while the previous library's native call finishes. The coordinator owns an app-global budget and attaches library/generation identifiers to every permit and result.

The following settings are a **screening envelope**, not final defaults: one heavy background compute slot; two intra-op model threads, one inter-op thread and sequential graph execution; one or two background decoder jobs; a descriptor admission cap around 256; decoded/tensor handoff of one or two batches; and an initial 128–256 MiB background decoded-byte budget plus separate foreground headroom. Trial visual batches 1–4 during interaction and 8–16 while idle/plugged in. A target scheduling quantum around 250 ms is only an adaptation signal: a single photo can exceed it, so there is no 250 ms preemption guarantee. Verify all session options against shipped **Intel ONNX Runtime 1.23.2**, and bound NumPy/BLAS pools as well as ORT. Current face sessions already request two intra-op threads, one inter-op thread and no intra-op spinning; current semantic automatic mode can use runtime defaults. ([Face sessions](../server/faces.py#L63), [semantic sessions](../server/semantic.py#L187))

Wake the coordinator on work, completion, user activity and power-policy events. Avoid a new busy-polling loop for every stage. Battery/Low Power Mode and worsening thermal state should reduce or defer discretionary recognition; serious/critical pressure should checkpoint and pause it. Ordinary indexing should not prevent sleep. Apple exposes power/thermal guidance and a deferral signal for discretionary activity, but applying QoS to Python/native pools still needs a measured integration prototype. ([Power notifications](https://developer.apple.com/documentation/xcode/responding-to-power-notifications), [background activity deferral](https://developer.apple.com/documentation/foundation/nsbackgroundactivityscheduler/shoulddefer))

### A count limit is not a memory limit

| Chunk type | Contents and ownership | Bound to enforce |
|---|---|---|
| Job descriptors | IDs, stage, input/model versions, priority and retry metadata | Small pages from SQLite; never an unbounded queue of decoded photos |
| Source discovery | Directory/provider entries and scan-generation observations | Stream into staging; trial 100–500-row short catalog transactions |
| Decoded buffers | Pixels, orientation/resize intermediates and inference tensors | Shared byte budget across all consumers, with decoder scratch/headroom; not only a photo count |
| Inference output | A batch of visual/face features | Validated dimensions/version; trial visual batch 1–16, face checkpoint per photo |
| Vector scoring | Read blocks and bounded score/top-k state | Trial 256–4096 rows; no accidental all-pairs score matrix |
| Catalog publication | Output references, membership and completion rows | Row and elapsed-time cap; compute outside transaction |
| Browser pages | Metadata and visible thumbnail decoding | Current 80-item page can remain; backend query and browser retention also need bounds |

The scanner's nominal 1 GiB reservation currently clamps a single requested reservation to its limit. That limits competing work but does not make an oversized full decode fit in RAM. Require a separate oversized-input policy: shrink-on-load where supported, otherwise serialize within verified headroom or return a controlled item-level resource error. Decode once when bounded sharing is beneficial, but do not retain an original bitmap until every downstream stage is ready merely to avoid a second read. ([Current budget and decode](../server/scanner.py#L201))

### Model weights and live memory need separate accounting

Keep one verified, versioned disk copy of each model shared across libraries. Live memory includes weights, prepacked representations, allocator arenas, activations, decoded images, tensors, vectors, Python objects, SQLite caches and browser decoding. Multiple model sessions or processes can duplicate these. ORT documents arena retention and shared/native allocator mechanisms; the C API examples are not a ready-made Python integration. ([ORT memory guidance](https://onnxruntime.ai/docs/performance/tune-performance/memory.html), [allocator documentation](https://onnxruntime.ai/docs/get-started/with-c.html))

The raw-vector arithmetic below uses the current 768-dimensional visual float32 representation and 128-dimensional face float32 representation. It excludes models, crops, indexes, object overhead and decoder scratch. It is **not measured process RSS**. ([Visual shape test](../tests/test_semantic.py#L332), [stored embedding format](../server/semantic.py#L480), [face-vector validation](../server/faces.py#L285))

| Raw buffers | 10,000 photos | 100,000 photos | Calculation |
|---|---:|---:|---|
| One visual matrix | 29.3 MiB | 293.0 MiB | photos × 768 × 4 bytes |
| Fetched BLOBs plus replacement matrix | 58.6 MiB | 585.9 MiB | Two raw copies |
| Old matrix plus fetched BLOBs plus replacement | 87.9 MiB | 878.9 MiB | Possible three-buffer overlap during replacement; not a promised or observed peak |
| Face vectors at two faces/photo | 9.8 MiB | 97.7 MiB | photos × 2 × 128 × 4 bytes |

A 720×720 RGBA buffer is about 1.98 MiB. Sixteen 720×720 RGB images total about 23.7 MiB before other allocations; a 16×3×256×256 float32 input tensor adds 12 MiB. Consequently, batch count, model file size and Python heap measurements alone cannot establish that the app is light.

Retain sessions for a bounded import burst instead of reloading on every small arrival. Keep text encoding warm during interactive search, then trial a 60–120-second idle release with hysteresis and earlier release under memory pressure. Measure process-tree RSS and native allocations; deleting a Python reference need not return native high-water allocation to the OS. An isolated worker exit is the final reclamation boundary. Keep the Intel CPU baseline; GPU or precision/model changes require separate compatibility, relevance and migration experiments, not an assumed speedup.

## A stable catalog separates user decisions from generated output

### Keep originals intact and make the actual storage map explicit

The current macOS data root contains shared model files and global settings, with a separate library directory keyed by the sorted workspace root set. Each library has its catalog and generated caches. This is not a global catalog shared across all workspaces. Changes to source identity need careful migration because path/provider occurrence and photo content are different identities. ([Data root and workspace key](../server/api.py#L56), [workspace construction](../server/api.py#L132))

| Data | Current location/representation | Proposed ownership |
|---|---|---|
| Original photo | Folder/provider source; content identified by SHA-256 | Remains intact at source; recognition does not rewrite it |
| File occurrences and content metadata | `files` and `images` in `library.sqlite` | Stable source/asset identity distinct from content hash |
| Thumbnails | `thumbnails/<content-id>.webp`, maximum 720 px | Recomputable versioned artifact; disk files retained initially |
| Browser-compatible previews | `previews/<content-id>.jpg` when needed | Bounded cache with reference-aware cleanup |
| Visual features | float32 BLOB keyed by image/model | Versioned generated output behind one vector repository |
| Faces, crops and assignments | `faces` table; names in `people`; completion in `faces_processed`; constraints in `people_separations` | Preserve existing IDs; separate explicit decisions and anchors from model output |
| Models and public Documents prompts | Shared `models/` and versioned prompt cache | One verified disk copy; residency governed separately |
| Global settings | `indexing.json`, `workspace.json`, `recent.json`, `updates.json` | Small atomic settings; durable work state belongs with its catalog |

These paths and schemas are verified in [cache.py](../server/cache.py#L14), [scanner schema](../server/scanner.py#L266), [semantic schema](../server/semantic.py#L357), [People schema](../server/faces.py#L136) and [Documents prompt cache](../server/documents.py). No personal catalog was opened for this architecture audit.

SQLite remains the default. WAL permits concurrent readers with a writer on the same host, so keep the catalog in local application data even when originals reside on removable/network storage. Current connections have a 30-second busy timeout and context-managed commit/rollback; foreign-key enforcement and checkpoint policy are not explicitly configured by that helper. Add constraints only after checking existing data and deletion semantics. Monitor writer wait, WAL growth and checkpoint time; ordinary preview requests must not run blocking truncate checkpoints. Use SQLite's backup API for a live backup instead of copying only the main file while a WAL contains changes. ([SQLite WAL](https://sqlite.org/wal.html), [foreign keys](https://sqlite.org/foreignkeys.html), [online backup](https://sqlite.org/backup.html))

### Add durable ownership without migrating everything at once

The schema below is an interface-level target, not a command to create every table before improving the app. First add durable stage jobs and explicit versions inside the existing catalog; deepen identity and membership structures where a migration or bounded-query implementation needs them.

| Record | Essential fields | Required invariant |
|---|---|---|
| Source | Stable source ID, provider/volume identity, locator/bookmark, availability, successful scan generation | An unavailable source is not a deleted source |
| Asset occurrence | Asset ID, source ID, provider asset ID or relative locator, fingerprint, content ID, last observed generation | Two paths can reference one content object; changed bytes create a new content version |
| Content | Content hash, dimensions/MIME, metadata revision | Binary identity is independent of a person name or current mounted path |
| Artifact | Content ID, kind, producer/model/preprocessing version, path/BLOB reference, checksum, readiness | Readers only see complete, validated output |
| Stage job | Unique input/stage/version key, dependency, priority, state, lease owner/expiry, attempts, retry time, error class | Retrying a job cannot publish duplicate or stale output |
| Person and face anchor | Stable person/face IDs, canonical merge alias, label revision; content ID, box/landmarks and detector provenance | Existing names and face IDs survive cache rebuilding |
| Assignment and decision | Anchor/person IDs, origin/revision; explicit assign/merge/reject/separate/ignore event | Explicit user decisions outrank inferred proposals |
| Recognition run | Producer/input/parameter versions, run and published generation, coverage | New model results cannot mix silently with an incompatible embedding space |
| Collection membership | Collection/content IDs, generation, effective sort key | A bounded query reads a coherent published membership |

Current face rows lack explicit confirmed-versus-inferred provenance. Migration must therefore preserve every existing assignment conservatively rather than guessing which old rows are disposable. Preserve names, merge aliases, rejections, ignored detections and separations as authoritative decision records. A new detector can produce different boxes or IDs: retain old anchors and mark ambiguous reattachment for review instead of promising automatic transfer or silently reassigning faces.

Do not introduce one database per arbitrary number of photos. That creates cross-database identity, transaction and recovery obligations without eliminating the observed full-array query work. First expose stable source IDs inside existing libraries. A later stable library UUID/source-set registry can replace root-set hashes only with explicit import/merge rules and round-trip validation; this proposal does not merge unrelated libraries automatically.

### SQL pagination and vector storage solve different problems

For People and Documents, build/query published membership with indexes matching collection, generation and ordering. The proposed `effective_date` must be a stable, non-null UTC value, using a persisted fallback when capture time is absent. Canonical content-ID comparison must use the same ordering/collation in cursor encoding, the predicate and the matching index. A descending date/ascending content-ID page uses a mixed-direction predicate such as the following; a simple tuple `<` comparison is not equivalent.

```sql
SELECT content_id, effective_date
FROM collection_membership
WHERE collection_id = :collection
  AND generation = :generation
  AND (effective_date < :last_date
       OR (effective_date = :last_date AND content_id > :last_id))
ORDER BY effective_date DESC, content_id ASC
LIMIT :limit;
```

An opaque cursor carries the collection/filter/sort fingerprint, published generation, last sort key and expiry. Retain membership generations for a bounded reader lifetime, or return a recoverable refresh-required response when an old generation is unavailable. A high-water revision alone does not preserve old pages if updates/deletes reorder their membership. Avoid long-lived SQLite read transactions for browsing; they can obstruct WAL reset. The client can retain its current gallery while offering explicit Refresh. Document membership should be updated from new or invalidated vectors in background, so opening the collection does not require a full classification pass. Simply adding `LIMIT` to the existing full window-function query is not a demonstrated optimization. ([SQLite scrolling windows](https://sqlite.org/rowvalue.html#scrolling_window_queries), [current query path](../server/library.py#L260))

For exact visual search, the proposed query service owns ranking semantics and result cursors, while admitted block scoring shares the coordinator's native-compute budget with other heavy work. First compare bounded BLOB reads/scoring with an incremental single-owner matrix snapshot. Avoid repeated `fetchall` plus `stack` replacement and use explicit stage generations for invalidation. If the recognition worker process is introduced, it owns the vector repository and live model sessions; the API receives bounded result IDs/scores rather than loading a second full matrix. The logical query-service contract can delegate scoring across that boundary without duplicating vector state. Bounded top-k scores can support a top-results API; an all-results UI needs a separately defined bounded/expiring result snapshot so optimization does not silently truncate its semantics.

Only if memory/copy time remains the measured bottleneck should the vector repository use immutable memory-mapped segments. A trial 4,096×768 float32 segment is 12 MiB raw. SQLite would map content/model to segment/row, with shape/version/checksum in a manifest. Publish complete files before committing manifest references; never overwrite an active mapping in place. Defer old-segment removal until current readers release it, including Windows open-file lifetime. Mapping does not guarantee low RSS: touched pages, operations that allocate arrays and full scans still consume memory/bandwidth. ([NumPy memmap](https://numpy.org/doc/stable/reference/generated/numpy.memmap.html))

Keep content-addressed thumbnail files initially. Fan-out directories, packed caches or BLOB migration are later I/O experiments. SQLite's small-BLOB study demonstrates workload-dependent tradeoffs, not proof that moving Orchard's thumbnails into a database is faster. ([SQLite BLOB/file study](https://sqlite.org/fasterthanfs.html))

## Durable publication makes interruption a normal event

### The pipeline publishes useful work before the whole library finishes

```mermaid
flowchart LR
    SOURCE[Source change]
    SETTLE[Coalesce and verify stable input]
    CATALOG[Commit metadata and thumbnail]
    GALLERY[Gallery can display photo]
    VIS[Visual embedding job]
    FACE[Face extraction job if enabled]
    DERIVED[Documents duplicate and match jobs]
    PUB[Publish versioned membership]
    SOURCE --> SETTLE --> CATALOG
    CATALOG --> GALLERY
    CATALOG --> VIS
    CATALOG --> FACE
    VIS --> DERIVED
    FACE --> DERIVED
    DERIVED --> PUB
```

A source enumerator streams observations into scan-generation staging in short transactions. It reconciles only successfully listed sources/subtrees. Repeated events coalesce by a unique key such as `(library, content, stage, input-version, producer-version, parameter-version)`. The coordinator claims bounded descriptors; workers perform decode/inference outside transactions and return version-tagged results. A single catalog writer or serialized publication owner validates input and user-decision revisions, commits output plus completion together, then emits the visible revision. Current vector batches and per-photo face completion already provide useful durability foundations. ([Current visual commit](../server/semantic.py#L480), [current face commit](../server/faces.py#L217))

```mermaid
stateDiagram-v2
    [*] --> Discovered
    Discovered --> AwaitingStableInput
    AwaitingStableInput --> Ready
    Ready --> Leased
    Leased --> Running
    Running --> StagedResult
    StagedResult --> Done: validated atomic catalog commit
    Ready --> Deferred: pause power or resource policy
    Deferred --> Ready: eligible again
    Running --> RetryAt: transient failure or lost worker
    RetryAt --> Ready: retry time and source eligible
    AwaitingStableInput --> Blocked: source or permission unavailable
    Blocked --> Ready: source or permission restored
    Running --> Failed: permanent failure or retry limit
    Leased --> Ready: lease expires
    Running --> Obsolete: input or library generation changed
    StagedResult --> Obsolete: stale result or decision revision
    Done --> [*]
```

Execution is at least once, with **idempotent publication**, rather than a claim of exactly-once computation. Heartbeats renew leases; an exited worker's expired leases become eligible again. Attempt/error state distinguishes a corrupt format, permission denial, model download failure, disk-full and temporarily unavailable source. A successful zero-face result is completed work, not a missing result. One failed photo cannot stall the queue.

| Boundary | Safe behavior required |
|---|---|
| Before compute | Claim a bounded lease and capture input, library, model and user-decision revisions |
| Artifact staging | Write a temporary complete file, validate checksum/shape/version, then publish its final name |
| Catalog commit | Validate current revisions; atomically add ready artifact/membership and mark job complete |
| Notification | Advance visible revision only after commit; progress is derived from durable completed/eligible stages |
| Stale output | Discard or reconcile it; never overwrite a newer photo or explicit user decision |
| Pause | Stop new claims; yield after the indivisible task and short commit; retain completed work |
| Library switch | Revoke old-generation admission; old native call can finish, but stale publication is rejected and its resource permit is released |
| Quit | Stop admission, request checkpoint, finish/roll back short publication, wait a bounded grace period, stop owned worker/server |

An atomic rename prevents readers seeing a partial cache file, but strict power-loss durability also requires an explicit file/directory synchronization policy. A crash after final-file creation but before catalog commit leaves an unreferenced artifact for later cleanup; a committed reference must never point at an incomplete file. Garbage collection must be reference- and generation-aware, with a grace period and reader lifetime. Deleting an artifact before a transaction that still references it commits is unsafe.

An unplugged drive or unlisted subtree retains unavailable assets and blocked jobs. Only an authoritative completed scan or explicit user Trash command can mark an occurrence missing/trashed. Keep user decisions and Trash/undo journal mappings independently of immediate cache eviction. Two byte-identical copies are two source occurrences sharing content; removing one does not remove the other's content or identity decisions. The current scanner already avoids removing missing paths under unlisted directories and aborts fully unreachable scans; retain those protections. ([Current source/cleanup handling](../server/scanner.py#L281), [reference cleanup](../server/scanner.py#L382))

### Migrations preserve user work before changing representation

Use an online backup and schema compatibility check, add tables without changing existing IDs, then copy/compare names, assignments, exclusions, separations and content identities. Generated/copied fixtures prove the migration before an authorized real-library update. Run old/new reads in comparison mode, including exact saved-name gallery equality, before switching repository implementations. Retain a rollback bundle/data compatibility route or explicitly version-gate older apps that cannot understand the new schema. Model upgrades publish a new recognition generation beside the old one; they do not reuse incompatible vectors or require clearing names. Unmappable old face anchors remain preserved with an unresolved-review state.

## Measurements decide the implementation sequence

### Establish common-path evidence before adding another process

No fresh representative CPU/RSS, lock-wait, thermal, disk or recognition-accuracy benchmark was run in this review. The raw-memory calculations and initial resource settings are design inputs. Previous small/generated experiments inform test design but cannot establish sustained mixed-library performance. Preserve the current models and compatible Intel runtime while measuring scheduling/storage changes so accuracy changes do not confound the comparison.

Add correlated stage spans for queue wait, input count/bytes, listing/hash/decode/inference/matching/commit duration, writer wait and publication revision. Default logs should omit personal paths, names, crops and vectors. Measure the whole process tree, including native allocator and WebKit costs, not only Python heap or HTTP duration. ORT profiling and Apple Instruments can help distinguish actual compute from waiting. ([ORT profiling](https://onnxruntime.ai/docs/performance/tune-performance/profiling-tools.html), [Apple hang analysis](https://developer.apple.com/tutorials/instruments/getting-started-with-hang-analysis))

| Test/load | Measures | Required correctness or acceptance evidence |
|---|---|---|
| Idle versus active indexing, same mixed slice | Cached page/preview p50/p95/p99; input-to-paint; query wait/service | No foreground whole-library scan/init; target calibrated to baseline, with missed-target traces |
| Cold process, cold sessions, warm models/caches separately | First tile, first searchable photo, first People group, stage throughput | Report setup/download separately; completed output visible progressively |
| 10k then 100k generated catalogs plus representative codec samples | RSS/peak buffers, WAL/disk bytes, page latency, vector refresh | Page/query memory bounded independently of result count; actual models tested on a realistic smaller slice before scaling |
| Sustained plugged-in and battery/thermal runs | CPU-seconds/photo, thermal state, energy, throughput | Coordinator adapts without starving faces or preventing sleep |
| Arrivals of 1/20/100 files and incomplete downloads | Discovery delay, first-result delay, redundant work | Stable-input checks, event coalescing and existing-result preservation |
| Pause, Quit, worker crash and expired lease at every boundary | Resume work, pending count, publication validity | No partial outputs, lost completion or duplicated authoritative assignments |
| Rename, replaced bytes, exact copies, source unplug/replug | Asset/content identity and cleanup | Offline is not deletion; stale output rejected; remaining copies keep references |
| Naming/merge/reject during processing and library switches | Assignment revision and retrieved image-ID sets | User decisions survive; exact name, person filter and gallery agree across pages |
| Corrupt/huge/tiny/rotated/alpha images, zero/many faces | Per-item status, decode memory, recognition quality | One failure does not block later work; no unsafe budget clamping |
| Disk-full, failed rename, backup/migration/rollback | Artifact/catalog consistency | No published partial file; preserved decisions and recoverable transaction state |
| Mmap/compaction, if introduced | Reader generations, open-file lifecycle, RSS and top-k cost | Old readers remain valid; only unreachable segments removed; no silent result truncation |

Useful initial screening goals are cached-preview p95 below 150 ms and ordinary metadata-page API p95 below 100 ms, plus flat queue/buffer memory as library size grows. These are **proposed goals to calibrate on the target Intel Mac**, not existing results or guarantees for cold original decoding. Pause latency is bounded by the current indivisible task plus publication, not a timer alone. Choose a configuration only when its throughput improvement exceeds run-to-run variation while foreground latency, peak memory and accuracy remain acceptable.

| Sequence within original roadmap | Concrete change | Gate before proceeding |
|---|---|---|
| Phase 2: instrument and bound | Common stage measurements, app-global admission, smaller/adaptive compute turns, no per-library budget multiplication | Foreground and throughput baseline; fair visual/face progress; bounded queued bytes |
| Phase 2/3: remove full page materialization | SQL keyset/projection-backed People/Documents pages and incremental membership | 10k/100k query tests, stable cursors, equality of person/name results, bounded allocations |
| Phase 2: make interruption durable | Additive job/version/decision ownership and atomic publication | Crash, stale-generation, source-unavailable, zero-face and migration/rollback tests |
| Phase 2: compare runtime placement | Same scheduler contract with existing threads versus one owned recognition process | Measured process-tree memory, responsiveness, crash recovery and packaging cost; keep simpler option if it meets goals |
| Phase 2: optimize remaining measured storage costs | Incremental vector snapshot; mmap segments/thumbnail packing only when justified | Paired before/after workload results; reader/compaction correctness |
| Phase 3 and release acceptance | Clear automatic-processing UI, partial progress and recovery; representative quality review | Native workflow and manual acceptance; recognition accuracy measured separately from speed |

This preserves the original six product phases. It makes performance and state ownership explicit within them, rather than turning an architecture revision into a new product rewrite.

### The supplied book supports deeper contracts, not more boxes

This review inspected the supplied *A Philosophy of Software Design*, second edition, contents and selected chapters, **not every page**. References here are one-based PDF pages from the supplied 210-page file; printed folios could not be recovered reliably. Chapter 2 (PDF pp.19–23) frames complexity as change amplification, cognitive load and hidden dependencies. Chapters 4–5 (pp.34–38, 44–47) support the catalog/coordinator/runtime/query boundaries: hide storage representation, retries and model lifecycle behind complete interfaces. Chapters 8–9 (pp.77–82) support automatic policy and caution against decomposition that creates more coordination. Chapter 11 (pp.110–112) motivates comparing the existing-thread and child-worker alternatives. Chapter 20 (pp.183–188) motivates a naturally efficient common path followed by measurement; Chapter 21 (pp.194–197) motivates explicit invariants such as decision preservation and bounded pending work. These chapters do not establish an Orchard-specific batch size or speedup. The author's public page provides edition context. ([Ousterhout's book page](https://web.stanford.edu/~ouster/cgi-bin/aposd.php))

| Complementary reading | Why it helps this work | Focus and limitation |
|---|---|---|
| *Systems Performance*, 2nd ed., Brendan Gregg | Connect CPU, memory, filesystem, disk and benchmarking evidence instead of judging only images/second | Chapters 2, 5–9 and 12; methodology transfers to Mac, while many examples are Linux-specific. [Author's contents](https://www.brendangregg.com/systems-performance-2nd-edition-book.html) |
| *Designing Data-Intensive Applications*, 2nd ed., Martin Kleppmann and Chris Riccomini | Transactions, representation evolution, durable work and derived-data publication | Chapters 2, 4, 5, 8, then selected 11–13; apply storage/recovery reasoning without introducing distributed infrastructure. [Publisher contents](https://www.oreilly.com/library/view/designing-data-intensive-applications/9781098119058/) |
| *The Art of Readable Code*, Dustin Boswell and Trevor Foucher, optional | Names, control flow and readable implementation after boundaries are settled | A coding companion, not a substitute for profiling or migration design. [Publisher contents](https://www.oreilly.com/library/view/the-art-of/9781449318482/) |

The additional books were checked through official descriptions/contents, not read cover to cover for this review. The immediate engineering work does not depend on reading all three first.

## Conclusion

The central design test is whether the foreground can obtain a useful, coherent answer while optional recognition is incomplete, interrupted or unable to reach a source. That turns smoothness from a thread-count preference into a measurable contract across scheduling, memory, storage and presentation. A successful first implementation can retain SQLite, the current models and most current modules while removing the whole-collection work and unclear ownership that make resource use difficult to predict.
