import json
import os
import re
from typing import Literal

import httpx

# 百炼 OpenAI 兼容接口
DASHSCOPE_BASE_URL = os.environ.get(
    "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
)
DEFAULT_MODEL = os.environ.get("DASHSCOPE_MODEL", "qwen-turbo")


def _get_api_key() -> str:
    key = os.environ.get("DASHSCOPE_API_KEY", "").strip()
    if not key:
        raise ValueError("未配置 DASHSCOPE_API_KEY 环境变量")
    return key


def _extract_json(text: str) -> dict:
    """从模型回复中提取 JSON"""
    text = text.strip()
    if "```" in text:
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if match:
            text = match.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{[^{}]*\"summary\"[^{}]*\"tags\"[^{}]*\}", text, re.DOTALL)
    if not match:
        match = re.search(r"\{[^{}]*\"tags\"[^{}]*\}", text, re.DOTALL)
    if not match:
        match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        return json.loads(match.group())
    raise ValueError(f"无法解析模型回复为 JSON: {text[:200]}")


def _tag_relevant(tag: str, text: str) -> bool:
    """检查标签是否与正文/摘要有字面关联，用于过滤模型强行匹配的已有标签"""
    if tag in text:
        return True
    if len(tag) >= 2:
        for i in range(len(tag) - 1):
            if tag[i : i + 2] in text:
                return True
    return False


def _sanitize_tags(
    tags: list[str], suggest_new: list[str], content: str, summary: str
) -> tuple[list[str], list[str]]:
    """过滤与内容明显无关的已有标签"""
    context = f"{summary}\n{content}"
    valid = [t for t in tags if _tag_relevant(t, context)]
    return valid[:3], suggest_new[:2]


def _parse_analyze_result(result: dict, content: str) -> dict:
    """解析并清洗模型返回的 JSON"""
    summary = str(result.get("summary", "")).strip()
    tags = result.get("tags", [])
    suggest_new = result.get("suggest_new", [])
    if not isinstance(tags, list):
        tags = []
    if not isinstance(suggest_new, list):
        suggest_new = []

    tags = [str(t).strip() for t in tags if str(t).strip()]
    suggest_new = [str(t).strip() for t in suggest_new if str(t).strip()]
    tags, suggest_new = _sanitize_tags(tags, suggest_new, content, summary)

    return {
        "summary": summary,
        "domain": normalize_domain(result.get("domain", "work")),
        "tags": tags,
        "suggest_new": suggest_new,
    }


def normalize_domain(value) -> Literal["work", "life", "other"]:
    """归一化领域：work / life / other，默认 work"""
    v = str(value).strip().lower()
    if v in ("life", "生活"):
        return "life"
    if v in ("other", "其他"):
        return "other"
    return "work"


async def analyze_note(content: str, existing_tags: list[str]) -> dict:
    """
    调用阿里云百炼，一次生成摘要、领域和分类建议。
    返回 {"summary": "...", "domain": "work|life|other", "tags": [...], "suggest_new": [...]}
    """
    tag_list = "、".join(existing_tags) if existing_tags else "（暂无已有标签）"
    snippet = content[:2000]

    prompt = f"""你是一个笔记分类助手。根据笔记内容生成摘要，并选择或建议标签。

已有标签：{tag_list}

笔记内容：
{snippet}

要求：
1. summary：1-2 句话概括核心内容，30-80 字，中文
2. domain：判断属于「工作」「生活」还是「其他」，输出 work、life 或 other
   - work：编程、技术、项目、会议、调试、框架、个人写码/做产品
   - life：旅行、露营、消费、健康、娱乐、家庭、明显生活主题
   - other：难以明确归入工作或生活的内容、混合主题、泛灵感摘录
   - 技术/编程相关默认 work
3. tags：仅从已有标签中选择语义高度相关的（0-3 个），标签名必须完全一致
4. 重要：如果已有标签与笔记内容主题无关，tags 必须为空数组 []，不要强行匹配
5. suggest_new：当已有标签都不合适时，必须建议 1-2 个新标签（简短中文，2-6字，贴合笔记主题）
6. tags 和 suggest_new 不要重复，合计不超过 3 个
7. 直接输出一行 JSON，不要 markdown，不要解释

反例：笔记讲「房车露营」→ domain: life, tags: [], suggest_new: ["房车","露营"]

输出格式：
{{"summary": "摘要内容", "domain": "work", "tags": [], "suggest_new": ["新标签"]}}"""

    url = f"{DASHSCOPE_BASE_URL.rstrip('/')}/chat/completions"
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {_get_api_key()}",
                "Content-Type": "application/json",
            },
            json={
                "model": DEFAULT_MODEL,
                "messages": [
                    {
                        "role": "system",
                        "content": "你是笔记分类助手。只选择与内容直接相关的标签；无合适已有标签时 tags 留空并建议新标签。禁止牵强匹配。",
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.2,
            },
        )
        if resp.status_code != 200:
            detail = resp.text[:300]
            raise ValueError(f"百炼 API 错误 ({resp.status_code}): {detail}")
        data = resp.json()

    reply = data.get("choices", [{}])[0].get("message", {}).get("content", "")
    if not reply:
        raise ValueError("百炼 API 返回空内容")

    result = _extract_json(reply)
    return _parse_analyze_result(result, content)
