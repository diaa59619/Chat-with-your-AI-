"""
exporting.py - CSV / XLSX downloads that are safe to open in Excel.

"Formula injection": a cell like  =HYPERLINK("http://evil...")  would run as a
formula when the user opens the CSV in Excel. We prefix such text cells with
an apostrophe so Excel shows them as plain text.
"""
from __future__ import annotations

import io

import pandas as pd

DANGEROUS_START = ("=", "+", "-", "@", "\t", "\r")


def neutralize(value):
    if isinstance(value, str) and value.startswith(DANGEROUS_START):
        return "'" + value
    return value


def safe_for_export(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [neutralize(str(c)) for c in out.columns]
    for col in out.columns:
        if not pd.api.types.is_numeric_dtype(out[col]) and not pd.api.types.is_datetime64_any_dtype(out[col]):
            out[col] = out[col].map(neutralize)
    return out


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    return safe_for_export(df).to_csv(index=False).encode("utf-8-sig")  # BOM so Excel reads Unicode


def to_xlsx_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    safe_for_export(df).to_excel(buf, index=False, engine="openpyxl")
    return buf.getvalue()
