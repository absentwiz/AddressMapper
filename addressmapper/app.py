"""Tkinter GUI for AddressMapper.

Layout: a reviewable address list on the left, a road map on the right.

Workflow: Load a file and/or Paste addresses -> review the parsed addresses in
the list (rows that can't be used are flagged: empty, duplicate, or not located)
-> Show Pins (geocodes the valid rows) -> tag pins with up to 5 color channels by
arming a color in the paint strip and clicking pins/rows -> filter the map by
color -> Save writes every row plus a TRUE/blank column per color.
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import tkintermapview
from PIL import Image, ImageDraw, ImageTk

from . import io_addresses
from .geocode import GeocodeError, geocode

COLOR_ORDER = ["red", "green", "blue", "yellow", "orange"]
COLOR_RGB = {
    "red": (226, 59, 59), "green": (46, 204, 113), "blue": (46, 127, 226),
    "yellow": (242, 193, 46), "orange": (240, 138, 46),
}
COLOR_HEX = {c: "#%02x%02x%02x" % rgb for c, rgb in COLOR_RGB.items()}
# Readable text color for each paint button.
COLOR_FG = {"red": "white", "green": "black", "blue": "white", "yellow": "black", "orange": "black"}

INVALID_FG = "#c0392b"
INVALID_BG = "#fdecea"
DEFAULT_POS = (39.8283, -98.5795)  # geographic center of the contiguous US
DEFAULT_ZOOM = 4


def _render_dot(colors, size=24) -> Image.Image:
    """A round marker icon: neutral grey when uncolored, a solid color for one
    channel, vertical stripes for several. Drawn at 4x then downsampled."""
    scale = 4
    s = size * scale
    pad = 2 * scale
    box = [pad, pad, s - pad - 1, s - pad - 1]
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if not colors:
        draw.ellipse(box, fill=(158, 160, 162, 255), outline=(50, 50, 50, 255), width=scale)
    else:
        stripes = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stripes)
        n = len(colors)
        x0, x1 = pad, s - pad - 1
        for i, c in enumerate(colors):
            a = x0 + (x1 - x0) * i / n
            b = x0 + (x1 - x0) * (i + 1) / n
            sd.rectangle([a, pad, b, s - pad - 1], fill=COLOR_RGB[c])
        mask = Image.new("L", (s, s), 0)
        ImageDraw.Draw(mask).ellipse(box, fill=255)
        img.paste(stripes, (0, 0), mask)
        draw.ellipse(box, outline=(50, 50, 50, 255), width=scale)
    return img.resize((size, size), Image.LANCZOS)


class AddressMapperApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AddressMapper")
        self.geometry("1240x800")
        self.minsize(960, 600)

        self.table: io_addresses.AddressTable | None = None
        self.pin_state: dict[int, dict] = {}          # pos -> {lat, lon, label, marker}
        self.colors_by_pos: dict[int, set] = {}       # pos -> set of color names
        self._valid_positions: list[int] = []
        self._geo_cache: dict[str, object] = {}       # address -> GeocodeResult
        self.paint_color: str | None = None
        self.visible_colors: set = set(COLOR_ORDER)
        self._icon_cache: dict[tuple, ImageTk.PhotoImage] = {}

        self._build_ui()

    # --- icons -----------------------------------------------------------
    def _get_icon(self, key: tuple) -> ImageTk.PhotoImage:
        if key not in self._icon_cache:
            self._icon_cache[key] = ImageTk.PhotoImage(_render_dot(list(key)))
        return self._icon_cache[key]

    def _icon_for(self, pos: int) -> ImageTk.PhotoImage:
        cset = self.colors_by_pos.get(pos, set())
        return self._get_icon(tuple(c for c in COLOR_ORDER if c in cset))

    # --- UI construction -------------------------------------------------
    def _build_ui(self):
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(side="top", fill="x")
        self.btn_load = ttk.Button(bar, text="Load file…", command=self.on_load)
        self.btn_paste = ttk.Button(bar, text="Paste…", command=self.on_paste)
        self.btn_pins = ttk.Button(bar, text="Show Pins", command=self.on_show_pins, state="disabled")
        self.btn_save = ttk.Button(bar, text="Save…", command=self.on_save, state="disabled")
        self.btn_clear = ttk.Button(bar, text="Clear colors", command=self.on_clear_colors, state="disabled")
        for b in (self.btn_load, self.btn_paste, self.btn_pins, self.btn_save, self.btn_clear):
            b.pack(side="left", padx=(0, 6))
        self.count_var = tk.StringVar(value="No file loaded")
        ttk.Label(bar, textvariable=self.count_var).pack(side="right")

        paint = ttk.Frame(self, padding=(8, 0))
        paint.pack(side="top", fill="x")
        ttk.Label(paint, text="Click sets:").pack(side="left", padx=(0, 6))
        self.paint_buttons = {}
        for c in COLOR_ORDER:
            b = tk.Button(paint, text=c.capitalize(), width=7, relief="raised", bd=1,
                          bg=COLOR_HEX[c], fg=COLOR_FG[c], activebackground=COLOR_HEX[c],
                          command=lambda c=c: self._set_paint(c))
            b.pack(side="left", padx=2, pady=4)
            self.paint_buttons[c] = b
        ttk.Label(paint, text="(none = click to locate)").pack(side="left", padx=(8, 0))

        self.progress = ttk.Progressbar(self, mode="determinate")
        self.progress.pack(side="top", fill="x", padx=8)

        paned = ttk.Panedwindow(self, orient="horizontal")
        paned.pack(side="top", fill="both", expand=True, padx=8, pady=6)

        left = ttk.Frame(paned)
        self.tree = ttk.Treeview(left, columns=("address", "note"),
                                 show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="#")
        self.tree.column("#0", width=58, anchor="w", stretch=False)
        self.tree.heading("address", text="Address")
        self.tree.column("address", width=320, anchor="w")
        self.tree.heading("note", text="Status")
        self.tree.column("note", width=110, anchor="w", stretch=False)
        self.tree.tag_configure("invalid", foreground=INVALID_FG, background=INVALID_BG)
        self.tree.tag_configure("pending", background="white")
        self.tree.tag_configure("mapped", background="white")
        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self._on_tree_click)
        paned.add(left, weight=1)

        right = ttk.Frame(paned)
        flt = ttk.Frame(right, padding=(0, 0, 0, 4))
        flt.pack(side="top", fill="x")
        ttk.Label(flt, text="Show on map:").pack(side="left", padx=(0, 6))
        self.filter_vars = {}
        for c in COLOR_ORDER:
            v = tk.BooleanVar(value=True)
            cb = tk.Checkbutton(flt, text=c.capitalize(), variable=v, fg=COLOR_HEX[c],
                                command=self._refresh_filter)
            cb.pack(side="left")
            self.filter_vars[c] = v
        self.map = tkintermapview.TkinterMapView(right, corner_radius=0)
        self.map.pack(side="top", fill="both", expand=True)
        self.map.set_position(*DEFAULT_POS)
        self.map.set_zoom(DEFAULT_ZOOM)
        paned.add(right, weight=3)

        info = ttk.Frame(self, padding=(8, 4))
        info.pack(side="bottom", fill="x")
        self.info_var = tk.StringVar(value="Load a CSV/Excel file or Paste addresses to begin.")
        ttk.Label(info, textvariable=self.info_var, anchor="w", justify="left").pack(fill="x")

    # --- paint / filter --------------------------------------------------
    def _set_paint(self, color: str):
        self.paint_color = None if self.paint_color == color else color
        for c, b in self.paint_buttons.items():
            if c == self.paint_color:
                b.config(relief="sunken", bd=4)
            else:
                b.config(relief="raised", bd=1)
        if self.paint_color:
            self.info_var.set(f"Paint mode: click a pin or row to toggle {self.paint_color}.")
        else:
            self.info_var.set("Navigate mode: click a pin to find it in the list, or a row to center the map.")

    def _refresh_filter(self):
        self.visible_colors = {c for c in COLOR_ORDER if self.filter_vars[c].get()}
        for pos in self.pin_state:
            self._sync_pin_marker(pos)

    def _pin_visible(self, pos: int) -> bool:
        cset = self.colors_by_pos.get(pos, set())
        return (not cset) or bool(cset & self.visible_colors)

    # --- helpers ---------------------------------------------------------
    def _set_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        self.btn_load.config(state=state)
        self.btn_paste.config(state=state)
        self.btn_pins.config(state="disabled" if busy or not self.table else "normal")

    def _set_progress(self, done: int, total: int):
        self.progress["maximum"] = max(total, 1)
        self.progress["value"] = done
        self.info_var.set(f"Looking up locations… {done} / {total}")
        self.update_idletasks()

    def _update_counts(self):
        total = len(self.pin_state)
        if total == 0:
            self.count_var.set("No mapped addresses")
            return
        parts = []
        for c in COLOR_ORDER:
            n = sum(1 for pos, s in self.colors_by_pos.items() if c in s and pos in self.pin_state)
            parts.append(f"{c[0].upper()}:{n}")
        self.count_var.set(f"{total} pins    " + "  ".join(parts))

    def _populate_list(self) -> dict:
        self.tree.delete(*self.tree.get_children())
        counts = {"valid": 0, "duplicate": 0, "empty": 0, "other": 0}
        for pos in range(len(self.table.df)):
            ok, reason = self.table.validate(pos)
            self.tree.insert("", "end", iid=str(pos), text=str(pos + 1),
                             values=(self.table.standardized_address(pos), "" if ok else reason),
                             tags=("pending" if ok else "invalid",))
            if ok:
                counts["valid"] += 1
            else:
                counts[reason if reason in counts else "other"] += 1
        return counts

    # --- load / paste ----------------------------------------------------
    def on_load(self):
        path = filedialog.askopenfilename(
            title="Open address file",
            filetypes=[("Address files", "*.csv *.xlsx *.xls"),
                       ("CSV", "*.csv"), ("Excel", "*.xlsx *.xls"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            table = io_addresses.load(path)
        except Exception as e:
            messagebox.showerror("Could not load file", str(e))
            return
        self.table = table
        self._reset_after_data_change()
        counts = self._populate_list()
        self.btn_pins.config(state="normal" if counts["valid"] else "disabled")
        self.info_var.set(f"Loaded {len(table.df)} rows from {os.path.basename(path)}. "
                          f"{table.detection_summary} {self._flag_summary(counts)} "
                          "Review the list, then Show Pins.")

    def on_paste(self):
        text = self._ask_paste_text()
        if text is None:
            return
        pairs = io_addresses.parse_pasted(text)
        if not pairs:
            self.info_var.set("Nothing to add - no addresses found in the pasted text.")
            return
        if self.table is None:
            self.table = io_addresses.make_table_from_pairs(pairs)
        else:
            io_addresses.append_pairs(self.table, pairs)
        # Map and pins are now stale until the next Show Pins.
        self._clear_markers()
        self.pin_state = {}
        counts = self._populate_list()
        self.btn_pins.config(state="normal" if counts["valid"] else "disabled")
        self.btn_save.config(state="disabled")
        self.btn_clear.config(state="disabled")
        self._update_counts()
        self.info_var.set(f"Added {len(pairs)} address(es). {self._flag_summary(counts)} "
                          "Click Show Pins to map them.")

    def _flag_summary(self, counts: dict) -> str:
        bits = []
        for key, label in (("empty", "empty"), ("duplicate", "duplicate"), ("other", "unusable")):
            if counts.get(key):
                bits.append(f"{counts[key]} {label}")
        return f"({', '.join(bits)} flagged, skipped when mapping)." if bits else ""

    def _reset_after_data_change(self):
        self._clear_markers()
        self.pin_state = {}
        self.colors_by_pos = {}
        self._geo_cache = {}
        self.btn_save.config(state="disabled")
        self.btn_clear.config(state="disabled")

    def _ask_paste_text(self) -> str | None:
        dlg = tk.Toplevel(self)
        dlg.title("Paste addresses")
        dlg.transient(self)
        dlg.geometry("560x360")
        ttk.Label(dlg, padding=(10, 8), justify="left", text=(
            "Paste one address per line, or paste rows copied straight from a "
            "spreadsheet (columns separated by tabs are detected automatically). "
            "Addresses are appended to the current list.")).pack(side="top", fill="x")
        txt = tk.Text(dlg, wrap="none", height=12)
        txt.pack(side="top", fill="both", expand=True, padx=10)
        txt.focus_set()
        result = {"text": None}
        btns = ttk.Frame(dlg, padding=(10, 8))
        btns.pack(side="bottom", fill="x")

        def ok():
            result["text"] = txt.get("1.0", "end")
            dlg.destroy()

        ttk.Button(btns, text="Add", command=ok).pack(side="right")
        ttk.Button(btns, text="Cancel", command=dlg.destroy).pack(side="right", padx=(0, 6))
        dlg.grab_set()
        self.wait_window(dlg)
        return result["text"]

    # --- geocode / show pins --------------------------------------------
    def on_show_pins(self):
        if not self.table:
            return
        self.table.compute_duplicates()
        self._valid_positions = [p for p in range(len(self.table.df)) if self.table.validate(p)[0]]
        if not self._valid_positions:
            messagebox.showwarning("No valid addresses", "Every row is empty, duplicate, or unusable.")
            return
        rows = self.table.geocode_inputs(self._valid_positions)
        self._set_busy(True)
        self.btn_pins.config(state="disabled")
        self.progress.config(value=0, maximum=len(rows))
        threading.Thread(target=self._geocode_worker, args=(rows,), daemon=True).start()

    def _geocode_worker(self, rows):
        def prog(done, total):
            self.after(0, self._set_progress, done, total)
        # Reuse cached results; only fetch addresses we haven't geocoded before.
        cached = {r["id"]: self._geo_cache[r["street"]] for r in rows if r["street"] in self._geo_cache}
        todo = [r for r in rows if r["street"] not in self._geo_cache]
        try:
            fetched = geocode(todo, progress=prog) if todo else {}
        except GeocodeError as e:
            self.after(0, self._geocode_failed, str(e))
            return
        for r in todo:
            res = fetched.get(r["id"])
            if res is not None:
                self._geo_cache[r["street"]] = res
        results = dict(cached)
        results.update(fetched)
        self.after(0, self._geocode_done, results)

    def _geocode_failed(self, msg: str):
        self._set_busy(False)
        self.info_var.set("Lookup failed.")
        messagebox.showerror("Location lookup failed", msg)

    def _geocode_done(self, results: dict):
        self._clear_markers()
        self.pin_state = {}
        lats, lons, not_found = [], [], 0
        for pos in self._valid_positions:
            res = results.get(pos)
            if res and res.matched:
                self.pin_state[pos] = {"lat": res.lat, "lon": res.lon,
                                       "label": self.table.display_label(pos), "marker": None}
                lats.append(res.lat)
                lons.append(res.lon)
                self.tree.set(str(pos), "note", "")
                self.tree.item(str(pos), tags=("mapped",))
            else:
                not_found += 1
                self.tree.set(str(pos), "note", "not located")
                self.tree.item(str(pos), tags=("invalid",))

        for pos in self.pin_state:
            self._sync_pin_marker(pos)
            self._update_row_icon(pos)

        matched = len(self.pin_state)
        total = len(self.table.df)
        self._set_busy(False)
        self.progress.config(value=0)
        if matched == 0:
            self.info_var.set("No addresses could be located. Check the detected columns.")
            messagebox.showwarning("No matches", "None of the addresses could be located.")
            return
        self.btn_save.config(state="normal")
        self.btn_clear.config(state="normal")
        self._fit_to_pins(lats, lons)
        self._update_counts()
        skipped = total - matched
        tail = f" ({skipped} skipped/not located)" if skipped else ""
        self.info_var.set(f"Mapped {matched} of {total} addresses{tail}. Arm a color and click "
                          "pins/rows to tag them, or Save to export with color columns.")

    def _fit_to_pins(self, lats, lons):
        if not lats:
            return
        if len(lats) == 1:
            self.map.set_position(lats[0], lons[0])
            self.map.set_zoom(15)
            return
        try:
            self.map.fit_bounding_box((max(lats), min(lons)), (min(lats), max(lons)))
        except Exception:
            self.map.set_position(sum(lats) / len(lats), sum(lons) / len(lons))
            self.map.set_zoom(12)

    # --- markers ---------------------------------------------------------
    def _clear_markers(self):
        try:
            self.map.delete_all_marker()
        except Exception:
            pass
        for st in self.pin_state.values():
            st["marker"] = None

    def _set_marker_icon(self, marker, icon):
        marker.icon = icon
        try:
            self.map.canvas.itemconfigure(marker.canvas_icon, image=icon)
        except Exception:
            pass  # off-screen marker redraws with the new icon when it returns

    def _sync_pin_marker(self, pos: int):
        st = self.pin_state.get(pos)
        if st is None:
            return
        should = self._pin_visible(pos)
        icon = self._icon_for(pos)
        if should and st["marker"] is None:
            m = self.map.set_marker(st["lat"], st["lon"], text=None, icon=icon,
                                    icon_anchor="center", command=self._on_marker_click, data=pos)
            st["marker"] = m
        elif should and st["marker"] is not None:
            self._set_marker_icon(st["marker"], icon)
        elif not should and st["marker"] is not None:
            st["marker"].delete()
            st["marker"] = None

    def _update_row_icon(self, pos: int):
        if self.tree.exists(str(pos)):
            self.tree.item(str(pos), image=self._icon_for(pos))

    # --- selection / tagging --------------------------------------------
    def _toggle_color(self, pos: int, color: str):
        if pos not in self.pin_state:
            return
        cset = self.colors_by_pos.setdefault(pos, set())
        if color in cset:
            cset.discard(color)
        else:
            cset.add(color)
        if not cset:
            self.colors_by_pos.pop(pos, None)
        self._sync_pin_marker(pos)
        self._update_row_icon(pos)
        self._update_counts()
        on = sorted(self.colors_by_pos.get(pos, set()), key=COLOR_ORDER.index)
        tags = ", ".join(on) if on else "none"
        self.info_var.set(f"[{tags}]  {self.table.standardized_address(pos)}")

    def _on_marker_click(self, marker):
        pos = getattr(marker, "data", None)
        if pos not in self.pin_state:
            return
        if self.paint_color:
            self._toggle_color(pos, self.paint_color)
        else:
            self.tree.selection_set(str(pos))
            self.tree.see(str(pos))
            self.info_var.set(self.table.standardized_address(pos))

    def _on_tree_click(self, event):
        if self.tree.identify_region(event.x, event.y) == "heading":
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        pos = int(iid)
        if self.paint_color:
            if pos in self.pin_state:
                self._toggle_color(pos, self.paint_color)
            else:
                self.info_var.set("That row isn't on the map - only mapped pins can be tagged.")
            return
        if pos in self.pin_state:
            st = self.pin_state[pos]
            self.map.set_position(st["lat"], st["lon"])
            self.info_var.set(self.table.standardized_address(pos))
        else:
            ok, reason = self.table.validate(pos)
            addr = self.table.standardized_address(pos)
            self.info_var.set(f"[{reason}]  {addr}" if not ok else f"{addr}  -  click Show Pins to map it.")

    def on_clear_colors(self):
        self.colors_by_pos = {}
        for pos in self.pin_state:
            self._sync_pin_marker(pos)
            self._update_row_icon(pos)
        self._update_counts()
        self.info_var.set("Cleared all color tags.")

    # --- save ------------------------------------------------------------
    def on_save(self):
        if not self.pin_state:
            messagebox.showinfo("Nothing to save", "Map some addresses first.")
            return
        is_xlsx = self.table.source_format == "xlsx"
        ext = ".xlsx" if is_xlsx else ".csv"
        types = [("Excel", "*.xlsx")] if is_xlsx else [("CSV", "*.csv")]
        base = os.path.splitext(os.path.basename(self.table.source_path or "addresses"))[0]
        path = filedialog.asksaveasfilename(
            title="Save with color tags", defaultextension=ext,
            filetypes=types, initialfile=f"{base}_tagged{ext}",
        )
        if not path:
            return
        try:
            n = self.table.save_with_colors(path, self.colors_by_pos, COLOR_ORDER)
        except Exception as e:
            messagebox.showerror("Save failed", str(e))
            return
        self.info_var.set(f"Saved {n} rows with color columns to {path}")
        messagebox.showinfo("Saved", f"Saved {n} rows (with a column per color) to:\n{path}")


def main():
    AddressMapperApp().mainloop()


if __name__ == "__main__":
    main()
