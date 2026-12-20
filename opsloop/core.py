"""Persistent, auditable core. No unofficial scraping or publishing is performed."""
import html
import json
import math
import os
import re
import sqlite3
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

PLATFORMS = ("wechat", "xiaohongshu", "douyin", "channels")
LABELS = {"wechat": "公众号", "xiaohongshu": "小红书", "douyin": "抖音", "channels": "视频号"}
METRICS = ("views", "likes", "comments", "shares", "saves", "clicks", "conversions")

PLATFORM_STYLE = {
    "wechat": {
        "opening": "先给可直接核对的结论或变化，再交代适用背景",
        "evidence": "用完整论证连接事实，并标明配图、图表或引用位置",
        "cta": "结合自身条件核对后采用",
        "visual": "呈现关键事实、证据或结构图",
    },
    "xiaohongshu": {
        "opening": "封面先给具体读者收益或结论，正文第一卡说明适用对象",
        "evidence": "逐卡只讲一件事，保留数据、来源和截图使用边界",
        "cta": "收藏条件清单，按自身情况核对",
        "visual": "用单卡呈现具体收益或结论",
    },
    "douyin": {
        "opening": "前三秒用可视化变化、结果或边界直接进入",
        "evidence": "按信息点拆成短段，口播与画面证据一一对应",
        "cta": "按画面中的条件逐项核对",
        "visual": "用变化、结果或真实场景开头",
    },
    "channels": {
        "opening": "让目标角色进入具体工作或生活场景，再给可核实判断",
        "evidence": "用可信人物、场景和证据推进，便于同行理解后转述",
        "cta": "转给正在做同类决定的人核对条件",
        "visual": "呈现目标角色与具体场景",
    },
}

FORM_SPECS = {
    "announcement": {
        "label": "事实公告与适用边界",
        "sections": [
            ("已确认事实", "直接陈述功能、范围、时间和来源，未证实的意义不写成结论"),
            ("适用边界", "写清适用对象、条件、许可和待核实项"),
            ("后续动作", "仅写已确认且可执行的下一步"),
        ],
    },
    "procedure": {
        "label": "步骤清单",
        "sections": [
            ("核心判断", "先说明读者能获得什么结果及其适用条件"),
            ("执行步骤", "按已核实的材料顺序说明做法和证据来源"),
            ("核对条件", "补充常见限制、失败条件和需要复核的事项"),
        ],
    },
    "comparison": {
        "label": "对比取舍",
        "sections": [
            ("对比结论", "先给选择结论及其成立前提"),
            ("关键差异", "按同一组事实和口径比较主要差异"),
            ("选择条件", "说明不同读者在什么条件下选哪一种"),
        ],
    },
    "case": {
        "label": "场景复盘",
        "sections": [
            ("情境与变化", "交代真实场景、起点和目标变化"),
            ("做法与证据", "说明采取的做法及对应证据，不把相关性写成因果"),
            ("可复用条件", "提炼能复用的方法、前提和不可照搬的限制"),
        ],
    },
    "timeline": {
        "label": "时间线",
        "sections": [
            ("关键节点", "按时间顺序列已确认的事实变化"),
            ("阶段事实", "逐节点标明证据、状态和尚未证实的判断"),
            ("当前判断", "说明今天所处阶段、未决事项和下一步"),
        ],
    },
    "argument": {
        "label": "观点论证",
        "sections": [
            ("核心判断", "先给明确观点，并标注它是事实、分析还是建议"),
            ("证据与推理", "把证据、适用范围和推导过程放在一起"),
            ("限制与反向条件", "写清反例、边界和支撑该判断所需的条件"),
        ],
    },
    "explain": {
        "label": "事实解读",
        "sections": [
            ("核心信息", "直接说明发生了什么及其与读者的关系"),
            ("证据与含义", "用已核实事实解释影响，区别事实与推断"),
            ("适用范围", "保留限制、时效、待核事项和可执行动作"),
        ],
    },
}


def _topic_evidence(topic):
    if not isinstance(topic, dict) and hasattr(topic, "keys"):
        topic = dict(topic)
    raw = topic.get("evidence", [])
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return []
    return raw if isinstance(raw, list) else []


def _primary_audience(topic):
    for item in _topic_evidence(topic):
        if isinstance(item, dict) and item.get("audience"):
            return str(item["audience"])
    return "目标受众"


