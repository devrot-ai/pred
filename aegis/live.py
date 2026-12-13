"""One SQLite data_version watcher per open dashboard."""

import asyncio
import sqlite3
from contextlib import closing


async def changes(path, interval=0.25):
    # data_version only has meaning across reads on the same connection.
    # Each subscriber receives an initial refresh, including after reconnects.
    with closing(sqlite3.connect(path, timeout=0)) as db:
        previous = None
        idle = 0
        while True:
            try:
                version = db.execute("PRAGMA data_version").fetchone()[0]
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
            else:
                if version != previous:
                    previous = version
                    idle = 0
                    yield "data: refresh\n\n"
                elif idle >= 15:
                    idle = 0
                    yield ": heartbeat\n\n"
            await asyncio.sleep(interval)
            idle += interval
