#!/usr/bin/env python3
"""Merge Fribb crosswalk tuples with the Otaku-Mappings gap-fill.

Inputs:  Fribb tuples [mal, anilist, kitsu, anidb] (0 = absent) from
         scripts/extract-crosswalk.js, and the Otaku-Mappings SQLite DB
         (Goldenfreddy0703/Otaku-Mappings, pinned by OTAKU_REF in the
         Dockerfiles; no license file upstream — bundled with the repo
         owner's authorization on 2026-12-14, same posture as Fribb).
Output:  compact JSON 5-tuples [mal, anilist, kitsu, anidb, imdb-or-null].

Merge rule: Fribb is primary. On shared MAL ids, Otaku only fills axes
Fribb lacks (anilist/kitsu/anidb == 0) and supplies imdb_id (Fribb has
none). Otaku-only MAL rows are appended when they carry at least one
axis. Mal-less Fribb tuples pass through untouched (imdb null).
"""

import json
import sqlite3
import sys


def nz(value):
    return value if isinstance(value, int) and value > 0 else 0


def main(argv):
    if len(argv) not in (4, 5):
        raise SystemExit("usage: merge-crosswalk.py <fribb-tuples.json> <anime_mappings.db> <crosswalk.json> [crosswalk-edits.json]")
    fribb_path, db_path, out_path = argv[1:4]
    edits_path = argv[4] if len(argv) > 4 else None

    with open(fribb_path, encoding="utf-8") as fh:
        fribb = json.load(fh)

    otaku = {}
    order = []
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT mal_id, anilist_id, kitsu_id, anidb_id, imdb_id FROM anime WHERE mal_id IS NOT NULL"
        )
        for mal, anilist, kitsu, anidb, imdb in rows:
            imdb_id = imdb.strip() if isinstance(imdb, str) and imdb.strip() else None
            row = [nz(mal), nz(anilist), nz(kitsu), nz(anidb), imdb_id]
            if row[0] not in otaku:
                order.append(row[0])
            otaku[row[0]] = row
    finally:
        con.close()

    merged = []
    seen_mal = set()
    for tup in fribb:
        mal, anilist, kitsu, anidb = (list(tup) + [0, 0, 0, 0])[:4]
        mal, anilist, kitsu, anidb = nz(mal), nz(anilist), nz(kitsu), nz(anidb)
        imdb_id = None
        if mal:
            seen_mal.add(mal)
            other = otaku.get(mal)
            if other:
                anilist = anilist or other[1]
                kitsu = kitsu or other[2]
                anidb = anidb or other[3]
                imdb_id = other[4]
        merged.append([mal, anilist, kitsu, anidb, imdb_id])

    appended = 0
    for mal in order:
        if mal in seen_mal:
            continue
        row = otaku[mal]
        if not (row[1] or row[2] or row[3] or row[4]):
            continue
        merged.append(row)
        appended += 1

    # Hand edits win over both sources (the Kometa/AniBridge edits-overlay
    # pattern): data/crosswalk-edits.json maps "<mal_id>" to axis fixes.
    # A positive int sets an axis, null/anything else clears it; imdb_id
    # takes a "tt..." string or null. Seeded empty upstream.
    edited = 0
    if edits_path:
        with open(edits_path, encoding="utf-8") as fh:
            hand_edits = json.load(fh)
        for row in merged:
            change = hand_edits.get(str(row[0])) if row[0] else None
            if not change:
                continue
            for idx, key in ((1, "anilist_id"), (2, "kitsu_id"), (3, "anidb_id")):
                if key in change:
                    row[idx] = nz(change[key])
            if "imdb_id" in change:
                value = change["imdb_id"]
                row[4] = value.strip() if isinstance(value, str) and value.strip() else None
            edited += 1
        seen = {row[0] for row in merged if row[0]}
        for mal_text, change in hand_edits.items():
            try:
                mal = int(mal_text)
            except (TypeError, ValueError):
                continue
            if mal <= 0 or mal in seen:
                continue
            imdb_value = change.get("imdb_id")
            row = [
                mal,
                nz(change.get("anilist_id")),
                nz(change.get("kitsu_id")),
                nz(change.get("anidb_id")),
                imdb_value.strip() if isinstance(imdb_value, str) and imdb_value.strip() else None,
            ]
            if row[1] or row[2] or row[3] or row[4]:
                merged.append(row)
                edited += 1

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, separators=(",", ":"))

    print(f"fribb={len(fribb)} otaku={len(otaku)} appended={appended} total={len(merged)} edits={edited}")


if __name__ == "__main__":
    main(sys.argv)
