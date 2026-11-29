# Migrating to CAN Toolbox 2.7

Version 2.7 reworks the trace's filter bar.

## What changes

| Before | Now | What to do |
|---|---|---|
| Three text fields above the trace: ID/name filter, signal condition and Find | One search field. Frame queries and signal conditions share it; the text decides which (a comparison operator `<`, `>`, `=`, `!=` outside quotes makes it a condition; the `.*` toggle forces a frame query) | Type the one you need. To use both at once, put the ID filter in the condition (`Engine.Rpm > 100`) or filter by channel/direction in **Filters** |
| Find box with ◀ ▶ | **Filter** toggle: off keeps every frame and Enter, ◀ ▶, F3 and Shift+F3 step through the matches of the search text, for frame queries and for conditions | Switch **Filter** off to find; Ctrl+F focuses the field |
| Channel, Source, Direction and Errors as separate controls | **Filters** menu with the same four choices; the button shows how many differ from the default | Nothing |
| **+** / **−** buttons on the filter bar | **View → Expand All** / **Collapse All**, also in the trace's right-click menu | Nothing |
| A workspace could hold an ID filter and a condition | One search: a workspace that holds both opens with the condition; the dropped filter is named in Log Info. New workspaces store only the one in the field (`filter` or `condition`, never both); the file format is unchanged | Re-enter the ID filter if it mattered |

## For code that drives the window

`FilterBar` no longer exposes `filter_input`, `condition_input`, `find_input`, `channel_input`,
`direction_input`, `errors_input`, `source_input`, `expand_button`, `collapse_button` or
`expand_requested`. Use `search_input`, `set_search(text)`, `set_channel`, `set_direction`,
`set_errors`, `set_source`, `channel()`, `direction()`, `errors()`, `source()` and the window's
`expand_all_action` / `collapse_all_action`. `canlog.search.parse_search` classifies the text.
