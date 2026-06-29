# Vendored Gridstack — do not edit

Offline-vendored grid/drag/resize engine for the tile dashboard (plan
`2026-06-24-001`, KTD2). Self-hosted, no CDN, no build step — same offline-safe
precedent as `../leaflet/`.

- **Package:** [gridstack](https://www.npmjs.com/package/gridstack) (MIT)
- **Version pinned:** 12.6.0
- **Source:** `https://cdn.jsdelivr.net/npm/gridstack@12.6.0/dist/{gridstack-all.js,gridstack.min.css}`
- **Files:** `gridstack-all.js` (UMD bundle, sets `window.GridStack`), `gridstack.min.css`

To upgrade: re-fetch both files from the pinned `dist/` of the new version, bump
the version above, re-run `scripts/sync-design-system.sh` to vendor into the van.
