"""Derived local full-text index for the existing podcast library."""
from contextlib import closing
from pathlib import Path
import sqlite3
import unicodedata

INDEX_NAME = "knowledge-search-v1.sqlite3"


def normalize(text):
    return unicodedata.normalize("NFKC", text).lower()


def transcript_source(root, record):
    path = (record.get("paths") or {}).get("transcript")
    if not isinstance(path, str) or not path:
        return None
    source = (root / path).resolve()
    return source if source.is_relative_to(root) and source.is_file() else None


def signature(path):
    if path is None:
        return ""
    details = path.stat()
    return f"{path}:{details.st_mtime_ns}:{details.st_ctime_ns}:{details.st_size}"


def transcript_text(path):
    try:
        return normalize(path.read_text(encoding="utf-8")) if path else ""
    except (OSError, UnicodeError):
        return ""


def update(root, index_path, records, searchable):
    """Reconcile when needed; read transcript bodies only for changed episodes."""
    root = root.resolve()
    current = signature(index_path.resolve())
    path = index_path.with_name(INDEX_NAME)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS sync (name TEXT PRIMARY KEY, value TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS episodes
                     (id TEXT PRIMARY KEY, metadata TEXT, source TEXT)""")
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(id UNINDEXED, body, tokenize='trigram')")
        previous = db.execute("SELECT value FROM sync WHERE name = 'jsonl'").fetchone()
        if previous and previous[0] == current:
            return
        saved = {row[0]: row[1:] for row in db.execute("SELECT id, metadata, source, rowid FROM episodes")}
        live = set()
        for record in records:
            key = record.get("id")
            if not isinstance(key, str) or not key or key in live:
                continue
            live.add(key)
            metadata = searchable(record)
            source = transcript_source(root, record)
            stamp = signature(source)
            previous_row = saved.get(key)
            if previous_row and previous_row[:2] == (metadata, stamp):
                continue
            body = metadata + "\n" + transcript_text(source)
            if previous_row:
                rowid = previous_row[2]
                db.execute("DELETE FROM docs WHERE rowid = ?", (rowid,))
                db.execute("UPDATE episodes SET metadata = ?, source = ? WHERE rowid = ?", (metadata, stamp, rowid))
            else:
                rowid = db.execute("INSERT INTO episodes VALUES (?, ?, ?)", (key, metadata, stamp)).lastrowid
            db.execute("INSERT INTO docs (rowid, id, body) VALUES (?, ?, ?)", (rowid, key, body))
        for key in saved.keys() - live:
            db.execute("DELETE FROM docs WHERE rowid = ?", (saved[key][2],))
            db.execute("DELETE FROM episodes WHERE id = ?", (key,))
        db.execute("INSERT OR REPLACE INTO sync VALUES ('jsonl', ?)", (current,))


def search(root, index_path, records, terms, searchable, matches_record, limit):
    """Query trigrams for longer terms and literal substrings for short terms."""
    update(root, index_path, records, searchable)
    phrases = ['"' + word.replace('"', '""') + '"' for word in terms if len(word) >= 3]
    short = [word for word in terms if len(word) < 3]
    conditions = (["docs MATCH ?"] if phrases else []) + ["instr(body, ?) > 0"] * len(short)
    parameters = ([" AND ".join(phrases)] if phrases else []) + short
    sql = "SELECT id FROM docs WHERE " + " AND ".join(conditions)
    sql += " ORDER BY rank, rowid" if phrases else " ORDER BY rowid"
    by_id = {record.get("id"): record for record in records}
    results = []
    with closing(sqlite3.connect(index_path.with_name(INDEX_NAME))) as db:
        for (key,) in db.execute(sql, parameters):
            record = by_id.get(key)
            if record and matches_record(record):
                results.append(record)
                if len(results) == max(1, limit):
                    break
    return results
