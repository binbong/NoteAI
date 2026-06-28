from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.db import get_connection, init_db
from app.schemas import (
    AnalyzeResult,
    ApplyTags,
    DomainUpdate,
    NoteCreate,
    NoteOut,
    NoteUpdate,
    SummaryUpdate,
    TagCreate,
    TagOut,
    TagUpdate,
)
from app.services.dashscope import analyze_note, normalize_domain
from app.services.search import search_notes

app = FastAPI(title="NoteAI")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _get_suggested_tag_names(conn, note_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT tag_name FROM classify_suggestions WHERE note_id = ?",
        (note_id,),
    ).fetchall()
    return [r["tag_name"] for r in rows]


VALID_DOMAINS = frozenset({"work", "life", "other"})
PENDING_STATUSES = ("inbox", "suggested", "failed")
PENDING_STATUSES_SQL = "('inbox', 'suggested', 'failed')"


def _row_to_note(row, tags: list, search_match: str | None = None, suggested_tags: list[str] | None = None) -> NoteOut:
    return NoteOut(
        id=row["id"],
        content=row["content"],
        summary=row["summary"] or "",
        domain=normalize_domain(row["domain"]),
        classify_status=row["classify_status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        tags=[TagOut(id=t["id"], name=t["name"]) for t in tags],
        suggested_tags=suggested_tags or [],
        search_match=search_match,
    )


def _build_note_out(conn, row, search_match: str | None = None) -> NoteOut:
    tags = _get_note_tags(conn, row["id"])
    suggested: list[str] = []
    if row["classify_status"] == "suggested":
        suggested = _get_suggested_tag_names(conn, row["id"])
    return _row_to_note(row, tags, search_match=search_match, suggested_tags=suggested)


def _get_note_tags(conn, note_id: int) -> list:
    rows = conn.execute(
        """
        SELECT t.id, t.name FROM tags t
        JOIN note_tags nt ON nt.tag_id = t.id
        WHERE nt.note_id = ?
        ORDER BY t.name
        """,
        (note_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _get_note_by_id(conn, note_id: int) -> NoteOut | None:
    row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    if not row:
        return None
    return _build_note_out(conn, row)


def _get_note_row(conn, note_id: int):
    """获取笔记行，不存在则 404"""
    row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    if not row:
        raise HTTPException(404, "笔记不存在")
    return row


def _rows_to_notes(conn, rows, search_matches: dict[int, str] | None = None) -> list[NoteOut]:
    out = []
    for row in rows:
        match = search_matches.get(row["id"]) if search_matches else None
        out.append(_build_note_out(conn, row, search_match=match))
    return out


def _list_notes_by_filter(
    conn,
    *,
    domain: str | None = None,
    pending: bool = False,
    tag_id: int | None = None,
    date: str | None = None,
) -> list:
    """按条件查询笔记行，统一处理 domain / 待整理 / 标签 / 日期"""
    prefix = "n." if tag_id else ""
    conditions: list[str] = []
    params: list = []

    if pending:
        conditions.append(f"{prefix}classify_status IN {PENDING_STATUSES_SQL}")
    if domain:
        conditions.append(f"{prefix}domain = ?")
        params.append(domain)
    if date:
        conditions.append(f"date({prefix}created_at) = ?")
        params.append(date)

    if tag_id:
        conditions.append("nt.tag_id = ?")
        params.append(tag_id)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = f"""
            SELECT n.* FROM notes n
            JOIN note_tags nt ON nt.note_id = n.id
            {where}
            ORDER BY n.created_at DESC
        """
    else:
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        sql = f"SELECT * FROM notes{where} ORDER BY created_at DESC"

    return conn.execute(sql, params).fetchall()


def _get_tag_names_for_domain(conn, domain: str) -> list[str]:
    """某领域下已有笔记用过的标签名（供 AI 优先复用）"""
    domain = normalize_domain(domain)
    rows = conn.execute(
        """
        SELECT DISTINCT t.name
        FROM tags t
        JOIN note_tags nt ON nt.tag_id = t.id
        JOIN notes n ON n.id = nt.note_id AND n.domain = ?
        ORDER BY t.name
        """,
        (domain,),
    ).fetchall()
    return [r["name"] for r in rows]


def _ensure_tags(conn, tag_names: list[str]) -> list[int]:
    """确保标签存在，返回 tag id 列表"""
    tag_ids = []
    for name in tag_names:
        name = name.strip()
        if not name:
            continue
        row = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
        if row:
            tag_ids.append(row["id"])
        else:
            cur = conn.execute("INSERT INTO tags (name) VALUES (?)", (name,))
            tag_ids.append(cur.lastrowid)
    return tag_ids


def _set_note_tags(conn, note_id: int, tag_ids: list[int]) -> None:
    conn.execute("DELETE FROM note_tags WHERE note_id = ?", (note_id,))
    for tag_id in tag_ids:
        conn.execute(
            "INSERT OR IGNORE INTO note_tags (note_id, tag_id) VALUES (?, ?)",
            (note_id, tag_id),
        )


def _persist_analyze_success(conn, note_id: int, result: dict) -> None:
    """写入 AI 分析结果：摘要、领域、标签建议"""
    summary = result.get("summary", "")
    domain = normalize_domain(result.get("domain", "work"))
    suggested = result["tags"] + result["suggest_new"]

    if summary:
        conn.execute(
            "UPDATE notes SET summary = ?, domain = ? WHERE id = ?",
            (summary, domain, note_id),
        )
    else:
        conn.execute("UPDATE notes SET domain = ? WHERE id = ?", (domain, note_id))

    conn.execute("DELETE FROM classify_suggestions WHERE note_id = ?", (note_id,))
    for tag_name in suggested:
        conn.execute(
            "INSERT INTO classify_suggestions (note_id, tag_name) VALUES (?, ?)",
            (note_id, tag_name),
        )
    conn.execute(
        "UPDATE notes SET classify_status = 'suggested' WHERE id = ?",
        (note_id,),
    )


def _persist_analyze_failed(conn, note_id: int, summary: str = "") -> None:
    if summary:
        conn.execute(
            "UPDATE notes SET summary = ?, classify_status = 'failed' WHERE id = ?",
            (summary, note_id),
        )
    else:
        conn.execute(
            "UPDATE notes SET classify_status = 'failed' WHERE id = ?",
            (note_id,),
        )


async def _execute_analyze(note_id: int) -> dict:
    """执行 AI 分析并写入数据库，返回模型结果"""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT content, domain FROM notes WHERE id = ?", (note_id,)
        ).fetchone()
        if not row:
            raise LookupError("note not found")
        existing = _get_tag_names_for_domain(conn, row["domain"])
        conn.execute(
            "UPDATE notes SET classify_status = 'classifying' WHERE id = ?",
            (note_id,),
        )
        content = row["content"]

    result = await analyze_note(content, existing)
    with get_connection() as conn:
        _persist_analyze_success(conn, note_id, result)
    return result


async def _run_analyze(note_id: int) -> None:
    """后台任务：一次 AI 调用，同时生成摘要和分类建议"""
    try:
        await _execute_analyze(note_id)
    except LookupError:
        return
    except Exception:
        with get_connection() as conn:
            _persist_analyze_failed(conn, note_id)


@app.on_event("startup")
def on_startup():
    init_db()


# --- 笔记 API ---

@app.get("/api/notes", response_model=list[NoteOut])
def list_notes(
    q: str | None = Query(None),
    tag_id: int | None = Query(None),
    date: str | None = Query(None, description="YYYY-MM-DD"),
    domain: str | None = Query(None, description="work | life | other"),
    pending: bool | None = Query(None, description="仅待确认分类的笔记"),
):
    with get_connection() as conn:
        domain_filter = domain if domain in VALID_DOMAINS else None

        if pending:
            rows = _list_notes_by_filter(
                conn, domain=domain_filter, pending=True
            )
            return _rows_to_notes(conn, rows)

        if q is not None:
            q = q.strip()
            if not q:
                rows = _list_notes_by_filter(conn, domain=domain_filter)
                return _rows_to_notes(conn, rows)

            search_results = search_notes(conn, q)
            matches: dict[int, str] = {}
            rows = []
            for row, match_in in search_results:
                if domain_filter and normalize_domain(row["domain"]) != domain_filter:
                    continue
                rows.append(row)
                matches[row["id"]] = match_in
            return _rows_to_notes(conn, rows, matches)

        rows = _list_notes_by_filter(
            conn,
            domain=domain_filter,
            tag_id=tag_id,
            date=date,
        )
        return _rows_to_notes(conn, rows)


@app.post("/api/notes", response_model=NoteOut)
def create_note(body: NoteCreate, background_tasks: BackgroundTasks):
    content = body.content.strip()
    if not content:
        raise HTTPException(400, "内容不能为空")

    with get_connection() as conn:
        if body.mode == "defer":
            cur = conn.execute(
                "INSERT INTO notes (content, classify_status) VALUES (?, 'inbox')",
                (content,),
            )
        else:
            cur = conn.execute(
                "INSERT INTO notes (content) VALUES (?)",
                (content,),
            )
        note_id = cur.lastrowid
        if note_id is None:
            raise HTTPException(500, "创建笔记失败")
        note = _get_note_by_id(conn, note_id)
        if note is None:
            raise HTTPException(500, "创建笔记失败")

    if body.mode == "normal":
        background_tasks.add_task(_run_analyze, note_id)
    return note


@app.get("/api/stats")
def get_stats(domain: str | None = Query(None, description="按领域统计待整理数量")):
    """概览统计：待整理数量、各领域笔记数"""
    domain_filter = domain if domain in VALID_DOMAINS else None
    with get_connection() as conn:
        pending_sql = f"""
            SELECT COUNT(*) AS c FROM notes
            WHERE classify_status IN {PENDING_STATUSES_SQL}
        """
        pending_params: list = []
        if domain_filter:
            pending_sql += " AND domain = ?"
            pending_params.append(domain_filter)
        pending = conn.execute(pending_sql, pending_params).fetchone()["c"]
        analyzing = conn.execute(
            """
            SELECT COUNT(*) AS c FROM notes
            WHERE classify_status IN ('pending', 'classifying')
            """
        ).fetchone()["c"]
        work_count = conn.execute(
            "SELECT COUNT(*) AS c FROM notes WHERE domain = 'work'"
        ).fetchone()["c"]
        life_count = conn.execute(
            "SELECT COUNT(*) AS c FROM notes WHERE domain = 'life'"
        ).fetchone()["c"]
        other_count = conn.execute(
            "SELECT COUNT(*) AS c FROM notes WHERE domain = 'other'"
        ).fetchone()["c"]
    return {
        "pending_count": pending,
        "analyzing_count": analyzing,
        "work_count": work_count,
        "life_count": life_count,
        "other_count": other_count,
    }


@app.get("/api/notes/{note_id}", response_model=NoteOut)
def get_note(note_id: int):
    with get_connection() as conn:
        note = _get_note_by_id(conn, note_id)
    if not note:
        raise HTTPException(404, "笔记不存在")
    return note


@app.put("/api/notes/{note_id}", response_model=NoteOut)
def update_note(note_id: int, body: NoteUpdate):
    content = body.content.strip()
    if not content:
        raise HTTPException(400, "内容不能为空")

    with get_connection() as conn:
        _get_note_row(conn, note_id)
        conn.execute(
            """
            UPDATE notes SET content = ?, updated_at = datetime('now', 'localtime')
            WHERE id = ?
            """,
            (content, note_id),
        )
        return _get_note_by_id(conn, note_id)


@app.put("/api/notes/{note_id}/summary", response_model=NoteOut)
def update_summary(note_id: int, body: SummaryUpdate):
    with get_connection() as conn:
        _get_note_row(conn, note_id)
        conn.execute(
            """
            UPDATE notes SET summary = ?, updated_at = datetime('now', 'localtime')
            WHERE id = ?
            """,
            (body.summary.strip(), note_id),
        )
        return _get_note_by_id(conn, note_id)


@app.put("/api/notes/{note_id}/domain", response_model=NoteOut)
def update_domain(note_id: int, body: DomainUpdate):
    with get_connection() as conn:
        _get_note_row(conn, note_id)
        conn.execute(
            """
            UPDATE notes SET domain = ?, updated_at = datetime('now', 'localtime')
            WHERE id = ?
            """,
            (body.domain, note_id),
        )
        return _get_note_by_id(conn, note_id)


@app.delete("/api/notes/{note_id}")
def delete_note(note_id: int):
    with get_connection() as conn:
        _get_note_row(conn, note_id)
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        conn.execute("DELETE FROM classify_suggestions WHERE note_id = ?", (note_id,))
    return {"ok": True}


@app.get("/api/notes/{note_id}/suggestions")
def get_suggestions(note_id: int):
    with get_connection() as conn:
        _get_note_row(conn, note_id)
        rows = conn.execute(
            "SELECT tag_name FROM classify_suggestions WHERE note_id = ?",
            (note_id,),
        ).fetchall()
        return {"suggested_tags": [r["tag_name"] for r in rows]}


@app.post("/api/notes/{note_id}/classify", response_model=AnalyzeResult)
async def analyze_note_api(note_id: int):
    """手动触发 AI 分析（同步等待摘要 + 分类建议）"""
    try:
        result = await _execute_analyze(note_id)
    except LookupError:
        raise HTTPException(404, "笔记不存在") from None
    except Exception as e:
        with get_connection() as conn:
            _persist_analyze_failed(conn, note_id)
        raise HTTPException(502, f"AI 分析失败: {e}") from e

    return AnalyzeResult(
        summary=result.get("summary", ""),
        domain=normalize_domain(result.get("domain", "work")),
        suggested_tags=result["tags"],
        suggest_new=result["suggest_new"],
    )


@app.post("/api/notes/{note_id}/apply-tags", response_model=NoteOut)
def apply_tags(note_id: int, body: ApplyTags):
    with get_connection() as conn:
        _get_note_row(conn, note_id)
        tag_ids = _ensure_tags(conn, body.tag_names)
        _set_note_tags(conn, note_id, tag_ids)
        conn.execute(
            "UPDATE notes SET classify_status = 'confirmed' WHERE id = ?",
            (note_id,),
        )
        conn.execute("DELETE FROM classify_suggestions WHERE note_id = ?", (note_id,))
        return _get_note_by_id(conn, note_id)


# --- 标签 API ---

@app.get("/api/tags")
def list_tags(
    domain: str | None = Query(None, description="work | life | other，仅返回该领域笔记用过的标签"),
):
    if domain not in VALID_DOMAINS:
        return []
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT t.id, t.name, COUNT(n.id) AS note_count
            FROM tags t
            JOIN note_tags nt ON nt.tag_id = t.id
            JOIN notes n ON n.id = nt.note_id AND n.domain = ?
            GROUP BY t.id
            ORDER BY t.name
            """,
            (domain,),
        ).fetchall()
        return [dict(r) for r in rows]


@app.post("/api/tags", response_model=TagOut)
def create_tag(body: TagCreate):
    name = body.name.strip()
    with get_connection() as conn:
        existing = conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()
        if existing:
            raise HTTPException(409, "标签已存在")
        cur = conn.execute("INSERT INTO tags (name) VALUES (?)", (name,))
        tag_id = cur.lastrowid
        if tag_id is None:
            raise HTTPException(500, "创建标签失败")
        return TagOut(id=tag_id, name=name)


@app.put("/api/tags/{tag_id}", response_model=TagOut)
def update_tag(tag_id: int, body: TagUpdate):
    name = body.name.strip()
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM tags WHERE id = ?", (tag_id,)).fetchone()
        if not row:
            raise HTTPException(404, "标签不存在")
        dup = conn.execute(
            "SELECT id FROM tags WHERE name = ? AND id != ?", (name, tag_id)
        ).fetchone()
        if dup:
            raise HTTPException(409, "标签名已存在")
        conn.execute("UPDATE tags SET name = ? WHERE id = ?", (name, tag_id))
        return TagOut(id=tag_id, name=name)


@app.delete("/api/tags/{tag_id}")
def delete_tag(tag_id: int):
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM tags WHERE id = ?", (tag_id,)).fetchone()
        if not row:
            raise HTTPException(404, "标签不存在")
        conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
    return {"ok": True}


# --- 静态页面 ---

@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
