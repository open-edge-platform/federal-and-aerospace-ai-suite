<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# VSS search playbook

Tactics for the `vss` and `uav` tools on the UAV Ground Station. Make as few calls as you can, and always answer: say what
you checked, what came back and what the operator can do next.

## Know the cameras

- "Camera" in the operator's words is a VSS tag. A UAV camera has tags for the UAV host, the short camera name
  (for example `uav-front-camera`) and its full stream name; `vss_list_tags` shows them. Use the short name tag.
- Match words such as "front" or "bottom" to the short tags, case-insensitively. Several fit and the question is
  general: search them all and name them; otherwise ask which. None fit: say so and list the real tags.
- No camera listed by `vss_list_streams`: no UAV camera is registered in VSS; the UAV must be connected in the
  dashboard.
- A camera whose `state` is not `running` may still be delivering (see the skill); if its last frame is old, its
  footage may be missing from search results.

## Writing the search

- Describe what it looks like on camera, one idea per query: "a white van parked beside a building". Two
  unrelated things score worse than either alone: search twice.
- Place is a tag and time is `start`/`end`, never words in the query. Do not search names, faces, plate numbers
  or text: nothing reads text. Negation ("no one in the yard") and exact counts ("three people") do not work in
  embedding search.
- Hits can be narrowed by `tags` before ranking; `stream_ids` only filters the ranked hits and can return fewer
  than `limit`, so prefer `tags`.
- "Find more like this hit" is `from_hit` with the hit's `frame` unchanged. If VSS says it is unsupported, search
  again by description. An image from the operator is `image` with no `query`; if VSS rejects it, say image
  search is not enabled and offer a text search.
- `limit` bounds what you must read. Small to find; larger only to count, where "at least N" is the honest answer
  at the limit.

## Time

- `start` and `end` are given together, ISO-8601 UTC. "Now" and relative periods come from
  `vss_get_deployment_info.server_time_utc`, never from your own clock.
- VSS filters on ingest time (when footage was added), not the camera's clock. If a windowed search returns
  nothing, say so and offer to search without the window.
- A local time from the operator becomes UTC; say which you used.

## Reading results

- Results are best first. `score` is relative to the best hit (best is 1); `raw_score` is absolute and comparable
  across searches. `label` is the detected kind. Details such as colour are not confirmed by the result.
- Report `observed_at`, not `seek_s`. Give each `url` exactly as returned, with `start_s` and `end_s` as text.
- More than a handful of hits: list the best and give the total. Keep at most two hits per `video_id` unless the
  operator asked for every appearance.
- `unknown_tags` not empty: the tags you sent do not exist. Retry once with `available_tags`.
- A search `status` of `running`: call `vss_get_search` once with the `query_id`; if still running, say so.
- Zero hits means nothing came back for that camera and period. Do not say the object was absent. Suggest a wider
  period or different wording.

## Failure handling

| Symptom | Do this |
|---|---|
| `uav_list_cameras` has no UAV | No UAV is connected in the dashboard; say so. A UAV that is not `reachable` has unknown cameras. |
| `uav_flight_summary` has `total_captions` 0, or a `note` | No captions were collected: the UAV is not connected, the name is wrong, or the camera is not captioning. Say so; do not write a summary. |
| Highlights are only metadata (resolution, frame id, format) | The captioner produced no text for that period; say so and do not summarize the metadata. |
| Tool error or timeout | Retry once. Then name the tool, give the error text, and suggest retrying. Do not say the system is down unless a tool says so. |
| Call rejected as invalid or unknown | The mistake is in your call: fix it (`calls` is a JSON array; the name is `mcp__vss__<tool>`) and retry. Never say a tool is unavailable unless the tool itself returned an error, and never answer from a failed call. |
| Search is off in `vss_get_deployment_info` | Say search is not enabled on this VSS. |
| No footage in the period | Say so; offer a search without the period. |
| Request is outside the VSS tools | Follow the last rows of the table in `guardrails.md`. |

## Never

- Invent ids, URLs, times or scores.
- Download or open clips and frames, extract frames, or use the terminal.
- Call `vss_add_stream`, `vss_update_stream`, `vss_remove_stream`, `vss_index_video` or `vss_summarize_video`.
