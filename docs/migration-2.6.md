# Migrating to CAN Toolbox 2.6

Version 2.6 adds analysis tools to the log viewer: markers, pinned events, a reference event, a
detail view, signal-value filters, shared Y axes and bus load.

## What changes

| Before | Now | What to do |
|---|---|---|
| Workspace format 6 | Format 7 (markers; later in this release: pinned events, the reference event, signal conditions, graph lanes, Y ranges, bus bitrates) | Older workspaces open as they are, with none of the new items. Workspaces saved by 2.6 do not open in 2.5 and older, which say they were saved by a newer version |
| Workspace format 7 | Format 8: `graph.pages` (one entry per Graphics tab: name, groups, signals, plot mode) and `graph.active`; `graph.groups`, `graph.signals` and `graph.plot_mode` are gone | Workspaces up to format 7 open as one tab. Workspaces saved by 2.6 do not open in 2.5 and older. `Workspace.signals`, `.groups` and `.plot_mode` became `Workspace.graphics[n].signals`, `.groups`, `.plot_mode` for code that reads workspaces |
| **Statistics** was one table | Two tabs: **Messages** (the same table) and **Channels** (per-channel counts and an estimated bus load) | Nothing. Enter bitrates in **Measurement → Bitrates…** unless the DBC carries `Baudrate` / `BaudrateCANFD` |
| A BLF global marker was counted as a skipped object (*Skipped non-CAN objects: N global marker*) | It is read as a locked marker (graph, trace, **Markers** panel). Export reports *Not exported: N global marker(s)*; BLF to MAT still lists them as not converted | Nothing. Hide a log marker instead of deleting it |
| A log loaded only the channels with a DBC; **Channels…** picked others, saved per log in the workspace | Every channel loads; **Channels…** is removed; a stored choice is ignored (**Log Info** says so) and not written again | Nothing; use the trace channel filter, then Export's filtered-frames option, to narrow down |
