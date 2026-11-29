# Intel scanning milestone

The scanner ports selected ideas from upstream, preserving our People, search,
workspace and Intel compatibility changes. Upstream reference:
[26aa441](https://github.com/chaseleantj/orchard-photos/commit/26aa441f36dcfebade0901d65d72f08155aba6b4).

New/changed files are dispatched newest-modified first. Up to twice the worker
count is in flight (16 at the current eight-worker limit); a free worker takes
another file immediately. Completed fast files do not wait for a slow batch peer.
The first result is committed immediately, followed by publication at one-second
intervals or 128 records, whichever comes first. Cancellation cancels queued work
and drains running workers; already committed progress remains available. Repeated
unreachable files use a consecutive-failure threshold, independent of batch size.

New thumbnails use WebP quality 82, method 0. Existing thumbnails are retained;
there is no cache reset or forced regeneration. Original image files remain read-only.
The existing shared decode-memory budget and no-upscale thumbnail sizing remain.

When models already exist, the first committed scan results start visual indexing
through the shared compute queue. After roughly 300 indexed images (up to one
16-image inference batch beyond the threshold), indexing yields to the remaining
scan. Duplicate grouping waits until scanning finishes. Full indexing resumes then.
Pausing, library closure and People consent are preserved. This is not a full
CPU/RAM/I/O governor or a change to the recognition models.

## Measurements

[Raw measurements](benchmarks/2026-11-29/scan.json) compare source `15be286` against
this milestone on an Intel Mac, using three alternating fresh-cache runs over 40
generated textured 1536 x 1152 images (32 JPEG, 8 PNG), with a warm filesystem.
Median first publication: 1.250 s to 0.233 s. Total scan: 1.255 s to 0.947 s.
Median peak process RSS: 155.0 MB to 128.6 MB. Unchanged rescans remained approximately
5–6 ms and performed no thumbnail work. Cache sizes were similar for this fixture;
method 0 may produce larger files for other image content.

These measure the scanner, not recognition throughput, real-album accuracy,
rendered frame rate or model loading. Early visual-search admission is covered by
controlled encoder tests rather than claimed as a measured AI speedup.

## Reproduction

Archive the baseline server into a separate temporary directory with
`git archive 15be286 server`, then extract it there. Generate a fixture using
NumPy `default_rng(71)`: for each of 40 images, make a 384 x 512 x 3 uint8 random
array, resize to 1536 x 1152 with Pillow BILINEAR, and save PNG when `index % 5 == 0`,
JPEG otherwise. Use default Pillow save settings. Keep that fixture unchanged.
Run each checkout in separate processes, alternating before/after three times:

```sh
.venv/bin/python scripts/benchmark-scan BASELINE_ROOT GENERATED_PHOTOS NEW_BEFORE_CACHE
.venv/bin/python scripts/benchmark-scan CURRENT_ROOT GENERATED_PHOTOS NEW_AFTER_CACHE
```

Use a different new cache path for every run. Report medians plus all raw runs;
do not benchmark while unrelated test suites are competing for CPU. The benchmark
runs on macOS/Linux, reads the fixture and writes only the new cache.
