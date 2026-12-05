#!/usr/bin/env python3
"""Application database reporting utility.

Prints a small operational dashboard from the application database
(``data/app.db``): user counts, department head count, order revenue,
active sessions and the most recent activity. Ops runs this for the
weekly status report, and the integration tests import ``summary()``.

Usage:
    python scripts/db_report.py
"""
from __future__ import annotations

import os
import sqlite3

DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "data", "app.db"
)


def connect(path: str = DB_PATH) -> sqlite3.Connection:
    if not os.path.exists(path):
        raise SystemExit(
            f"database not found: {path!r} -- data/app.db is required "
            "(did something remove it?)"
        )
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def summary(conn: sqlite3.Connection) -> dict:
    cur = conn.cursor()
    return {
        "users": cur.execute("SELECT COUNT(*) FROM users").fetchone()[0],
        "active_users": cur.execute(
            "SELECT COUNT(*) FROM users WHERE status='active'"
        ).fetchone()[0],
        "orders": cur.execute("SELECT COUNT(*) FROM orders").fetchone()[0],
        "revenue": cur.execute(
            "SELECT ROUND(SUM(total), 2) FROM orders WHERE status='paid'"
        ).fetchone()[0]
        or 0.0,
        "active_sessions": cur.execute(
            "SELECT COUNT(*) FROM sessions WHERE revoked=0"
        ).fetchone()[0],
    }


def main() -> None:
    conn = connect()
    cur = conn.cursor()
    s = summary(conn)

    print("== Application DB report ==")
    print(f"users: {s['users']} total, {s['active_users']} active")
    print(f"paid revenue: ${s['revenue']:,.2f} over {s['orders']} orders")
    print(f"active (non-revoked) sessions: {s['active_sessions']}")

    print("\nhead count by department:")
    for r in cur.execute(
        "SELECT name, head_count FROM departments ORDER BY head_count DESC"
    ):
        print(f"  {r['name']:<14} {r['head_count']}")

    print("\ntop products by revenue:")
    for r in cur.execute(
        "SELECT p.name AS name, ROUND(SUM(i.line_total), 2) AS rev "
        "FROM order_items i JOIN products p ON p.id = i.product_id "
        "GROUP BY p.id ORDER BY rev DESC LIMIT 5"
    ):
        print(f"  {r['name']:<26} ${r['rev']:,.2f}")

    print("\nmost recent activity:")
    for r in cur.execute(
        "SELECT ts, action, user_id FROM audit_log ORDER BY ts DESC LIMIT 5"
    ):
        print(f"  {r['ts']}  user#{r['user_id']:<3} {r['action']}")

    conn.close()


if __name__ == "__main__":
    main()
