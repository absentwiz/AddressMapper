"""Offline smoke tests: column detection, geocode parsing, save round-trip,
and that the GUI module imports cleanly. No network or display required."""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

from addressmapper import io_addresses
from addressmapper import geocode

SAMPLE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "sample_data", "sample_addresses.csv")
ADDR0 = "1600 Pennsylvania Ave NW, Washington, DC 20500"


def test_separate_columns():
    t = io_addresses.load(SAMPLE)
    assert not t.combined, "should detect separate columns"
    assert t.street_col == "Street" and t.city_col == "City"
    assert t.state_col == "State" and t.zip_col == "Zip"
    assert t.name_col == "Name"
    rows = t.geocode_inputs()
    assert len(rows) == 18
    assert rows[0]["street"] == "1600 Pennsylvania Ave NW" and rows[0]["zip"] == "20500"
    assert t.full_address(0) == ADDR0
    assert t.display_label(0) == "The White House"
    print("OK separate-column detection")


def test_combined_column():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "combined.csv")
        pd.DataFrame({"Address": ["1600 Pennsylvania Ave NW, Washington, DC 20500",
                                  "101 Independence Ave SE, Washington, DC 20540"]}).to_csv(p, index=False)
        t = io_addresses.load(p)
        assert t.combined, "single column should be treated as combined"
        assert t.street_col == "Address"
        rows = t.geocode_inputs()
        assert rows[0]["street"].startswith("1600 Pennsylvania Ave NW")
        assert rows[0]["city"] == "" and rows[0]["zip"] == ""
    print("OK combined-column detection")


def test_geocode_parsing():
    # Simulated US Census addressbatch response (no header; lon,lat order).
    text = (
        '"0","1600 Pennsylvania Ave NW, Washington, DC, 20500","Match","Exact",'
        '"1600 PENNSYLVANIA AVE NW, WASHINGTON, DC, 20500","-77.0365,38.8977","12345","L"\n'
        '"1","nowhere","No_Match"\n'
    )
    parsed = geocode._parse_batch_response(text)
    assert parsed[0].matched and abs(parsed[0].lat - 38.8977) < 1e-6
    assert abs(parsed[0].lon + 77.0365) < 1e-6
    assert not parsed[1].matched
    # Batch CSV builder produces no header, id-first rows.
    csv_out = geocode._build_batch_csv([
        {"id": 0, "street": "1600 Pennsylvania Ave NW", "city": "Washington",
         "state": "DC", "zip": "20500"}])
    assert csv_out.strip().startswith("0,1600 Pennsylvania Ave NW,Washington,DC,20500")
    print("OK geocode parsing")


def test_save_roundtrip():
    t = io_addresses.load(SAMPLE)
    with tempfile.TemporaryDirectory() as d:
        # CSV subset
        out_csv = os.path.join(d, "route.csv")
        n = t.save_subset(out_csv, [2, 0, 5])
        assert n == 3
        back = pd.read_csv(out_csv, dtype=str)
        assert list(back.columns) == list(t.df.columns)  # column order preserved
        assert len(back) == 3
        # XLSX subset
        out_xlsx = os.path.join(d, "route.xlsx")
        t.save_subset(out_xlsx, [0, 1])
        back2 = pd.read_excel(out_xlsx, dtype=str)
        assert len(back2) == 2 and list(back2.columns) == list(t.df.columns)
    print("OK save round-trip (CSV + XLSX)")


def test_validation_and_standardize():
    t = io_addresses.load(SAMPLE)
    assert t.validate(0) == (True, "")
    assert t.standardized_address(0) == ADDR0
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "sep.csv")
        pd.DataFrame({"Street": ["", "1600 Pennsylvania Ave NW"], "City": ["Washington", "Washington"],
                      "State": ["DC", "DC"], "Zip": ["20500", "20500"]}).to_csv(p, index=False)
        st = io_addresses.load(p)
        assert st.validate(0)[0] is False and "street" in st.validate(0)[1]
        assert st.validate(1)[0] is True
        c = os.path.join(d, "comb.csv")
        pd.DataFrame({"Address": ["", "101 Independence Ave SE, Washington, DC 20540"]}).to_csv(c, index=False)
        ct = io_addresses.load(c)
        assert ct.combined and ct.validate(0)[0] is False and ct.validate(1)[0] is True
    print("OK validation + standardized address")


