"""Tkinter GUI for AddressMapper.

Layout: a reviewable address list on the left, a road map on the right.

Workflow: Load file -> review the parsed addresses in the list (rows that
didn't parse into a usable address are flagged in red) -> Show Pins (geocodes
the valid rows only and drops the flagged ones) -> click pins or list rows to
include/exclude (green = in, grey = out, kept in sync both ways) -> Save
selected writes the included rows back in the input's format.
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import tkintermapview

from . import io_addresses
from .geocode import GeocodeError, geocode

# Map marker colors: (circle, outline)
SELECTED = ("#1f8b4c", "#0d5c2e")
DESELECTED = ("#9aa0a6", "#5f6368")
# List row backgrounds / foreground
SEL_BG = "#d5f5e3"
DESEL_BG = "#e9e9e9"
INVALID_FG = "#c0392b"
INVALID_BG = "#fdecea"

DEFAULT_POS = (39.8283, -98.5795)  # geographic center of the contiguous US
DEFAULT_ZOOM = 4


class AddressMapperApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AddressMapper")
        self.geometry("1200x780")
        self.minsize(900, 580)

        self.table: io_addresses.AddressTable | None = None
        self.pins: list[dict] = []
        self._pin_by_pos: dict[int, dict] = {}
        self._valid_positions: list[int] = []

        self._build_ui()

    # --- UI construction -------------------------------------------------
    def _build_ui(self):
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(side="top", fill="x")
        self.btn_load = ttk.Button(bar, text="Load file…", command=self.on_load)
        self.btn_pins = ttk.Button(bar, text="Show Pins", command=self.on_show_pins, state="disabled")
        self.btn_all = ttk.Button(bar, text="Select all", command=lambda: self.set_all(True), state="disabled")
        self.btn_none = ttk.Button(bar, text="Clear", command=lambda: self.set_all(False), state="disabled")
        self.btn_save = ttk.Button(bar, text="Save selected…", command=self.on_save, state="disabled")
        for b in (self.btn_load, self.btn_pins, self.btn_all, self.btn_none, self.btn_save):
            b.pack(side="left", padx=(0, 6))
        self.count_var = tk.StringVar(value="No file loaded")
        ttk.Label(bar, textvariable=self.count_var).pack(side="right")

        self.progress = ttk.Progressbar(self, mode="determinate")
        self.progress.pack(side="top", fill="x", padx=8)

        paned = ttk.Panedwindow(self, orient="horizontal")
        paned.pack(side="top", fill="both", expand=True, padx=8, pady=6)

        # Left: address list
        left = ttk.Frame(paned)
        self.tree = ttk.Treeview(left, columns=("address", "note"),
                                 show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="#")
        self.tree.column("#0", width=46, anchor="e", stretch=False)
        self.tree.heading("address", text="Address")
        self.tree.column("address", width=320, anchor="w")
        self.tree.heading("note", text="Status")
        self.tree.column("note", width=110, anchor="w", stretch=False)
        self.tree.tag_configure("invalid", foreground=INVALID_FG, background=INVALID_BG)
        self.tree.tag_configure("selected", background=SEL_BG)
        self.tree.tag_configure("deselected", background=DESEL_BG)
        self.tree.tag_configure("pending", background="white")
        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self._on_tree_click)
        paned.add(left, weight=1)

        # Right: map
        right = ttk.Frame(paned)
        self.map = tkintermapview.TkinterMapView(right, corner_radius=0)
        self.map.pack(fill="both", expand=True)
        self.map.set_position(*DEFAULT_POS)
        self.map.set_zoom(DEFAULT_ZOOM)
        paned.add(right, weight=3)

        info = ttk.Frame(self, padding=(8, 4))
        info.pack(side="bottom", fill="x")
        self.info_var = tk.StringVar(value="Load a CSV or Excel file to begin.")
        ttk.Label(info, textvariable=self.info_var, anchor="w", justify="left").pack(fill="x")

    # --- helpers ---------------------------------------------------------
    def _set_busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        self.btn_load.config(state=state)
        self.btn_pins.config(state="disabled" if busy or not self.table else "normal")

    def _set_progress(self, done: int, total: int):
        self.progress["maximum"] = max(total, 1)
        self.progress["value"] = done
        self.info_var.set(f"Looking up locations… {done} / {total}")
        self.update_idletasks()

    def _update_count(self):
        if not self.pins:
            self.count_var.set("No mapped addresses")
            return
        sel = sum(1 for p in self.pins if p["selected"])
        self.count_var.set(f"{sel} of {len(self.pins)} selected")

    # --- load ------------------------------------------------------------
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
        self.map.delete_all_marker()
        self.pins, self._pin_by_pos = [], {}
        invalid = self._populate_list()
        total = len(table.df)
        self.btn_pins.config(state="normal" if invalid < total else "disabled")
        self.btn_all.config(state="disabled")
        self.btn_none.config(state="disabled")
        self.btn_save.config(state="disabled")
        self._update_count()
        flagged = f" {invalid} flagged in red (skipped when mapping)." if invalid else ""
        self.info_var.set(f"Loaded {total} rows from {os.path.basename(path)}. "
                          f"{table.detection_summary}{flagged} Review the list, then Show Pins.")

    def _populate_list(self) -> int:
        """Fill the list with parsed addresses; return the invalid-row count."""
        self.tree.delete(*self.tree.get_children())
        invalid = 0
        for pos in range(len(self.table.df)):
            ok, reason = self.table.validate(pos)
            self.tree.insert(
                "", "end", iid=str(pos), text=str(pos + 1),
                values=(self.table.standardized_address(pos), "" if ok else reason),
                tags=("pending" if ok else "invalid",),
            )
            if not ok:
                invalid += 1
        return invalid

    # --- geocode / show pins --------------------------------------------
    def on_show_pins(self):
        if not self.table:
            return
        self._valid_positions = [p for p in range(len(self.table.df)) if self.table.validate(p)[0]]
        if not self._valid_positions:
            messagebox.showwarning("No valid addresses",
                                   "Every row is missing a usable address.")
            return
        rows = self.table.geocode_inputs(self._valid_positions)
        self._set_busy(True)
        self.btn_pins.config(state="disabled")
        self.progress.config(value=0, maximum=len(rows))
        threading.Thread(target=self._geocode_worker, args=(rows,), daemon=True).start()

    def _geocode_worker(self, rows):
        def prog(done, total):
            self.after(0, self._set_progress, done, total)
        try:
            results = geocode(rows, progress=prog)
        except GeocodeError as e:
            self.after(0, self._geocode_failed, str(e))
            return
        self.after(0, self._geocode_done, results)

    def _geocode_failed(self, msg: str):
        self._set_busy(False)
        self.info_var.set("Lookup failed.")
        messagebox.showerror("Location lookup failed", msg)

    def _geocode_done(self, results: dict):
        self.map.delete_all_marker()
        self.pins, self._pin_by_pos = [], {}
        lats, lons, not_found = [], [], 0
        for pos in self._valid_positions:
            res = results.get(pos)
            if res and res.matched:
                label = self.table.display_label(pos)
                m = self.map.set_marker(
                    res.lat, res.lon, text=label, command=self._on_marker_click,
                    marker_color_circle=SELECTED[0], marker_color_outside=SELECTED[1],
                )
                m.data = pos
                pin = {"pos": pos, "marker": m, "selected": True,
                       "lat": res.lat, "lon": res.lon, "label": label}
                self.pins.append(pin)
                self._pin_by_pos[pos] = pin
                self.tree.set(str(pos), "note", "")
                self.tree.item(str(pos), tags=("selected",))
                lats.append(res.lat)
                lons.append(res.lon)
            else:
                not_found += 1
                self.tree.set(str(pos), "note", "not located")
                self.tree.item(str(pos), tags=("invalid",))

        matched = len(self.pins)
        total = len(self.table.df)
        self._set_busy(False)
        self.progress.config(value=0)

        if matched == 0:
            self.info_var.set("No addresses could be located. Check the detected columns.")
            messagebox.showwarning("No matches", "None of the addresses could be located.")
            return

        self.btn_all.config(state="normal")
        self.btn_none.config(state="normal")
        self.btn_save.config(state="normal")
        self._fit_to_pins(lats, lons)
        self._update_count()
        skipped = total - matched
        tail = f" ({skipped} skipped/not located)" if skipped else ""
        self.info_var.set(f"Mapped {matched} of {total} addresses{tail}. "
                          f"Click pins or list rows to include/exclude, then Save selected.")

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

    # --- selection (kept in sync between map and list) -------------------
    def _recolor_pin(self, pin: dict):
        circle, outline = SELECTED if pin["selected"] else DESELECTED
        m = pin["marker"]
        m.marker_color_circle = circle      # so off-screen redraws keep the color
        m.marker_color_outside = outline
        canvas = self.map.canvas            # repaint existing shapes immediately
        if getattr(m, "polygon", None) is not None:
            canvas.itemconfig(m.polygon, fill=outline, outline=outline)
        if getattr(m, "big_circle", None) is not None:
            canvas.itemconfig(m.big_circle, fill=circle, outline=outline)

    def _recolor_row(self, pos: int):
        pin = self._pin_by_pos[pos]
        self.tree.item(str(pos), tags=("selected" if pin["selected"] else "deselected",))

    def _toggle(self, pos: int):
        pin = self._pin_by_pos.get(pos)
        if pin is None:
            return
        pin["selected"] = not pin["selected"]
        self._recolor_pin(pin)
        self._recolor_row(pos)
        self.tree.selection_set(str(pos))
        self.tree.see(str(pos))
        self._update_count()
        state = "included" if pin["selected"] else "excluded"
        self.info_var.set(f"[{state}]  {self.table.standardized_address(pos)}")

    def _on_marker_click(self, marker):
        pos = getattr(marker, "data", None)
        if pos in self._pin_by_pos:
            self._toggle(pos)

    def _on_tree_click(self, event):
        if self.tree.identify_region(event.x, event.y) == "heading":
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        pos = int(iid)
        if pos in self._pin_by_pos:
            self._toggle(pos)
        else:
            ok, reason = self.table.validate(pos)
            addr = self.table.standardized_address(pos)
            if not ok:
                self.info_var.set(f"[skipped: {reason}]  {addr}")
            else:
                self.info_var.set(f"{addr}  -  click Show Pins to map it.")

    def set_all(self, selected: bool):
        for pin in self.pins:
            if pin["selected"] != selected:
                pin["selected"] = selected
                self._recolor_pin(pin)
                self._recolor_row(pin["pos"])
        self._update_count()

    # --- save ------------------------------------------------------------
    def on_save(self):
        selected = [p["pos"] for p in self.pins if p["selected"]]
        if not selected:
            messagebox.showinfo("Nothing selected", "Select at least one pin to save.")
            return
        is_xlsx = self.table.source_format == "xlsx"
        ext = ".xlsx" if is_xlsx else ".csv"
        types = [("Excel", "*.xlsx")] if is_xlsx else [("CSV", "*.csv")]
        base = os.path.splitext(os.path.basename(self.table.source_path))[0]
        path = filedialog.asksaveasfilename(
            title="Save selected addresses", defaultextension=ext,
            filetypes=types, initialfile=f"{base}_route{ext}",
        )
        if not path:
            return
        try:
            n = self.table.save_subset(path, selected)
        except Exception as e:
            messagebox.showerror("Save failed", str(e))
            return
        self.info_var.set(f"Saved {n} addresses to {path}")
        messagebox.showinfo("Saved", f"Saved {n} selected addresses to:\n{path}")


def main():
    AddressMapperApp().mainloop()


if __name__ == "__main__":
    main()
