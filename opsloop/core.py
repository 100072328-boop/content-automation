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
STRUCTURES = {"wechat": "问题—分析—案例—行动清单", "xiaohongshu": "痛点—经验—步骤—提问", "douyin": "3秒钩子—演示—结果—行动", "channels": "场景—观点—证据—互动"}
METRICS = ("views", "likes", "comments", "shares", "saves", "clicks", "conversions")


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
        prompt = ("请用中文针对%s创作内容，主题：%s。依据：%s。结构：%s。"
                  "仅返回 JSON 对象，包含 title 和 body 两个字符串。不要编造具体数据、引用或功效承诺；末尾留人工核实提示。" %
                  (LABELS[platform], topic["title"], topic["rationale"], STRUCTURES[platform]))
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
            llm = self._llm(topic, platform)
            if llm:
                title, body = llm
                mode = "llm"
            else:
                title = ("%s｜%s" % (topic["keyword"], LABELS[platform]))
                body = ("【开场】%s\n【核心】围绕“%s”，从%s的角度呈现。\n"
                    "【建议结构】%s。\n【互动】你最想了解哪个环节？\n"
                    "【审核提示】核实事实、素材授权和平台规则后再发布。" %
                    (topic["title"], topic["keyword"], json.loads(topic["evidence"])[0]["audience"], STRUCTURES[platform]))
                mode = "template"
            generated.append((platform, title, body, mode))
        result = []
        with self.conn:
            for platform, title, body, mode in generated:
                stem = "topic%d-%s" % (topic_id, platform)
                cover = assets / (stem + ".svg")
                shots = assets / (stem + "-storyboard.json")
                safe = html.escape(title[:30])
                cover.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1440" viewBox="0 0 1080 1440"><rect width="1080" height="1440" fill="#f6f3ed"/><rect x="65" y="65" width="950" height="1310" rx="34" fill="#183439"/><text x="110" y="570" fill="white" font-size="54" font-family="sans-serif">%s</text><text x="110" y="1270" fill="#d3d9cb" font-size="32" font-family="sans-serif">%s · 待审核</text></svg>' % (safe, LABELS[platform]), encoding="utf-8")
                storyboard = {"platform": platform, "topic_id": topic_id, "rendered_video": False,
                    "aspect_ratio": "9:16", "shots": [
                        {"seconds": 3, "visual": "场景与核心问题", "voiceover": title},
                        {"seconds": 8, "visual": "拆解案例或关键步骤；使用已获授权素材", "voiceover": body[:90]},
                        {"seconds": 4, "visual": "收束观点与互动提问", "voiceover": "你怎么看？"}],
                    "review_required": ["事实与版权", "肖像和平台规则", "视频渲染与字幕"]}
                shots.write_text(json.dumps(storyboard, ensure_ascii=False, indent=2), encoding="utf-8")
                media = {"cover_svg": str(cover), "video_storyboard_json": str(shots), "video_rendered": False}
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
        low_sample = views < 100
        features = {"keyword":topic["keyword"],"platform":job["platform"],"structure":STRUCTURES[job["platform"]],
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
