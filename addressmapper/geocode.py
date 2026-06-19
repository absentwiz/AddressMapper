"""Geocode addresses with the US Census Geocoder (no API key required).

Primary path is the batch endpoint (fast: up to ~10k records per request, sent
in chunks here for progress reporting). Rows the batch can't match are retried
one at a time against the single-line endpoint, which sometimes succeeds where
the strict batch parser fails.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass

import requests

BATCH_URL = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"
ONELINE_URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
BENCHMARK = "Public_AR_Current"
CHUNK_SIZE = 1000          # records per batch request
BATCH_TIMEOUT = 180        # seconds; the batch endpoint can be slow
ONELINE_TIMEOUT = 30
_HEADERS = {"User-Agent": "AddressMapper/1.0 (route-planning tool)"}


class GeocodeError(Exception):
    pass


@dataclass
class GeocodeResult:
    id: int
    matched: bool
    lat: float | None = None
    lon: float | None = None
    matched_address: str = ""
    note: str = ""


def _build_batch_csv(rows) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    for r in rows:
        w.writerow([r["id"], r.get("street", ""), r.get("city", ""),
                    r.get("state", ""), r.get("zip", "")])
    return buf.getvalue()


def _parse_batch_response(text: str) -> dict[int, GeocodeResult]:
    out: dict[int, GeocodeResult] = {}
    reader = csv.reader(io.StringIO(text))
    for fields in reader:
        if not fields:
            continue
        try:
            rid = int(fields[0])
        except (ValueError, IndexError):
            continue
        status = fields[2] if len(fields) > 2 else "No_Match"
        if status == "Match" and len(fields) >= 6 and fields[5]:
            try:
                lon_str, lat_str = fields[5].split(",")
                out[rid] = GeocodeResult(
                    id=rid, matched=True,
                    lat=float(lat_str), lon=float(lon_str),
                    matched_address=fields[4] if len(fields) > 4 else "",
                )
                continue
            except (ValueError, IndexError):
                pass
        out[rid] = GeocodeResult(id=rid, matched=False, note=status)
    return out


def _batch_chunk(session: requests.Session, rows) -> dict[int, GeocodeResult]:
    csv_data = _build_batch_csv(rows)
    files = {"addressFile": ("addresses.csv", csv_data, "text/csv")}
    data = {"benchmark": BENCHMARK}
    resp = session.post(BATCH_URL, files=files, data=data, timeout=BATCH_TIMEOUT)
    resp.raise_for_status()
    return _parse_batch_response(resp.text)


def _oneline(session: requests.Session, address: str) -> GeocodeResult | None:
    params = {"address": address, "benchmark": BENCHMARK, "format": "json"}
    resp = session.get(ONELINE_URL, params=params, timeout=ONELINE_TIMEOUT)
    resp.raise_for_status()
    matches = resp.json().get("result", {}).get("addressMatches", [])
    if not matches:
        return None
    c = matches[0]["coordinates"]
    return GeocodeResult(
        id=-1, matched=True, lat=float(c["y"]), lon=float(c["x"]),
        matched_address=matches[0].get("matchedAddress", ""),
    )


def geocode(rows, progress=None, retry_unmatched=True) -> dict[int, GeocodeResult]:
    """Geocode ``rows`` (dicts from AddressTable.geocode_inputs()).

    ``progress(done, total)`` is called as work completes. Returns a dict
    keyed by row id. Raises GeocodeError on network/HTTP failure.
    """
    total = len(rows)
    if total == 0:
        return {}
    results: dict[int, GeocodeResult] = {}
    done = 0
    by_id = {r["id"]: r for r in rows}

    with requests.Session() as session:
        session.headers.update(_HEADERS)
        try:
            for start in range(0, total, CHUNK_SIZE):
                chunk = rows[start:start + CHUNK_SIZE]
                # Census batch needs a street value; rows without one go to fallback.
                geocodable = [r for r in chunk if r.get("street")]
                empty = [r for r in chunk if not r.get("street")]
                if geocodable:
                    results.update(_batch_chunk(session, geocodable))
                for r in empty:
                    results[r["id"]] = GeocodeResult(id=r["id"], matched=False, note="No address")
                done += len(chunk)
                if progress:
                    progress(min(done, total), total)
        except requests.RequestException as e:
            raise GeocodeError(f"Census batch request failed: {e}") from e

        # Ensure every id has an entry.
        for r in rows:
            results.setdefault(r["id"], GeocodeResult(id=r["id"], matched=False, note="No result"))

        if retry_unmatched:
            unmatched = [rid for rid, res in results.items()
                         if not res.matched and by_id[rid].get("street")]
            for i, rid in enumerate(unmatched):
                r = by_id[rid]
                addr = ", ".join(p for p in (r["street"], r.get("city", ""),
                                             r.get("state", ""), r.get("zip", "")) if p)
                try:
                    single = _oneline(session, addr)
                    if single:
                        single.id = rid
                        results[rid] = single
                except requests.RequestException:
                    pass  # leave it marked unmatched
                if progress:
                    progress(total, total)  # keep the bar pinned at full during retries

    return results
