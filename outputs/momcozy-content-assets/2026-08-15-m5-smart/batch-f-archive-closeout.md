# Batch F — Momcozy M5 all-credit image archive closeout

## Outcome

- Model: GPT Image-2, 1K, one user-uploaded M5 official-product reference.
- Visible credit reconciliation: 396 → 0; 198 returned images at 2 credits each.
- Completed project groups: 40 (39 groups × 5 images, 1 group × 3 images).
- Local archive: 198 new independent image bundles, each in `<planned-asset-id>-v01` through `v05` (or `v03` for `IMG-M5-077`).
- The full library now validates at 244 bundles, including the pre-existing 46 bundles.

## Per-asset record

Each new bundle contains exactly one `asset.png` plus:

1. `prompt.md` — frozen visible generation prompt and returned-variant number.
2. `recipe.json` — model, aspect ratio, 1K configuration, per-image 2-credit share and continuous balance position.
3. `provenance.json` — public product source, reference SHA-256 and a local one-way receipt hash. Raw platform task IDs, signed URLs, account data and browser state are intentionally absent.
4. `qa.md` — product, text/claim, technical and commercial-review sections.
5. `hashes.sha256` — local artifact SHA-256.

The group-level prompt and folder map is retained in `batch-f-all-credits-plan.json`; this is the browseable index for the 40 concept groups.

## Technical acceptance

| Check | Result |
| --- | --- |
| Bundle contract | 198/198 Batch F bundles pass; whole library 244/244 passes |
| Credit chain | Continuous 396 → 0 with 198 × 2 credits |
| File format | 198 PNG files |
| Requested aspect ratios | 1:1 30; 2:3 30; 3:2 23; 9:16 65; 16:9 50 |
| Render dimensions | 1024×1024, 832×1248, 1248×832, 720×1280 and 1280×720; three renders use near-equivalent 941×1672 or 1672×941 dimensions, all within 0.1% ratio tolerance |
| Sensitive-data scan | No raw task ID, signed Oumomo URL, cookie, authorization or phone key/value persisted |

## Visual sample gate

An eight-image representative contact sheet is stored as `qa-batch-f-sample-contact-sheet.png`. It covers PDP, vertical social, desktop and detail families. The sampled renders show no obvious extra brand, price, claim overlay or product-family substitution and retain the expected ivory/rose M5 visual language.

This is a **sampled baseline only**, not mass commercial approval. Every Batch F asset remains `hold` in its own `qa.md` until a brand reviewer checks the exact product geometry, Momcozy wordmark, crop/safe area and any unintended generated text. Do not publish directly from this batch without that review.

## Reuse order

1. Start with the `pdp` family (IMG-M5-038–049) for marketplace/PDP candidate selection.
2. Use `tiktok` (IMG-M5-050–061) for vertical static covers and storyboard references, not as finished video.
3. Use `desktop` (IMG-M5-062–071) for desktop masthead and banner composition candidates.
4. Use `detail` (IMG-M5-072–077) to fill carousel, control/cup and carrying-case sections.
5. Select a final variant only after per-file QA; preserve alternatives rather than overwriting them.
