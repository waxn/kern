"""Change one row of an app's SQLite database. Runs in a process of its own, **as the app's user**.

Kern never opens an app's database for writing itself: the worker starts this file's source with
``python -I -c`` through :func:`kernapps.isolation.run_as`, so a link or a trigger planted by the app can
only reach what the app could already write. Standard library only; the request arrives as JSON on stdin
and the answer leaves as JSON on stdout.
"""
import json
import sqlite3
import sys
from urllib.parse import quote

ROWID_NAMES = ("rowid", "_rowid_", "oid")


class Refused(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


def ident(name):
    return '"' + name.replace('"', '""') + '"'


def key_columns(con, table):
    """SQL expressions that name one row: the rowid, or the primary key of a WITHOUT ROWID table.
    Empty when rows cannot be told apart. (rowid names stay unquoted: a quoted unknown name is a string.)"""
    info = con.execute(f"PRAGMA table_info({ident(table)})").fetchall()
    taken = {r[1].lower() for r in info}
    for name in ROWID_NAMES:
        if name not in taken:
            try:
                con.execute(f"SELECT {name} FROM {ident(table)} LIMIT 0")
                return [name]
            except sqlite3.OperationalError:
                break
    return [ident(r[1]) for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]


def value(v):
    if v is None or isinstance(v, (str, float)):
        return v
    if isinstance(v, int):  # bool included
        return int(v) if -(2 ** 63) <= v < 2 ** 63 else float(v)
    raise Refused("A value must be text, a number or empty.")


def change(con, req):
    table, op = req.get("table"), req.get("op")
    kind = con.execute("SELECT type FROM sqlite_master WHERE name = ? AND type IN ('table','view')", (table,)).fetchone()
    if kind is None:
        raise Refused("No such table.", 404)
    if kind[0] != "table":
        raise Refused("A view cannot be edited. Edit the table it reads from.")
    cols = {r[1] for r in con.execute(f"PRAGMA table_info({ident(table)})")}

    def named(field):
        got = req.get(field) or {}
        if not isinstance(got, dict) or any(c not in cols for c in got):
            raise Refused("No such column.")
        return [(ident(c), value(v)) for c, v in got.items()]

    values = named("values")
    if op == "insert":
        if values:
            names = ", ".join(c for c, _ in values)
            marks = ", ".join("?" for _ in values)
            con.execute(f"INSERT INTO {ident(table)} ({names}) VALUES ({marks})", [v for _, v in values])
        else:
            con.execute(f"INSERT INTO {ident(table)} DEFAULT VALUES")
        return
    if op not in ("update", "delete"):
        raise Refused("Unknown change.")
    keys = key_columns(con, table)
    try:
        key = json.loads(req.get("key") or "")
    except (TypeError, ValueError):
        key = None
    if not keys or not isinstance(key, list) or len(key) != len(keys):
        raise Refused("That row cannot be told apart from the others.")
    # The row must still hold what the caller saw, so a change made meanwhile is never overwritten.
    seen = named("expect")
    tests, args = [f"{c} IS ?" for c in keys], [value(v) for v in key]
    for c, v in seen:
        if isinstance(v, str):  # integers too large for a browser (and infinity) arrive as text
            tests.append(f"({c} IS ? OR (typeof({c}) IN ('integer','real') AND lower(CAST({c} AS TEXT)) IS ?))")
            args += [v, v]
        else:
            tests.append(f"{c} IS ?")
            args.append(v)
    where = " AND ".join(tests)
    if op == "delete":
        cur = con.execute(f"DELETE FROM {ident(table)} WHERE {where}", args)
    else:
        if not values:
            raise Refused("Nothing to change.")
        sets, new = [], []
        for c, v in values:
            if isinstance(v, str):  # a large integer sent as text stays an integer, also in a column without a type
                sets.append(f"{c} = CASE WHEN typeof({c}) = 'integer' AND CAST(CAST(? AS INTEGER) AS TEXT) = ? "
                            f"THEN CAST(? AS INTEGER) ELSE ? END")
                new += [v] * 4
            else:
                sets.append(f"{c} = ?")
                new.append(v)
        cur = con.execute(f"UPDATE {ident(table)} SET {', '.join(sets)} WHERE {where}", new + args)
    if cur.rowcount != 1:
        raise Refused("The row changed or is gone. Reload and try again.", 409)


def run(req):
    con = sqlite3.connect(f"file:{quote(req['path'])}?mode=rw", uri=True, timeout=5.0, isolation_level=None)
    try:
        con.text_factory = lambda b: b.decode("utf-8", "replace")
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        change(con, req)
        con.execute("COMMIT")
    finally:
        con.close()  # rolls back whatever was not committed


def main():
    try:
        run(json.load(sys.stdin))
        out = {"ok": True}
    except Refused as e:
        out = {"error": str(e), "status": e.status}
    except sqlite3.IntegrityError as e:
        out = {"error": f"The database refused it: {e}"[:300], "status": 400}
    except Exception as e:  # the answer must always be JSON
        out = {"error": f"SQL error: {e}"[:300], "status": 400}
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
