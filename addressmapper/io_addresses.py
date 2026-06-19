"""Load and save address tables (CSV or XLSX) with flexible column detection.

The same object remembers the source format and column layout so a selected
subset can be written back out in exactly the same shape as the input.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import pandas as pd

# Header keywords -> logical field. Matched case-insensitively against the
# normalized (lowercased, stripped) column name.
_STREET_KEYS = ("street", "address", "addr", "address1", "street_address", "add", "location")
_CITY_KEYS = ("city", "town", "municipality")
_STATE_KEYS = ("state", "province", "st", "region")
_ZIP_KEYS = ("zip", "zipcode", "zip_code", "postal", "postal_code", "postcode", "post_code")
_NAME_KEYS = ("name", "business", "company", "customer", "account", "client")

SUPPORTED_EXTS = (".csv", ".xlsx", ".xls")

# CSV encodings tried in order. latin-1 maps every byte, so it never raises and
# acts as a final fallback. Real-world Excel-exported CSVs are usually cp1252.
_CSV_ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")

# Content-based detection: a column is "address-like" if many of its values
# contain a US ZIP or a street-type suffix. Used when header names don't reveal
# which column holds the address (e.g. a column named "#SPILL!").
_ZIP_RE = re.compile(r"\b\d{5}(?:-\d{4})?\b")
_STREET_SUFFIXES = {
    "st", "street", "ave", "avenue", "rd", "road", "blvd", "dr", "drive", "ln", "lane",
    "ct", "court", "way", "pl", "place", "hwy", "pkwy", "cir", "circle", "ter", "terrace",
    "trl", "trail", "loop", "sq", "square", "pike", "run", "path", "row", "xing", "crossing",
    "aly", "alley", "blvd", "cv", "cove", "pt", "point", "ridge", "rdg", "hwy",
}


def _address_score(series) -> float:
    """Fraction of non-empty values that look like a street address."""
    vals = [str(v).strip() for v in series.tolist() if str(v).strip()]
    vals = vals[:80]
    if not vals:
        return 0.0
    hits = 0
    for v in vals:
        tokens = set(re.findall(r"[a-z]+", v.lower()))
        if _ZIP_RE.search(v) or (tokens & _STREET_SUFFIXES):
            hits += 1
    return hits / len(vals)


def _norm(col: str) -> str:
    return str(col).strip().lower().replace(" ", "_")


def _find(columns, keys, exclude=()):
    """Return the first column whose normalized name matches a key.

    Exact/normalized-equal matches win over substring matches so that, e.g.,
    a literal ``zip`` column is preferred and ``state`` never steals a column
    that merely contains the substring elsewhere.
    """
    norms = {c: _norm(c) for c in columns if c not in exclude}
    for col, n in norms.items():
        if n in keys:
            return col
    for col, n in norms.items():
        if any(k in n for k in keys):
            return col
    return None


@dataclass
class AddressTable:
    df: pd.DataFrame
    source_path: str
    source_format: str  # "csv" or "xlsx"
    street_col: str | None = None
    city_col: str | None = None
    state_col: str | None = None
    zip_col: str | None = None
    name_col: str | None = None
    combined: bool = False  # True when a single column holds the whole address
    sheet_name: str | None = None
    encoding: str = "utf-8"  # source encoding, preserved on save for CSVs
    _detect_notes: list = field(default_factory=list)

    # --- detection -------------------------------------------------------
    @classmethod
    def detect(cls, df: pd.DataFrame, path: str, fmt: str, sheet_name=None,
               encoding: str = "utf-8") -> "AddressTable":
        cols = list(df.columns)
        street = _find(cols, _STREET_KEYS)
        city = _find(cols, _CITY_KEYS, exclude={street})
        state = _find(cols, _STATE_KEYS, exclude={street, city})
        zipc = _find(cols, _ZIP_KEYS, exclude={street, city, state})
        name = _find(cols, _NAME_KEYS, exclude={street, city, state, zipc})

        # Separate-column layout requires a street plus at least a city or zip.
        if street and (city or zipc):
            combined = False
        else:
            # Single combined-address column. Header names didn't reveal a clean
            # layout, so pick the column whose *values* look most address-like
            # (handles garbage headers like "#SPILL!"). Fall back to the street
            # keyword guess, then the first non-name column.
            combined = True
            scores = {c: _address_score(df[c]) for c in cols}
            best = max(scores, key=scores.get) if scores else None
            if best is not None and scores[best] >= 0.5:
                street = best
            elif not street:
                street = next((c for c in cols if c != name), cols[0] if cols else None)
            # If the chosen address column was also matched as the name, drop the
            # name so the label falls back to the address.
            if name == street:
                name = None
            city = state = zipc = None

        return cls(
            df=df, source_path=path, source_format=fmt,
            street_col=street, city_col=city, state_col=state, zip_col=zipc,
            name_col=name, combined=combined, sheet_name=sheet_name, encoding=encoding,
        )

    # --- per-row accessors ----------------------------------------------
    def _cell(self, pos: int, col: str | None) -> str:
        if not col:
            return ""
        val = self.df.iloc[pos][col]
        return "" if val is None else str(val).strip()

    def geocode_inputs(self, positions=None) -> list[dict]:
        """One dict per row: id (row position) + street/city/state/zip.

        ``positions`` restricts output to those row positions (used to skip
        rows flagged invalid). For combined layouts the whole address goes in
        ``street`` and the other fields are left blank; Census accepts that.
        """
        if positions is None:
            positions = range(len(self.df))
        rows = []
        for pos in positions:
            if self.combined:
                # Collapse internal whitespace/newlines into one clean line.
                rows.append({"id": pos, "street": self.standardized_address(pos),
                             "city": "", "state": "", "zip": ""})
            else:
                rows.append({
                    "id": pos,
                    "street": self._cell(pos, self.street_col),
                    "city": self._cell(pos, self.city_col),
                    "state": self._cell(pos, self.state_col),
                    "zip": self._cell(pos, self.zip_col),
                })
        return rows

    def standardized_address(self, pos: int) -> str:
        """Single-line address parsed from the detected columns, e.g.
        ``1600 Pennsylvania Ave NW, Washington, DC 20500``."""
        if self.combined:
            return " ".join(self._cell(pos, self.street_col).split())
        street = self._cell(pos, self.street_col)
        city = self._cell(pos, self.city_col)
        region = " ".join(p for p in (self._cell(pos, self.state_col),
                                      self._cell(pos, self.zip_col)) if p)
        return ", ".join(p for p in (street, city, region) if p)

    def validate(self, pos: int) -> tuple[bool, str]:
        """Return (is_valid, reason). Invalid rows are flagged in the list and
        skipped when mapping."""
        if self.combined:
            addr = " ".join(self._cell(pos, self.street_col).split())
            if not addr:
                return False, "empty"
            if len(addr) < 4:
                return False, "too short"
            return True, ""
        street = self._cell(pos, self.street_col)
        if not street:
            return False, "missing street"
        if not self._cell(pos, self.zip_col) and not (
                self._cell(pos, self.city_col) and self._cell(pos, self.state_col)):
            return False, "missing city/ZIP"
        return True, ""

    def full_address(self, pos: int) -> str:
        return self.standardized_address(pos)

    def display_label(self, pos: int) -> str:
        label = self._cell(pos, self.name_col) or self._cell(pos, self.street_col)
        return label if len(label) <= 28 else label[:27] + "…"

    # --- save ------------------------------------------------------------
    def save_subset(self, path: str, positions) -> int:
        """Write the rows at ``positions`` to ``path`` in the source format.

        Columns and their order are preserved exactly as loaded.
        """
        ordered = sorted(set(positions))
        out = self.df.iloc[ordered].copy()
        ext = os.path.splitext(path)[1].lower()
        fmt = "xlsx" if ext in (".xlsx", ".xls") else "csv"
        if fmt == "xlsx":
            out.to_excel(path, index=False, sheet_name=self.sheet_name or "Sheet1")
        else:
            # Preserve the input's encoding so special characters round-trip.
            out.to_csv(path, index=False, encoding=self.encoding)
        return len(out)

    @property
    def detection_summary(self) -> str:
        if self.combined:
            return f"Address column detected: '{self.street_col}'."
        bits = [f"street='{self.street_col}'"]
        if self.city_col:
            bits.append(f"city='{self.city_col}'")
        if self.state_col:
            bits.append(f"state='{self.state_col}'")
        if self.zip_col:
            bits.append(f"zip='{self.zip_col}'")
        return "Columns detected: " + ", ".join(bits) + "."


def _read_csv_any_encoding(path: str):
    """Read a CSV trying several encodings (Excel often exports cp1252, not
    UTF-8). Returns (DataFrame, encoding_used)."""
    last_err = None
    for enc in _CSV_ENCODINGS:
        try:
            df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding=enc)
            # Report utf-8 (not the BOM-stripping alias) so save writes plain utf-8.
            return df, ("utf-8" if enc == "utf-8-sig" else enc)
        except (UnicodeDecodeError, UnicodeError) as e:
            last_err = e
    raise last_err  # latin-1 never raises, so this is effectively unreachable


def load(path: str) -> AddressTable:
    ext = os.path.splitext(path)[1].lower()
    if ext not in SUPPORTED_EXTS:
        raise ValueError(f"Unsupported file type '{ext}'. Use CSV or XLSX.")
    encoding = "utf-8"
    if ext == ".csv":
        df, encoding = _read_csv_any_encoding(path)
        fmt, sheet = "csv", None
    else:
        # Read the first sheet; remember its name for round-tripping.
        xls = pd.read_excel(path, dtype=str, sheet_name=0)
        df = xls.fillna("")
        fmt = "xlsx"
        try:
            sheet = pd.ExcelFile(path).sheet_names[0]
        except Exception:
            sheet = "Sheet1"
    df = df.reset_index(drop=True)
    if df.empty or len(df.columns) == 0:
        raise ValueError("File contains no rows or columns.")
    return AddressTable.detect(df, path, fmt, sheet_name=sheet, encoding=encoding)
