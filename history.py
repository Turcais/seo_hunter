# -*- coding: utf-8 -*-
"""
2187 LABS — Avcı · Geçmiş / Trend (SQLite)
Her tek-sayfa taramasını kaydeder; URL bazında skor trendini döndürür.
Seobility bunu yalnızca ücretli planda sunar — burada yerel ve ücretsiz.
"""
import os
import sqlite3
import time
from contextlib import closing

DB = os.path.join(os.path.dirname(__file__), "scans.db")


def _conn():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with closing(_conn()) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS scans(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT NOT NULL,
            keyword TEXT,
            score INTEGER,
            fail INTEGER, warn INTEGER, passed INTEGER,
            ts INTEGER NOT NULL)""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_url_ts ON scans(url, ts)")
        c.commit()


def save_scan(url, keyword, score, summary):
    try:
        with closing(_conn()) as c:
            c.execute("INSERT INTO scans(url,keyword,score,fail,warn,passed,ts) VALUES(?,?,?,?,?,?,?)",
                      (url, keyword or "", score,
                       summary.get("fail", 0), summary.get("warn", 0),
                       summary.get("pass", 0), int(time.time())))
            c.commit()
    except Exception:
        pass


def get_history(url, limit=30):
    try:
        with closing(_conn()) as c:
            rows = c.execute(
                "SELECT score,fail,warn,ts FROM scans WHERE url=? ORDER BY ts DESC LIMIT ?",
                (url, limit)).fetchall()
        rows = list(reversed([dict(r) for r in rows]))
        if not rows:
            return {"url": url, "count": 0, "points": []}
        first, last = rows[0]["score"], rows[-1]["score"]
        return {"url": url, "count": len(rows),
                "delta": last - first if len(rows) > 1 else 0,
                "best": max(r["score"] for r in rows),
                "points": rows}
    except Exception:
        return {"url": url, "count": 0, "points": []}


def recent_urls(limit=10):
    try:
        with closing(_conn()) as c:
            rows = c.execute("""SELECT url, MAX(ts) ts, COUNT(*) n,
                (SELECT score FROM scans s2 WHERE s2.url=s1.url ORDER BY ts DESC LIMIT 1) last_score
                FROM scans s1 GROUP BY url ORDER BY ts DESC LIMIT ?""", (limit,)).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


init_db()
