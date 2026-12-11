# Portal redesign: design reference

This folder holds the static design boards for the rebuilt portal. They are **layout and information-architecture references with mock data**, not pixel specs. Open `index.html` in a browser; the navigation links between the pages.

> **Status amendment (2026-12-11).** The implemented portal follows the
> amended **eight-page** information architecture (Services and Health
> merged; no Setup page; no Quick-settings hub) recorded in
> `IMPLEMENTATION-ROADMAP.md`. These boards predate that amendment and
> keep their original nine-page navigation; treat them as the visual
> language for cards, pills and consoles. The invented MyAnimeList client
> ID field has been removed (no stack service accepts MAL credentials —
> Jikan already serves MAL data), and the Profile recommendation card
> has been added to `health.html`.

## What is in here

- All nine boards: `home.html`, `streaming.html`, `catalog-playback.html`, `extras.html`, `remote-access.html`, `services.html`, `people.html`, `health.html`, `tools.html`.
- `portal.css`: shared styles. The `.u1`, `.u2`, ... classes are repeated inline styles hoisted into shared rules (each carries `!important`, so they render exactly like the inline styles they replaced).
- Boards are fixed-width (about 1280 px) mockups. The real portal must stay responsive and keep its mobile bottom navigation.

## Information architecture

New navigation: **Home, Streaming, Catalog & playback, Extras, Remote access, Services, People, Health, Tools.** The top bar keeps Open Player, Copy Manifest, the health badge and the latency badge. Keyboard shortcuts 1 to 9 jump to the nine pages.

| Old portal | New |
|---|---|
| Overview | Home |
| Setup step 1 (access, addresses, profile dropdown, tunnel and DNS) | Streaming (addresses) and Remote access |
| Setup step 2 (mode, sources, Live TV, debrid, Usenet, NZB, EasyNews) | Streaming and Extras (Live TV) |
| Setup step 3 (catalog, anime, optional customizations, playback) | Catalog & playback and Extras (anime) |
| Services | Services |
| Users | People |
| Diagnostics | Health (troubleshooting) |
| Tools | Tools |

## Rules

1. **No existing feature or information is dropped.** The old portal is the checklist.
2. **One control per setting.** Anime and streaming mode each had several controls; each becomes one.
3. **Do not invent links or features.** Only show manifests and URLs the stack really serves.
4. Keep the backend API stable; keep existing element ids where scripts or tests depend on them.
5. Keep the sticky Unsaved changes / Save & apply bar, the apply progress panel, the mobile bottom navigation, accessibility (real buttons, labels, keyboard) and the keyboard shortcuts.

## Known gaps in the boards (still to be designed or ported)

The old portal has these, and they are not drawn yet; they must not be lost: the Services dialogs (logs, admin viewer with Stats HUD, LumiereDB stats, shortcuts), per-card status pills and output consoles on Health and Tools, the top bar, and the Quick settings panel (its controls fold into Streaming, Catalog & playback and Extras).

## Suggested PR sequence

1. Portal shell: navigation, top bar, hash routing, shortcuts, save bar, mobile nav. Existing sections move into the new pages unchanged.
2. Home, then Streaming, Catalog & playback, Extras and Remote access, Services, People, Health, Tools: one PR each, each updating its tests.
