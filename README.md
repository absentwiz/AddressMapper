# AddressMapper

Load a list of addresses, plot them on a road map, pick the ones you want for a
single field-visit route, and save that reduced list back out in the same file
format. Built for coarse mapping-grade route planning, not survey precision.

The window is split: a reviewable address list on the left, a road map on the
right.

1. **Load** a `.csv` or `.xlsx` file. Columns are auto-detected (either separate
   `street` / `city` / `state` / `zip` columns or a single combined-address
   column) and each row is parsed into a standardized one-line address in the
   list. Rows that don't parse into a usable address (missing street, missing
   city/ZIP, empty) are **flagged in red** with a reason.
2. **Review** the list to confirm the parse looks right.
3. **Show Pins** looks up coordinates for the valid rows via the free US Census
   Geocoder (no API key, US addresses), runs in the background with a progress
   bar, and drops the red-flagged rows. Rows that look valid but can't be
   located are then flagged red too ("not located").
4. **Select** which addresses go in the route by clicking pins *or* list rows.
   Green = in, grey = out, kept in sync between the map and the list.
   "Select all" / "Clear" toggle everything at once.
5. **Save selected** writes only the green rows to a new file in the same format
   and column layout as the input (CSV in -> CSV out, Excel in -> Excel out),
   named `<original>_route.<ext>`.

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
