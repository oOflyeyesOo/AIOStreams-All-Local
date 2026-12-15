# Anime Meta — better anime in your player

Anime Meta is a small helper built into the AIO player. It adds anime
catalogues — Top Airing, Top Rated, Popular, Movies, Search and more —
and nicer title pages with posters, descriptions, genres, cast,
trailers and episode lists.

## Nothing to install

It's already wired into your player. Open the player and the anime
catalogues are ready to browse. No extra addons, no accounts.

## Works with the IDs you already use

Titles from Kitsu, MyAnimeList, AniList and AniDB all open to the same
rich page, and the IMDb ID is shown in the title details when known.

## Behind the scenes (short version)

- Title data comes from **Yomi**, the lean local anime database that
  runs inside this stack.
- Matching the same show across services uses a compact ID crosswalk
  built when the image is created, from the **Fribb anime-lists** and
  **Otaku-Mappings** projects. Thanks to the Otaku-Mappings author for
  permission to include it (December 2026). Extra lookups use the
  **Yuna** relations service when needed.
- Maintainers: ID-matching fixes go in `data/crosswalk-edits.json`
  and take effect on the next image build.
