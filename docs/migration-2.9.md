# Migrating to CAN Toolbox 2.9

Version 2.9 drops channel mapping and makes plotted signals follow their message. The DBC Files
panel is a CANoe-style tree.

## What changes

| Before | Now | What to do |
|---|---|---|
| **Measurement → Channel Mapping…**, the Channel Mapping section of the DBC Files panel and the **Channel Mapping** column of the Logs tab renumbered a log's channels | Removed. Every log shows the channels it was logged on | Assign each DBC to the channel its bus was logged on, or leave it on **All channels** |
| Export's **Channel mapping** field renumbered the written channels | Removed. Exported frames keep the channels shown | Nothing |
| A plotted signal belonged to one channel (`Rpm (Engine, CAN 1)`), so a log with that bus on another channel showed it as not in the log | A plotted signal belongs to its message and is drawn from the channel that carries it. If the message is on several channels, the lowest one is drawn and the status bar says so | Assign the DBC to one channel to choose another one |
| DBC Files panel: a flat channel list with **Add…** and **Remove** buttons and a Folder column | **Channels → CAN → All channels / Channel n → file.dbc**. Right-click a channel → **Add Database…**; right-click a file → **Assign to Channel**, **Locate…**, **Remove**. The path is in the tooltip | Nothing |

## Workspaces

- The format is version 9. CAN Toolbox 2.8 and older refuse a version 9 file, saying it is newer.
- A plotted DBC signal is stored with `"channel": -1`, which means "follows its message". Bus-load
  signals keep their channel.
- Opening an older file: each plotted DBC signal follows its message. When the same signal was
  stored for two channels, it is listed once, and Log Info says so.
- An older file's `mapping_sets` and per-source `mapping` are ignored, with one note in Log Info,
  and are not written back.

## For code that drives the engine or the window

- `canlog.channel_map` and `ui/logview/channel_map_editor.py` are gone. `Source` has no
  `channel_map`, and neither do `load_view` and `rebuild_view`. `ExportRequest` has no
  `channel_map`, and `Workspace` has no `mapping_sets`. `SourceEntry` has no `mapping`, and
  `LogEntry` / `LogSet.add` have no `mapping` either.
- `SignalRef.channel == AUTO_CHANNEL` (`-1`) marks a following ref; `SignalRef.follow()` makes one.
  To find the channels of a following ref, use `SignalSource.channels_of(ref)` /
  `signals.matching_channels`. `SignalSeries.channel` and `other_channels` tell where a series was
  decoded, and `SignalSeries.label` names that channel.
- `decode_window(..., channels=None)` accepts the channels of following refs.
- `LogViewerWindow.show_dbc_panel()` takes no section argument.
- The `cut-mixed` golden file lost the channel-map case. The other four cases are unchanged.
