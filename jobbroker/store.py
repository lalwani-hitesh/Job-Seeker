"""SQLite persistence so the service can be stopped and restarted safely.

Every entity (job, node, run) is stored as a JSON document. save() writes only
rows that changed since the last save, inside ONE transaction, so after a crash
the database always holds a consistent snapshot from a commit point.
"""
import json
import sqlite3
from dataclasses import asdict

TABLES = ("jobs", "nodes", "runs")


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        for table in TABLES:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS %s (id TEXT PRIMARY KEY, data TEXT NOT NULL)" % table)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, data TEXT NOT NULL)")
        self.db.commit()
        self._saved = {}      # (table, id) -> json text last written

    def is_empty(self):
        row = self.db.execute("SELECT 1 FROM meta WHERE key='state'").fetchone()
        return row is None

    def load(self):
        """Return (meta_dict, {table: [dict, ...]})."""
        meta = json.loads(self.db.execute(
            "SELECT data FROM meta WHERE key='state'").fetchone()[0])
        data = {}
        for table in TABLES:
            data[table] = []
            for row_id, text in self.db.execute("SELECT id, data FROM %s" % table):
                self._saved[(table, row_id)] = text
                data[table].append(json.loads(text))
        return meta, data

    def save(self, meta, jobs, nodes, runs):
        """jobs/nodes/runs: dicts id -> dataclass. meta: JSON-able dict."""
        with self.db:   # one transaction: all or nothing
            for table, items in (("jobs", jobs), ("nodes", nodes), ("runs", runs)):
                for item_id, item in items.items():
                    text = json.dumps(asdict(item), sort_keys=True)
                    if self._saved.get((table, item_id)) != text:
                        self.db.execute(
                            "INSERT OR REPLACE INTO %s (id, data) VALUES (?, ?)" % table,
                            (item_id, text))
                        self._saved[(table, item_id)] = text
            self.db.execute("INSERT OR REPLACE INTO meta (key, data) VALUES ('state', ?)",
                            (json.dumps(meta, sort_keys=True),))

    def close(self):
        self.db.close()
