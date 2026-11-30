# Simulink Dataset export

**Simulink Dataset** turns a cut of a CAN log into a MATLAB `.mat` file holding a
`Simulink.SimulationData.Dataset` named `Scenario`: one element per interface, each with one
`timeseries` per signal, ready to feed a model's inputs. It is one of the output formats of
**Tools → Export…** (see the [User Guide](../resources/help/user_guide.md#export)).

If you only need the decoded values in MATLAB and do not need a Dataset object, export
**MAT signals** instead: the same decoding, written as plain structs, with no MATLAB installed.

## What you need

- **MATLAB with Simulink** on the same computer. CAN Toolbox starts it once, headless
  (`matlab -batch`), to build the Dataset objects. Nothing else of MATLAB is used.
- **Signal definitions.** The Dataset has to know which signals go into which interface: give
  the Export dialog at least one of
  - a **DBC** assigned in the viewer (**File → DBC Files…**),
  - an **Excel template**,
  - a **mapping config** (YAML, JSON or TXT).
- A log (or a cut of one) that has frames for those signals.

CAN Toolbox looks for MATLAB in this order: the **MATLAB executable** in **Settings → MATLAB**,
`matlab` on the `PATH`, then the newest `R*\bin\matlab.exe` under `C:\Program Files\MATLAB`.
**Detect** in Settings shows what it would use. Without MATLAB the export stops with
"MATLAB was not found. Set the executable in Settings, or export MAT files instead of a Dataset."

## Export steps

1. Open the log, assign the DBC files, and optionally set the cut (time range, cursors or the
   trace filter) in the Export dialog.
2. In **Output formats** tick **Simulink Dataset (*.mat)**. Under **Signal definitions** add an
   Excel template or a mapping config when you want to choose the interfaces yourself.
3. Choose the **Output folder** and **File name**, then **Export**.

The cut is made once and every ticked format is written from it. A DBC assigned to one channel
decodes only that channel; with a **Channel mapping** chosen in the dialog, the channel numbers
are the new ones.

## How the interfaces are defined

- **DBC only.** Every DBC message becomes an interface named after the message, and every signal
  an element named after the signal (names are made valid MATLAB names; clashes get `_2`, `_3`).
  All elements are `double`.
- **Excel template or mapping config.** You name the interfaces (`input` or `output` side), the
  elements, each element's data type, and which CAN signal feeds it. A config can also give an
  element a **formula** (for example `/10`), a **status mapping** (CAN value to model value) or a
  constant **value** that is never decoded from CAN. When both a template and a config name an
  element, the config wins. **Save Excel template…** and **Save upgraded config…** in the dialog
  write starting points; `examples/blf/` holds sample mapping files.
- Data types follow the definition (`double`, `single`, `boolean`, `int8`…`uint64`). Integers are
  rounded to the nearest and saturate; they do not wrap.

## What the file contains

```matlab
S = load('drive.mat');                  % the variable is Scenario
Scenario = S.Scenario;
Scenario.getElementNames                % one name per interface
bus = Scenario{1};                      % a struct: one timeseries per element
bus.VehicleSpeed.Time(1:3)
bus.VehicleSpeed.Data(1:3)
```

- Time is in **seconds from the first frame of the cut**; the first frame written is t = 0.
- Each `timeseries` uses **zero-order hold** interpolation, which matches a signal that keeps its
  value until the next frame.
- Input elements that start after 0 s get a sample of 0 at t = 0 (when an Excel template or a
  config is used), so the model has a defined value from the start.
- An element that has no CAN signal, or whose signal never appears in the cut, is not left out:
  it holds a default value (0, or `false`) for the whole duration. The export log lists such
  elements as `no_mapping`, `not_in_dbc` or `no_blf_samples`, with `ambiguous_dbc` when a signal
  name matched more than one DBC signal.
- Input and output sides are written to separate files when a definition has both
  (`<name>_input.mat`, `<name>_output.mat`); with one side the file is just `<name>.mat`. With a
  DBC only, the file is `<name>.mat`.
- Files are saved as `-v7.3` MAT files.

## Using it in Simulink

This is regular MATLAB and Simulink usage, not something CAN Toolbox checks for you:

```matlab
load('drive.mat');                      % Scenario
out = sim('MyModel', 'ExternalInput', 'Scenario');
```

Or open **Model Configuration Parameters → Data Import/Export**, tick **Input** and enter
`Scenario`. In the Signal Editor, **Import** accepts the `.mat` file; for one signal, a `From
Workspace` block takes a single `timeseries` such as `Scenario{1}.VehicleSpeed`.

## When it fails

| Message | What to do |
| --- | --- |
| MATLAB was not found | Set the executable in **Settings → MATLAB**, or export MAT signals. |
| Dataset export needs signal definitions | Assign a DBC, or add an Excel template or a mapping config. |
| MATLAB Dataset packaging failed with exit code N | MATLAB's own output is shown in the export log. Check the licence (Simulink) and that the output folder is writable. |
| Signals show only defaults | The signal name in the definition does not match the DBC, or its channel is not the one assigned; see the `no_mapping` / `not_in_dbc` counts in the log. |

## What is verified

The conversion, the element and status rules and the file names are covered by tests. The
MATLAB step is tested with a mocked MATLAB only, so a run against a licensed MATLAB and Simulink
installation is a separate check that has to be done on your machine.