def test_messy_headers_and_encoding():
    # Mimics a real-world Excel export: cp1252 encoding, an accented name, the
    # address in a column with a garbage header ("#SPILL!"), and a blank row.
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "messy.csv")
        content = (
            "Record Type,Household: Account Name,#SPILL!,Notes\r\n"
            "Type A,JANE DOE Household,"
            "\"123 Example St, Springfield, Illinois 62701 United States\",\r\n"
            "Type B,JOHN R\xd6E Household,"
            "\"456 Sample Rd, Springfield, Illinois 62702 United States\",\r\n"
            ",,,\r\n"
        )
        with open(p, "wb") as f:
            f.write(content.encode("cp1252"))
        t = io_addresses.load(p)
        assert t.encoding == "cp1252"
        assert t.combined and t.street_col == "#SPILL!"
        assert t.name_col == "Household: Account Name"
        assert t.validate(0)[0] is True and t.validate(2)[0] is False  # blank row invalid
        assert t.standardized_address(0).startswith("123 Example St, Springfield")
        out = os.path.join(d, "out.csv")
        t.save_subset(out, [0, 1])
        back = pd.read_csv(out, dtype=str, encoding="cp1252", keep_default_na=False)
        assert list(back.columns) == ["Record Type", "Household: Account Name", "#SPILL!", "Notes"]
        assert "R\xd6E" in back.iloc[1]["Household: Account Name"]  # accent preserved
    print("OK messy headers + cp1252 encoding round-trip")


def test_parse_pasted():
    # One address per line.
    pairs = io_addresses.parse_pasted(
        "1600 Pennsylvania Ave NW, Washington, DC 20500\n"
        "101 Independence Ave SE, Washington, DC 20540\n")
    assert len(pairs) == 2 and pairs[0][1].startswith("1600 Pennsylvania")
    # Spreadsheet rows with a header line (tab-delimited, separate columns).
    tsv = ("Name\tStreet\tCity\tState\tZip\n"
           "White House\t1600 Pennsylvania Ave NW\tWashington\tDC\t20500\n")
    p2 = io_addresses.parse_pasted(tsv)
    assert len(p2) == 1 and p2[0][0] == "White House"
    assert p2[0][1] == "1600 Pennsylvania Ave NW, Washington, DC 20500"
    # Single combined-address column with a garbage-ish header.
    p3 = io_addresses.parse_pasted("Location\n101 Independence Ave SE, Washington, DC 20540\n")
    assert len(p3) == 1 and p3[0][1].startswith("101 Independence")
    print("OK parse pasted text")


def test_duplicates():
    t = io_addresses.load(SAMPLE)
    assert t.validate(0)[0] is True
    # Paste the same address as row 0; the repeat must be flagged duplicate.
    io_addresses.append_pairs(t, [("dupe", "1600 Pennsylvania Ave NW, Washington, DC 20500")])
    last = len(t.df) - 1
    assert t.validate(last) == (False, "duplicate")
    assert t.validate(0)[0] is True  # first occurrence stays valid
    print("OK duplicate detection")


def test_save_with_colors():
    t = io_addresses.load(SAMPLE)
    colors = {0: {"red", "green"}, 3: {"blue"}}
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "tagged.csv")
        n = t.save_with_colors(out, colors, ["red", "green", "blue", "yellow", "orange"])
        assert n == 18
        back = pd.read_csv(out, dtype=str, keep_default_na=False)
        for col in ("Red", "Green", "Blue", "Yellow", "Orange"):
            assert col in back.columns
        assert back.iloc[0]["Red"] == "TRUE" and back.iloc[0]["Green"] == "TRUE"
        assert back.iloc[0]["Blue"] == "" and back.iloc[3]["Blue"] == "TRUE"
    print("OK save with color columns")


def test_gui_imports():
    import addressmapper.app  # noqa: F401  (constructs nothing at import time)
    print("OK GUI module imports")


def test_gui_loads_list():
    import addressmapper.app as appmod
    app = appmod.AddressMapperApp()
    app.update()
    app.table = io_addresses.load(SAMPLE)
    counts = app._populate_list()
    assert counts["valid"] == 18 and counts["duplicate"] == 0
    assert len(app.tree.get_children()) == 18
    assert app.tree.set("0", "address") == ADDR0
    # Icon generation for a multi-color pin must not error.
    app.colors_by_pos[0] = {"red", "blue"}
    _ = app._icon_for(0)
    app.destroy()
    print("OK GUI builds split layout and populates list")


if __name__ == "__main__":
    test_separate_columns()
    test_combined_column()
    test_geocode_parsing()
    test_save_roundtrip()
    test_validation_and_standardize()
    test_messy_headers_and_encoding()
    test_parse_pasted()
    test_duplicates()
    test_save_with_colors()
    test_gui_imports()
    test_gui_loads_list()
    print("\nAll smoke tests passed.")
