# Fonts

**Silkscreen** by Jason Kottke — the Paper-Pixels display face (headings, nav, buttons).
Licensed under the SIL Open Font License 1.1 (OFL), free for web embedding.

- `silkscreen-regular.woff2` — weight 400, latin subset
- `silkscreen-bold.woff2` — weight 700, latin subset

Source: Google Fonts (https://fonts.google.com/specimen/Silkscreen). These are the
self-hosted woff2 subsets so the site has **no runtime dependency on Google Fonts** —
the van renders them offline too once vendored.

To refresh, re-pull the latin woff2 from the Google Fonts `css2` API and overwrite these
files. Body text uses a warm system stack (no binary), defined in `design-system.css`.