def expression_plan(topic, platform):
    """Select a content-driven form and platform delivery guidance without fixed questions."""
    if not isinstance(topic, dict) and hasattr(topic, "keys"):
        topic = dict(topic)
    if platform not in PLATFORM_STYLE:
        raise LoopError("不支持的平台")
    evidence = _topic_evidence(topic)
    source_structures = [str(item.get("structure", "")) for item in evidence if isinstance(item, dict)]
    corpus = " ".join([
        str(topic.get("keyword", "")),
        str(topic.get("title", "")),
        str(topic.get("rationale", "")),
        str(topic.get("information_type", "")),
        " ".join(source_structures),
    ])
    explicit = str(topic.get("information_type", "")).lower()
    if explicit in FORM_SPECS:
        form_key = explicit
    elif re.search(r"公告|发布|上线|通知|政策|规则|更新|开放|调整", corpus):
        form_key = "announcement"
    elif re.search(r"对比|比较|区别|差异|取舍|评测|VS|vs", corpus):
        form_key = "comparison"
    elif re.search(r"步骤|清单|教程|指南|流程|方法|怎么做", corpus):
        form_key = "procedure"
    elif re.search(r"时间线|里程碑|进展|节点|规划|阶段", corpus):
        form_key = "timeline"
    elif re.search(r"复盘|案例|经过|经验|实践", corpus):
        form_key = "case"
    elif re.search(r"观点|判断|原因|趋势|论证|分析", corpus):
        form_key = "argument"
    else:
        form_key = "explain"
    form = FORM_SPECS[form_key]
    style = PLATFORM_STYLE[platform]
    sections = [
        {"heading": heading, "purpose": purpose, "evidence": style["evidence"]}
        for heading, purpose in form["sections"]
    ]
    return {
        "type": form_key,
        "label": form["label"],
        "opening": style["opening"],
        "sections": sections,
        "cta": style["cta"],
        "visual": style["visual"],
        "basis": {
            "information_type": form_key,
            "source_structures": sorted(set(x for x in source_structures if x)),
        },
    }


