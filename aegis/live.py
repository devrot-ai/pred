"""One change watcher per open dashboard."""

import asyncio
import sqlite3
from contextlib import closing

from .storage import is_postgres


async def changes(path, interval=0.25):
    if is_postgres(path):
        async for message in postgres_changes(path):
            yield message
        return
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


async def postgres_changes(path):
    import psycopg

    async with await psycopg.AsyncConnection.connect(path, autocommit=True) as db:
        await db.execute("LISTEN aegis_changes")
        yield "data: refresh\n\n"
        while True:
            async for _ in db.notifies(timeout=15, stop_after=1):
                yield "data: refresh\n\n"
                break
            else:
                yield ": heartbeat\n\n"
