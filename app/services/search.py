import re
import sqlite3

# FTS5 特殊字符，需要转义或剔除
_FTS_SPECIAL = re.compile(r'["\*\(\)\-\+\:\^]')


def tokenize_query(q: str) -> list[str]:
    """将搜索词拆分为 token，支持中英文混合"""
    q = q.strip()
    if not q:
        return []
    parts = re.findall(r"[\w\u4e00-\u9fff]+", q, re.UNICODE)
    return [p for p in parts if p]


def build_fts_query(q: str) -> str | None:
    """
    构建 FTS5 查询：多词 OR 连接，提高中文/英文混合搜索命中率。
    返回 None 表示没有有效 token。
    """
    tokens = tokenize_query(q)
    if not tokens:
        return None

    parts: list[str] = []
    for token in tokens:
        token = _FTS_SPECIAL.sub(" ", token).strip()
        if not token:
            continue
        token = token.replace('"', '""')
        # 多字符用词组匹配，单字直接匹配
        parts.append(f'"{token}"' if len(token) > 1 else token)

    if not parts:
        return None
    return " OR ".join(parts)


def _pick_match_field(summary_snip: str | None, content_snip: str | None) -> str:
    """根据 snippet 判断主要命中字段"""
    if summary_snip and "<b>" in summary_snip:
        return "summary"
    if content_snip and "<b>" in content_snip:
        return "content"
    return "content"


def search_notes(conn, q: str) -> list[tuple[sqlite3.Row, str]]:
    """
    搜索笔记：正文 + 摘要（FTS5）+ 标签名（LIKE）。
    返回 [(note_row, match_in), ...]，按相关度排序。
    match_in: summary | content | tag
    """
    tokens = tokenize_query(q)
    if not tokens:
        return []

    fts_query = build_fts_query(q)
    ranked: dict[int, tuple[sqlite3.Row, str, float]] = {}

    if fts_query:
        try:
            fts_rows = conn.execute(
                """
                SELECT n.*,
                       bm25(notes_fts, 1.0, 8.0) AS fts_rank,
                       snippet(notes_fts, 1, '', '', '...', 40) AS sum_snip,
                       snippet(notes_fts, 0, '', '', '...', 40) AS cnt_snip
                FROM notes n
                JOIN notes_fts ON notes_fts.rowid = n.id
                WHERE notes_fts MATCH ?
                ORDER BY fts_rank
                """,
                (fts_query,),
            ).fetchall()

            for row in fts_rows:
                match_in = _pick_match_field(row["sum_snip"], row["cnt_snip"])
                # bm25 越小越好；摘要命中额外加权
                score = -float(row["fts_rank"])
                if match_in == "summary":
                    score += 10.0
                ranked[row["id"]] = (row, match_in, score)
        except sqlite3.OperationalError:
            # FTS 语法异常时回退到 LIKE
            pass

    if not ranked and fts_query:
        ranked.update(_like_search(conn, tokens))

    # 标签名匹配
    for token in tokens:
        tag_rows = conn.execute(
            """
            SELECT DISTINCT n.*
            FROM notes n
            JOIN note_tags nt ON nt.note_id = n.id
            JOIN tags t ON t.id = nt.tag_id
            WHERE t.name LIKE ?
            """,
            (f"%{token}%",),
        ).fetchall()

        for row in tag_rows:
            nid = row["id"]
            if nid in ranked:
                existing = ranked[nid]
                ranked[nid] = (existing[0], existing[1], existing[2] + 3.0)
            else:
                ranked[nid] = (row, "tag", 1.0)

    ordered = sorted(
        ranked.values(),
        key=lambda x: (-x[2], x[0]["created_at"]),
    )
    return [(row, match_in) for row, match_in, _ in ordered]


def _like_search(
    conn, tokens: list[str]
) -> dict[int, tuple[sqlite3.Row, str, float]]:
    """FTS 失败时的 LIKE 回退搜索"""
    ranked: dict[int, tuple[sqlite3.Row, str, float]] = {}
    for token in tokens:
        pattern = f"%{token}%"
        rows = conn.execute(
            """
            SELECT * FROM notes
            WHERE content LIKE ? OR summary LIKE ?
            ORDER BY created_at DESC
            """,
            (pattern, pattern),
        ).fetchall()
        for row in rows:
            match_in = "summary" if row["summary"] and token in row["summary"] else "content"
            score = 5.0 if match_in == "summary" else 2.0
            nid = row["id"]
            if nid not in ranked or score > ranked[nid][2]:
                ranked[nid] = (row, match_in, score)
    return ranked
