"""为每次 SQLite 操作提供独立连接与事务。"""

import sqlite3
from contextlib import contextmanager


def connect(path):
    connection = sqlite3.connect(path, timeout=15)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        connection.close()
        raise
    return connection


@contextmanager
def transaction(connection, *, write=False):
    """读查询共享快照，写操作在读余额或判定结果前取得写锁。"""
    connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    with connection:
        yield connection
