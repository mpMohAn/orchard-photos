# Collection state and visual checks

Run `npm run test:components` to exercise generated People/Documents scenarios,
accessibility and screenshot comparisons. These fixtures use no personal photos,
names, index or models. Real collection/persistence coverage remains in
`npm run test:workflows`.

Visual references live in `visual.spec.ts-snapshots/`. Playwright keeps Mac and
Linux images separate because fonts and rasterization differ. Locale and time
zone are fixed by the component test configuration. Chromium is pinned by the
lockfile. Do not raise screenshot tolerances to conceal an unintended change.

For an intentional change, run:

```
npx playwright test -c tests/components visual.spec.ts --update-snapshots
```

Inspect each changed image before committing it, then run the same tests without
`--update-snapshots` to verify reproducibility. Updates on one platform do not
approve the other platform's references. GitHub's UI job retains screenshots and
traces on failure; review Linux actual images before promoting them to references.
CI compares references and never automatically approves replacements.

The references cover Documents setup, loading, empty, request error, partially
paused indexing and results, plus selected possible People matches. Functional
checks additionally cover setup/request recovery, refreshing an empty result,
partial indexing failure, keyboard focus and narrow windows. These are selected
regression states, not proof of document/face recognition accuracy or complete
screen-reader acceptance.
