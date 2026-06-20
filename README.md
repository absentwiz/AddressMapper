# AddressMapper

Load or paste a list of addresses, plot them on a road map, tag pins with color
channels for route planning, and save everything back out with the tags as
columns. Built for coarse mapping-grade route planning, not survey precision.

The window is split: a reviewable address list on the left, a road map on the
right.

1. **Load** a `.csv` / `.xlsx` file, and/or **Paste** addresses (the "Paste…"
   dialog accepts one address per line, or rows copied straight from a
   spreadsheet - tab-separated columns are detected automatically). Pasted
   addresses append to the current list. Columns are auto-detected (separate
   `street`/`city`/`state`/`zip`, or a single combined-address column, even when
   the header is unhelpful), and each row is parsed into a standardized one-line
   address.
2. **Review** the list. Rows that can't be used are **flagged in red** with a
   reason: `empty`, `duplicate` (a repeat of an earlier address - only the first
   is kept), or `missing …`. Flagged rows are skipped when mapping.
3. **Show Pins** geocodes the valid rows via the free US Census Geocoder (no API
   key, US addresses), in the background with a progress bar. Results are cached,
   so re-running after a paste only looks up the new addresses. Rows that can't
   be located are flagged red (`not located`).
4. **Tag** pins with up to 5 color channels (red/green/blue/yellow/orange). A
   pin can hold several at once - the marker shows stripes. Arm a color in the
   **Click sets:** strip, then click pins or list rows to toggle that color.
   With **no** color armed, clicking is navigation: click a pin to find it in
   the list, or a list row to recenter the map on it. "Clear colors" resets all
   tags.
5. **Filter** the map with the **Show on map:** checkboxes (per color). A pin
   shows if it's uncolored or has at least one visible color - e.g. uncheck all
   but red to focus on the red group. The list always shows everything.
6. **Save** writes every row plus a `TRUE`/blank column per color, in the input's
   format and column layout (CSV in -> CSV out, Excel in -> Excel out), named
   `<original>_tagged.<ext>`.

## Run from source

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

Sample data is in `sample_data\sample_addresses.csv` (well-known public
landmarks so live geocoding returns real pins).

## Build the single-file Windows .exe

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

Output: `dist\AddressMapper.exe` - double-clickable, no terminal or Python
install needed on the target machine. PyInstaller cannot cross-compile, so
build this on Windows.

## Notes

- **Internet is required at runtime** for geocoding and for map tiles. Map
  tiles are cached in memory during a session, so panning back to an area you've
  already viewed is instant; persistent cross-session tile storage is not yet
  enabled (can be added via tkintermapview's offline loader if needed).
- The Census Geocoder is US-only and mapping-grade (rooftop or street
  interpolation). Good for grouping nearby customers into a route; not for
  precise survey work.
- Input format isn't locked: column detection is heuristic, so swap in the
  customer's real sample file and confirm the detected columns shown after
  loading look right.

## Project layout

```
main.py                       entry point
addressmapper/
  io_addresses.py             load/save CSV+XLSX, column detection
  geocode.py                  US Census batch geocoder + single-line fallback
  app.py                      tkinter map GUI
sample_data/sample_addresses.csv
build.ps1                     PyInstaller one-file build
requirements.txt
```