class LoopError(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def timestamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        raise LoopError("时间必须为 ISO 8601 格式，例如 2026-12-31T09:00:00+08:00")
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise LoopError("时间必须包含时区")
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def valid_url(value):
    parsed = urlparse(str(value))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise LoopError("必须提供 http(s) 来源/发布链接")
    return str(value)


def require_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise LoopError(name + " 不可为空")
    return value.strip()


def analyze_source(item):
    """Use supplied authorized metadata when present; otherwise low-confidence text heuristics."""
    combined = item["title"] + " " + str(item.get("text", ""))
    tags = item.get("tags")
    inferred = not (tags and item.get("audience") and item.get("structure"))
    if tags is None:
        tags = re.findall(r"[#＃]([^\s#＃，。！？,;；:：]{2,20})", combined)[:5]
        if not tags:
            # A title fragment is a weak keyword, NOT an extracted semantic topic.
            tags = [re.split(r"[｜|：:，,。！？!?]", item["title"])[0].strip()[:16]]
    if not isinstance(tags, list) or not tags or any(not isinstance(t, str) or not t.strip() for t in tags):
        raise LoopError("tags 须是非空字符串数组，或标题中包含可提取的话题")
    audience = item.get("audience") or next((word for word in ("上班族", "学生", "家长", "创业者", "宝妈") if word in combined), "待人工识别")
    structure = item.get("structure") or ("清单/步骤型" if re.search(r"清单|步骤|教程|第[一二三四五六七八九十]步", combined) else "待人工识别")
    return tags, audience, structure, "heuristic_low_confidence" if inferred else "provided_metadata"


def numbers(data):
    result = {}
    for name in METRICS:
        value = data.get(name, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise LoopError(name + " 必须为非负整数")
        result[name] = value
    return result


def decode(row, *fields):
    result = dict(row)
    for field in fields:
        if result.get(field) is not None:
            result[field] = json.loads(result[field])
    return result


class Loop:
    def __init__(self, db=None):
        self.db = Path(db or os.environ.get("OPSLOOP_DB", "data/opsloop.db"))
        self.db.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.init()

    def close(self):
        self.conn.close()

    def init(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS sources (
          id INTEGER PRIMARY KEY, platform TEXT NOT NULL, url TEXT NOT NULL,
          title TEXT NOT NULL, text TEXT NOT NULL DEFAULT '', published_at TEXT NOT NULL,
          tags TEXT NOT NULL, audience TEXT NOT NULL, structure TEXT NOT NULL,
          analysis_method TEXT NOT NULL, metrics TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(platform, url));
        CREATE TABLE IF NOT EXISTS topics (
          id INTEGER PRIMARY KEY, keyword TEXT NOT NULL UNIQUE, title TEXT NOT NULL,
          score REAL NOT NULL, rationale TEXT NOT NULL, evidence TEXT NOT NULL,
          breakdown TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS contents (
          id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL REFERENCES topics(id),
          platform TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
          media TEXT NOT NULL, generation_mode TEXT NOT NULL, status TEXT NOT NULL,
          created_at TEXT NOT NULL, UNIQUE(topic_id, platform));
        CREATE TABLE IF NOT EXISTS publish_jobs (
          id INTEGER PRIMARY KEY, content_id INTEGER NOT NULL REFERENCES contents(id),
          platform TEXT NOT NULL, scheduled_at TEXT NOT NULL, status TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0, external_id TEXT, url TEXT,
          published_at TEXT, last_error TEXT, created_at TEXT NOT NULL,
          UNIQUE(content_id, scheduled_at));
        CREATE TABLE IF NOT EXISTS publish_events (
          id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES publish_jobs(id),
          state TEXT NOT NULL, detail TEXT NOT NULL, at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS metric_snapshots (
          id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES publish_jobs(id),
          observed_at TEXT NOT NULL, source TEXT NOT NULL, metrics TEXT NOT NULL,
          created_at TEXT NOT NULL, UNIQUE(job_id, observed_at, source));
        CREATE TABLE IF NOT EXISTS reviews (
          id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL UNIQUE REFERENCES publish_jobs(id),
          score REAL NOT NULL, features TEXT NOT NULL, recommendations TEXT NOT NULL,
          updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS feedback (
          key TEXT PRIMARY KEY, weight REAL NOT NULL, sample_count INTEGER NOT NULL,
          detail TEXT NOT NULL, updated_at TEXT NOT NULL);
        """)
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(sources)")}
        if "analysis_method" not in columns:
            self.conn.execute("ALTER TABLE sources ADD COLUMN analysis_method TEXT NOT NULL DEFAULT 'legacy_metadata'")
        self.conn.commit()
        return {"db": str(self.db), "initialized": True}

    def _one(self, table, key):
        row = self.conn.execute("SELECT * FROM " + table + " WHERE id=?", (key,)).fetchone()
        if row is None:
            raise LoopError(table + " ID 不存在: " + str(key))
        return row

    def list(self, table):
        mappings = {"sources": ("tags", "metrics"), "topics": ("evidence", "breakdown"),
                    "contents": ("media",), "jobs": (), "reviews": ("features", "recommendations"),
                    "feedback": ()}
        if table not in mappings:
            raise LoopError("不支持的列表")
        actual = "publish_jobs" if table == "jobs" else table
        return [decode(row, *mappings[table]) for row in self.conn.execute(
            "SELECT * FROM " + actual + " ORDER BY id DESC" if table != "feedback" else
            "SELECT * FROM feedback ORDER BY key")]

    def ingest(self, items):
        if not isinstance(items, list):
            raise LoopError("items 必须为数组")
        prepared = []
        for item in items:
            if not isinstance(item, dict) or item.get("platform") not in PLATFORMS:
                raise LoopError("每条记录必须包含四平台之一的 platform")
            title = require_text(item.get("title"), "title")
            tags, audience, structure, method = analyze_source(dict(item, title=title))
            prepared.append((item["platform"], valid_url(item.get("url")), title,
                str(item.get("text", "")), timestamp(item.get("published_at")),
                json.dumps(sorted(set(t.strip() for t in tags)), ensure_ascii=False),
                require_text(audience, "audience"), require_text(structure, "structure"), method,
                json.dumps(numbers(item.get("metrics", {}))), now()))
        with self.conn:
            before = self.conn.total_changes
            self.conn.executemany("""INSERT OR IGNORE INTO sources
              (platform,url,title,text,published_at,tags,audience,structure,analysis_method,metrics,created_at)
              VALUES (?,?,?,?,?,?,?,?,?,?,?)""", prepared)
            inserted = self.conn.total_changes - before
        return {"received": len(prepared), "inserted": inserted, "duplicates": len(prepared)-inserted}

    def topics(self):
        sources = self.list("sources")
        grouped = defaultdict(list)
        for source in sources:
            for tag in source["tags"]:
                grouped[tag].append(source)
        result = []
        clock = datetime.now(timezone.utc)
        with self.conn:
            for keyword, entries in grouped.items():
                ranked = sorted(entries, key=lambda s: s["metrics"]["views"], reverse=True)
                best = ranked[0]
                total_views = sum(s["metrics"]["views"] for s in entries)
                interactions = sum(sum(s["metrics"][k] for k in ("likes", "comments", "shares", "saves")) for s in entries)
                rate = interactions / max(total_views, 1)
                latest = max(datetime.fromisoformat(s["published_at"]) for s in entries)
                age_days = max(0, (clock - latest).total_seconds() / 86400)
                freshness = round(20 * math.exp(-age_days / 14), 2)
                engagement = round(min(40, rate * 180), 2)
                reach = round(min(25, math.log1p(total_views) / math.log1p(100000) * 25), 2)
                coverage = round(min(15, 5 * len(set(s["platform"] for s in entries))), 2)
                feedback = self.conn.execute("SELECT weight,sample_count FROM feedback WHERE key=?", ("keyword:"+keyword,)).fetchone()
                boost = round(feedback["weight"], 2) if feedback else 0
                score = round(max(0, min(100, freshness + engagement + reach + coverage + boost)), 2)
                evidence = [{"source_id": s["id"], "url": s["url"], "platform": s["platform"],
                    "published_at": s["published_at"], "views": s["metrics"]["views"],
                    "audience": s["audience"], "structure": s["structure"],
                    "analysis_method": s["analysis_method"]} for s in ranked[:8]]
                audiences = {name: sum(s["metrics"]["views"] for s in entries if s["audience"] == name)
                             for name in set(s["audience"] for s in entries)}
                structures = {name: sum(s["metrics"]["views"] for s in entries if s["structure"] == name)
                              for name in set(s["structure"] for s in entries)}
                preferred_audience = max(audiences, key=audiences.get)
                preferred_structure = max(structures, key=structures.get)
                breakdown = {"total_views": total_views, "interaction_rate": round(rate, 4),
                    "audience_views": audiences, "structure_views": structures,
                    "freshness": freshness, "engagement": engagement, "reach": reach,
                    "platform_coverage": coverage, "feedback_adjustment": boost,
                    "feedback_samples": feedback["sample_count"] if feedback else 0}
                rationale = ("近源 %d 条，覆盖 %d 平台；浏览 %d、互动率 %.2f%%；最新样本距今 %.1f 天；"
                    "样本中常见受众：%s；结构：%s；历史反馈修正 %+g 分。" %
                    (len(entries), len(set(s["platform"] for s in entries)), total_views, rate*100,
                     age_days, preferred_audience, preferred_structure, boost))
                self.conn.execute("""INSERT INTO topics(keyword,title,score,rationale,evidence,breakdown,updated_at)
                  VALUES(?,?,?,?,?,?,?) ON CONFLICT(keyword) DO UPDATE SET
                  title=excluded.title,score=excluded.score,rationale=excluded.rationale,
                  evidence=excluded.evidence,breakdown=excluded.breakdown,updated_at=excluded.updated_at""",
                  (keyword, keyword+"："+best["title"], score, rationale,
                   json.dumps(evidence, ensure_ascii=False), json.dumps(breakdown, ensure_ascii=False), now()))
                result.append({"keyword": keyword, "score": score, "rationale": rationale, "evidence": evidence, "breakdown": breakdown})
        return sorted(result, key=lambda x: x["score"], reverse=True)

    def _llm(self, topic, platform):
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return None
        base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        valid_url(url)
        plan = expression_plan(topic, platform)
        section_guide = "；".join(
            "%s：%s" % (item["heading"], item["purpose"]) for item in plan["sections"]
        )
        prompt = ("请用中文针对%s创作内容，主题：%s，受众：%s。依据：%s。"
                  "信息类型：%s。%s。可参考的展开方式：%s；行动引导：%s。"
                  "按主题、受众和使用场景自然调整表达，标题、开头、段首、句间和行动引导不默认使用疑问句、反问或连续设问；"
                  "只有确有真实读者问题且有证据作答时才使用问答，不要套用统一结构。"
                  "最终回复只能是一个完整、严格合法的 JSON 对象，包含 title 和 body 两个字符串；不要使用 Markdown 代码围栏、标题、解释或尾随字符，花括号、方括号、双引号须成对闭合，不得有尾逗号，确保原始回复可直接通过 json.loads 解析，严禁输出半个对象。不要编造具体数据、引用或功效承诺；末尾留人工核实提示。" %
                  (LABELS[platform], topic["title"], _primary_audience(topic), topic["rationale"],
                   plan["label"], plan["opening"], section_guide, plan["cta"]))
        payload = {"model": os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
                   "messages": [{"role": "user", "content": prompt}], "temperature": 0.5,
                   "response_format": {"type": "json_object"}}
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": "Bearer "+api_key}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                raw = json.load(response)
            content = json.loads(raw["choices"][0]["message"]["content"])
            return require_text(content.get("title"), "title"), require_text(content.get("body"), "body")
        except Exception as exc:
            raise LoopError("LLM 生成失败（不会静默降级）: " + str(exc))

    def produce(self, topic_id):
        topic = self._one("topics", topic_id)
        existing = self.conn.execute("SELECT COUNT(*) FROM contents WHERE topic_id=?", (topic_id,)).fetchone()[0]
        if existing:
            raise LoopError("该选题已有内容；为保留审核和排期关联，不覆盖已有草稿")
        assets = self.db.parent / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        generated = []
        # Prepare all LLM responses before writing any content/asset.
        for platform in PLATFORMS:
            plan = expression_plan(topic, platform)
            llm = self._llm(topic, platform)
            if llm:
                title, body = llm
                mode = "llm"
            else:
                title = ("%s｜%s" % (topic["keyword"], LABELS[platform]))
                lines = [
                    "【%s｜%s】%s。面向%s，围绕“%s”展开。" %
                    (LABELS[platform], plan["label"], plan["opening"], _primary_audience(topic), topic["title"])
                ]
                for section in plan["sections"]:
                    lines.append("【%s】%s；%s。" %
                                 (section["heading"], section["purpose"], section["evidence"]))
                lines.append("【行动建议】%s。" % plan["cta"])
                lines.append("【审核提示】核实事实、素材授权和平台规则后再发布；待核事项不得写成确定结论。")
                body = "\n".join(lines)
                mode = "template"
            generated.append((platform, title, body, mode, plan))
        result = []
        with self.conn:
            for platform, title, body, mode, plan in generated:
                stem = "topic%d-%s" % (topic_id, platform)
                cover = assets / (stem + ".svg")
                shots = assets / (stem + "-storyboard.json")
                safe = html.escape(title[:30])
                cover.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1440" viewBox="0 0 1080 1440"><rect width="1080" height="1440" fill="#f6f3ed"/><rect x="65" y="65" width="950" height="1310" rx="34" fill="#183439"/><text x="110" y="570" fill="white" font-size="54" font-family="sans-serif">%s</text><text x="110" y="1270" fill="#d3d9cb" font-size="32" font-family="sans-serif">%s · 待审核</text></svg>' % (safe, LABELS[platform]), encoding="utf-8")
                first_section = plan["sections"][0]
                storyboard = {"platform": platform, "topic_id": topic_id, "rendered_video": False,
                    "aspect_ratio": "9:16", "shots": [
                        {"seconds": 3, "visual": "%s；%s" % (plan["visual"], plan["label"]), "voiceover": title},
                        {"seconds": 8, "visual": "%s；使用已获授权素材" % first_section["heading"], "voiceover": body[:90]},
                        {"seconds": 4, "visual": "以已核实结论和适用边界收束", "voiceover": plan["cta"]}],
                    "review_required": ["事实与版权", "肖像和平台规则", "视频渲染与字幕"]}
                shots.write_text(json.dumps(storyboard, ensure_ascii=False, indent=2), encoding="utf-8")
                media = {"cover_svg": str(cover), "video_storyboard_json": str(shots),
                         "video_rendered": False, "expression_plan": plan}
                cur = self.conn.execute("""INSERT INTO contents(topic_id,platform,title,body,media,generation_mode,status,created_at)
                  VALUES(?,?,?,?,?,?,?,?)""", (topic_id,platform,title,body,json.dumps(media,ensure_ascii=False),mode,"draft",now()))
                result.append({"id": cur.lastrowid, "platform": platform, "title": title,
                    "body": body, "generation_mode": mode, "media": media, "status": "draft"})
        return result

    def approve(self, content_id):
        content = self._one("contents", content_id)
        if content["status"] != "draft":
            raise LoopError("只有草稿可以审核通过")
        with self.conn:
            self.conn.execute("UPDATE contents SET status='approved' WHERE id=?", (content_id,))
        return {"content_id": content_id, "status": "approved", "note": "调用方须已完成事实/版权/平台规则人工审核"}

    def _event(self, job_id, state, detail):
        self.conn.execute("INSERT INTO publish_events(job_id,state,detail,at) VALUES(?,?,?,?)",
                          (job_id,state,detail,now()))

    def schedule(self, content_id, scheduled_at):
        content = self._one("contents", content_id)
        if content["status"] != "approved":
            raise LoopError("排期前需人工审核内容")
        scheduled = timestamp(scheduled_at)
        if datetime.fromisoformat(scheduled) <= datetime.now(timezone.utc):
            raise LoopError("排期须为未来时间")
        with self.conn:
            cur = self.conn.execute("""INSERT OR IGNORE INTO publish_jobs(content_id,platform,scheduled_at,status,created_at)
              VALUES(?,?,?,'scheduled',?)""", (content_id,content["platform"],scheduled,now()))
            row = self.conn.execute("SELECT id,status FROM publish_jobs WHERE content_id=? AND scheduled_at=?",
                                    (content_id,scheduled)).fetchone()
            if cur.rowcount:
                self._event(row["id"], "scheduled", "等待排期；默认仅模拟发布")
        return {"job_id": row["id"], "status": row["status"], "scheduled_at": scheduled, "created": bool(cur.rowcount)}

    def dispatch(self, at=None, mode="dry-run"):
        if mode not in ("dry-run", "manual"):
            raise LoopError("只支持 dry-run 或 manual；真实连接器需单独实现")
        cutoff = timestamp(at) if at else now()
        due = self.conn.execute("SELECT * FROM publish_jobs WHERE status='scheduled' AND scheduled_at<=? ORDER BY scheduled_at,id", (cutoff,)).fetchall()
        result = []
        with self.conn:
            for job in due:
                state = "simulated" if mode == "dry-run" else "awaiting_connector"
                self.conn.execute("UPDATE publish_jobs SET status=?, attempts=attempts+1 WHERE id=? AND status='scheduled'", (state,job["id"]))
                self._event(job["id"], state, "dry-run 未调用平台接口" if mode == "dry-run" else "等待人工发布/官方适配器")
                result.append({"job_id":job["id"],"status":state,"platform":job["platform"]})
        return result

    def confirm(self, job_id, url, external_id):
        job = self._one("publish_jobs", job_id)
        if job["status"] not in ("awaiting_connector", "simulated"):
            raise LoopError("只可确认已执行的待发布/模拟任务")
        link = valid_url(url)
        identifier = require_text(external_id, "external_id")
        with self.conn:
            self.conn.execute("""UPDATE publish_jobs SET status='published',url=?,external_id=?,published_at=?
                WHERE id=?""", (link,identifier,now(),job_id))
            self._event(job_id,"published","人工确认发布链接："+link+"；需自行核验回执")
        return {"job_id":job_id,"status":"published","url":link,"verification":"manual_unverified"}

    def metrics(self, job_id, snapshot):
        job = self._one("publish_jobs", job_id)
        if job["status"] != "published":
            raise LoopError("只允许导入真实已确认发布任务的指标")
        if not isinstance(snapshot, dict):
            raise LoopError("snapshot 必须为对象")
        observed = timestamp(snapshot.get("observed_at"))
        if datetime.fromisoformat(observed) < datetime.fromisoformat(job["published_at"]):
            raise LoopError("指标观察时间不可早于发布时间")
        origin = require_text(snapshot.get("source"), "source")
        values = numbers(snapshot)
        with self.conn:
            cur = self.conn.execute("""INSERT OR IGNORE INTO metric_snapshots(job_id,observed_at,source,metrics,created_at)
              VALUES(?,?,?,?,?)""",(job_id,observed,origin,json.dumps(values),now()))
        return {"job_id":job_id,"observed_at":observed,"inserted":bool(cur.rowcount)}

    def review(self, job_id):
        job = self._one("publish_jobs",job_id)
        if job["status"] != "published":
            raise LoopError("仅对已确认发布的内容进行复盘")
        snapshot = self.conn.execute("""SELECT * FROM metric_snapshots WHERE job_id=?
            ORDER BY observed_at DESC,id DESC LIMIT 1""",(job_id,)).fetchone()
        if not snapshot:
            raise LoopError("缺少指标快照")
        values = json.loads(snapshot["metrics"])
        views = values["views"]
        interactions = sum(values[k] for k in ("likes","comments","shares","saves"))
        rate = interactions/max(views,1)
        ctr = values["clicks"]/max(views,1)
        cvr = values["conversions"]/max(values["clicks"],1)
        score = round(min(100, 40*min(rate/.10,1)+25*min(ctr/.05,1)+25*min(cvr/.10,1)+10*min(views/1000,1)),2)
        content = self._one("contents",job["content_id"])
        topic = self._one("topics",content["topic_id"])
        media = json.loads(content["media"]) if isinstance(content["media"], str) else content["media"]
        plan = media.get("expression_plan") if isinstance(media, dict) else None
        if not isinstance(plan, dict):
            plan = expression_plan(topic, job["platform"])
        low_sample = views < 100
        features = {"keyword":topic["keyword"],"platform":job["platform"],"structure":plan["label"],
            "structure_basis":plan.get("basis",{}),
            "views":views,"interaction_rate":round(rate,4),"click_rate":round(ctr,4),
            "conversion_rate_per_click":round(cvr,4),"sample_warning":low_sample,
            "snapshot_at":snapshot["observed_at"],"source":snapshot["source"]}
        advice = ["样本少于100浏览，建议延长观察窗再调整选题。"] if low_sample else [
            "保留该关键词和结构，进行不同标题/开场的 A/B 测试。" if score>=55 else
            "下轮降低该关键词优先级，优先重写开场及受众痛点，验证其他角度。"]
        if ctr < .01:
            advice.append("点击率偏低：检查封面、标题与行动引导。")
        if rate < .03:
            advice.append("互动率偏低：测试更具体的问题和评论区引导。")
        with self.conn:
            self.conn.execute("""INSERT INTO reviews(job_id,score,features,recommendations,updated_at)
              VALUES(?,?,?,?,?) ON CONFLICT(job_id) DO UPDATE SET score=excluded.score,
              features=excluded.features,recommendations=excluded.recommendations,updated_at=excluded.updated_at""",
              (job_id,score,json.dumps(features,ensure_ascii=False),json.dumps(advice,ensure_ascii=False),now()))
            self._rebuild_feedback()
        return {"job_id":job_id,"score":score,"features":features,"recommendations":advice,
            "feedback_rule":"低于100浏览不更新权重；重复复盘重算、不累计"}

    def _rebuild_feedback(self):
        grouped = defaultdict(list)
        for row in self.conn.execute("SELECT score,features FROM reviews"):
            features = json.loads(row["features"])
            if not features["sample_warning"]:
                grouped["keyword:"+features["keyword"]].append(row["score"])
        self.conn.execute("DELETE FROM feedback")
        for key, scores in grouped.items():
            # Conservative effect: one sample only +/- 2.5 points; maximum +/- 10.
            average = sum(scores)/len(scores)
            confidence = min(1, len(scores)/4)
            weight = round(max(-10,min(10,(average-50)*.5*confidence)),2)
            detail = "样本 %d 条，均分 %.1f；权重随样本量收敛且限于 ±10" % (len(scores),average)
            self.conn.execute("INSERT INTO feedback(key,weight,sample_count,detail,updated_at) VALUES(?,?,?,?,?)",
                              (key,weight,len(scores),detail,now()))

    def events(self, job_id):
        self._one("publish_jobs",job_id)
        return [dict(r) for r in self.conn.execute("SELECT * FROM publish_events WHERE job_id=? ORDER BY id",(job_id,))]

    def snapshots(self, job_id):
        self._one("publish_jobs",job_id)
        return [decode(r, "metrics") for r in self.conn.execute(
            "SELECT * FROM metric_snapshots WHERE job_id=? ORDER BY observed_at,id",(job_id,))]
