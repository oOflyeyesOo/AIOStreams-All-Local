# Portal redesign: design reference

This folder holds the static design boards for the rebuilt portal. They are **layout and information-architecture references with mock data**, not pixel specs. Open `index.html` or `home.html` in a browser.

## What is in here now

- `home.html` (the shell: navigation, page frame, hub cards), `index.html`, `portal.css` (shared styles).
- The other eight boards are added by the PR that implements each page, so each PR carries its own reference.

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

## Suggested PR sequence

1. Portal shell: navigation, top bar, hash routing, shortcuts, save bar, mobile nav. Existing sections move into the new pages unchanged.
2. Home, then Streaming, Catalog & playback, Extras and Remote access, Services, People, Health, Tools: one PR each, each updating its tests and adding its board to this folder.
