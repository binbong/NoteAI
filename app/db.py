import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

# 数据库目录：Docker 可通过 NOTEAI_DATA_DIR 挂载卷
DB_DIR = Path(os.environ.get("NOTEAI_DATA_DIR", Path.home() / ".noteai"))
DB_PATH = DB_DIR / "notes.db"


def init_db() -> None:
    """初始化数据库目录和表结构"""
    DB_DIR.mkdir(parents=True, exist_ok=True)
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                domain TEXT NOT NULL DEFAULT 'work',
                classify_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS tags (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS note_tags (
                note_id INTEGER NOT NULL,
                tag_id INTEGER NOT NULL,
                PRIMARY KEY (note_id, tag_id),
                FOREIGN KEY (note_id) REFERENCES notes(id) ON DELETE CASCADE,
                FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
                content,
                summary,
                content='notes',
                content_rowid='id'
            );

            CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
                INSERT INTO notes_fts(rowid, content, summary) VALUES (new.id, new.content, new.summary);
            END;

            CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, content, summary)
                VALUES ('delete', old.id, old.content, old.summary);
            END;

            CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, content, summary)
                VALUES ('delete', old.id, old.content, old.summary);
                INSERT INTO notes_fts(rowid, content, summary) VALUES (new.id, new.content, new.summary);
            END;

            CREATE TABLE IF NOT EXISTS classify_suggestions (
                note_id INTEGER NOT NULL,
                tag_name TEXT NOT NULL,
                FOREIGN KEY (note_id) REFERENCES notes(id) ON DELETE CASCADE
            );
        """)
        _migrate_db(conn)


def _migrate_db(conn) -> None:
    """兼容旧数据库：补 summary 字段，重建 FTS"""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(notes)")}
    if "summary" not in cols:
        conn.execute("ALTER TABLE notes ADD COLUMN summary TEXT NOT NULL DEFAULT ''")
    if "domain" not in cols:
        conn.execute("ALTER TABLE notes ADD COLUMN domain TEXT NOT NULL DEFAULT 'work'")

    fts_cols = conn.execute("PRAGMA table_info(notes_fts)").fetchall()
    fts_col_names = {row[1] for row in fts_cols}
    if fts_col_names and "summary" not in fts_col_names:
        conn.executescript("""
            DROP TRIGGER IF EXISTS notes_ai;
            DROP TRIGGER IF EXISTS notes_ad;
            DROP TRIGGER IF EXISTS notes_au;
            DROP TABLE IF EXISTS notes_fts;

            CREATE VIRTUAL TABLE notes_fts USING fts5(
                content,
                summary,
                content='notes',
                content_rowid='id'
            );

            INSERT INTO notes_fts(notes_fts) VALUES('rebuild');

            CREATE TRIGGER notes_ai AFTER INSERT ON notes BEGIN
                INSERT INTO notes_fts(rowid, content, summary) VALUES (new.id, new.content, new.summary);
            END;

            CREATE TRIGGER notes_ad AFTER DELETE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, content, summary)
                VALUES ('delete', old.id, old.content, old.summary);
            END;

            CREATE TRIGGER notes_au AFTER UPDATE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, content, summary)
                VALUES ('delete', old.id, old.content, old.summary);
                INSERT INTO notes_fts(rowid, content, summary) VALUES (new.id, new.content, new.summary);
            END;
        """)


@contextmanager
def get_connection():
    """获取数据库连接，自动提交并关闭"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()
