"""
session.py - keeps each user's uploaded data in memory for a limited time.

One Session = one uploaded file. Sessions expire after SESSION_TTL_MINUTES
of inactivity; their temporary files are deleted (privacy by default).
"""
from __future__ import annotations

import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field

import pandas as pd

from . import config
from .pipeline.clean import CleanResult, apply_spelling_fixes, clean_dataframe
from .pipeline.ingest import IngestedSheet
from .pipeline.profile import profile_dataframe
from .pipeline.sandbox import write_data_file
from .pipeline.understand import build_value_index


@dataclass
class SheetData:
    name: str
    ingested: IngestedSheet          # raw text data (never modified)
    cleaned: CleanResult             # cleaned copy + log
    profile: dict
    value_index: dict
    data_file: str                   # pickle used by the sandbox

    @property
    def df(self) -> pd.DataFrame:
        return self.cleaned.df


@dataclass
class Session:
    id: str
    filename: str
    folder: str
    sheets: dict = field(default_factory=dict)
    active_sheet: str = ""
    date_order: str | None = None
    context: dict = field(default_factory=lambda: {"last_plan": None, "resolved_terms": {}, "history": []})
    results: dict = field(default_factory=dict)      # message id -> full result DataFrame (for downloads)
    last_used: float = field(default_factory=time.time)
    extra_log: list = field(default_factory=list)

    @property
    def active(self) -> SheetData:
        return self.sheets[self.active_sheet]

    def all_frames(self) -> dict:
        return {name: s.df for name, s in self.sheets.items()}


def prepare_sheet(name: str, ingested: IngestedSheet, folder: str, date_order: str | None,
                  all_frames: dict | None = None, cleaned: CleanResult | None = None) -> SheetData:
    """Clean + profile one sheet and write the sandbox data file."""
    cleaned = cleaned or clean_dataframe(ingested.df, date_order)
    profile = profile_dataframe(cleaned.df, cleaned.semantic_types, ingested.column_map, config.PROFILE_SAMPLE_ROWS)
    value_index = build_value_index(cleaned.df, cleaned.semantic_types)
    safe_name = "".join(ch if ch.isalnum() else "_" for ch in name)
    data_file = os.path.join(folder, f"data_{safe_name}.pkl")
    write_data_file(data_file, cleaned.df, all_frames or {})
    return SheetData(name, ingested, cleaned, profile, value_index, data_file)


def refresh_data_files(session: Session) -> None:
    """Every sheet's sandbox file also carries all other sheets (for joins)."""
    frames = session.all_frames()
    for s in session.sheets.values():
        write_data_file(s.data_file, s.df, frames)


def apply_normalization(session: Session, column: str) -> int:
    """User clicked 'Apply' on a spelling suggestion: merge variants (logged)."""
    sheet = session.active
    canonical = next((c for c in sheet.cleaned.spelling_suggestions if c.lower() == str(column).lower()), column)
    groups = sheet.cleaned.spelling_suggestions.get(canonical)
    if not groups:
        return 0
    column = canonical
    new_df, changed = apply_spelling_fixes(sheet.df, column, groups)
    sheet.cleaned.df = new_df
    sheet.cleaned.log.append(f"'{column}': merged {changed} cell(s) into consistent spellings "
                             + "; ".join(f"{v} -> '{k}'" for k, v in groups.items()) + " (you approved this).")
    del sheet.cleaned.spelling_suggestions[column]
    session.sheets[sheet.name] = prepare_sheet(sheet.name, sheet.ingested, session.folder, session.date_order,
                                               cleaned=sheet.cleaned)
    refresh_data_files(session)
    return changed


class SessionStore:
    def __init__(self):
        self._sessions: dict = {}
        self._lock = threading.Lock()

    def create(self, filename: str) -> Session:
        sid = uuid.uuid4().hex
        folder = os.path.join(config.DATA_DIR, sid)
        os.makedirs(folder, exist_ok=True)
        s = Session(id=sid, filename=filename, folder=folder)
        with self._lock:
            self._sessions[sid] = s
        return s

    def get(self, sid: str) -> Session | None:
        self.cleanup()
        with self._lock:
            s = self._sessions.get(sid)
        if s:
            s.last_used = time.time()
        return s

    def delete(self, sid: str) -> None:
        with self._lock:
            s = self._sessions.pop(sid, None)
        if s:
            shutil.rmtree(s.folder, ignore_errors=True)

    def cleanup(self) -> None:
        """Delete sessions (and their files) that have been idle longer than the TTL."""
        limit = time.time() - config.SESSION_TTL_MINUTES * 60
        with self._lock:
            old = [sid for sid, s in self._sessions.items() if s.last_used < limit]
        for sid in old:
            self.delete(sid)


store = SessionStore()


def session_from_file(path: str, filename: str, date_order: str | None = None) -> Session:
    """Upload flow: read the file, clean + profile every sheet, return a new Session."""
    from .pipeline.ingest import load_file
    raw_sheets = load_file(path, filename, config.MAX_UPLOAD_MB)
    session = store.create(filename)
    session.date_order = date_order
    for name, ingested in raw_sheets.items():
        session.sheets[name] = prepare_sheet(name, ingested, session.folder, date_order)
    session.active_sheet = next(iter(session.sheets))
    refresh_data_files(session)
    return session


def reclean_with_date_order(session: Session, date_order: str) -> None:
    """User answered the dd/mm vs mm/dd question: re-clean every sheet with that choice."""
    session.date_order = date_order
    for name, sheet in list(session.sheets.items()):
        session.sheets[name] = prepare_sheet(name, sheet.ingested, session.folder, date_order)
    refresh_data_files(session)
