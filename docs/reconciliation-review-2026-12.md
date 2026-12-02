# December 2026 reconciliation follow-up

Reviewed the 26 changed catalog shards against main by beatmapset ID, not by the truncated GitHub diff. No existing IDs were removed. Six new forum-queue placeholders retain candidate confidence; their metadata is not yet fully hydrated.

## Identity quarantine: 1676381

- Current public beatmap identity: [cosMo@bousouP - Oceanus](https://osu.ppy.sh/beatmapsets/1676381), source Deemo.
- The existing reconciliation quarantine records a previous LeaF / Arianrhod identity. The historical TMC and tournament seeds identify the previous song, not Oceanus. This PR inadvertently restored `tmc:2nd` and `tournament:467` without removing the quarantine.
- Remove those stale evidence tags. Preserve the current osu! metadata and candidate status. The seed-only merge path now leaves quarantined records unchanged, including blank metadata; a later live refresh remains possible. A regression test checks repeat seed imports and subsequent live merge.

Do not remove the quarantine marker without reviewing the current composition independently.
