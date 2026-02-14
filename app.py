"""
产品经理工作记录与报告系统 v2
- 单入口自然语言输入
- LLM 自动解析为结构化工作日志 + 需求池
- 自动生成周报 / 月报
- 支持 --test 参数切换测试环境
"""

import os
import sys
import json
import sqlite3
from datetime import datetime, timedelta
from flask import Flask, render_template, request, jsonify, g, Response, stream_with_context
from openai import OpenAI

# ── 环境判断 ─────────────────────────────────────────────
# 用环境变量传递，确保 Flask debug reloader 子进程也能识别
if "--test" in sys.argv:
    os.environ["PM_WORKLOG_ENV"] = "test"

IS_TEST = os.environ.get("PM_WORKLOG_ENV") == "test"

app = Flask(__name__)
app.config["DATABASE"] = os.path.join(
    app.root_path, "worklog_test.db" if IS_TEST else "worklog.db"
)
app.config["IS_TEST"] = IS_TEST

# ── LLM 客户端 ───────────────────────────────────────────

LLM_BASE_URL = "http://212.64.101.194:8080/v1"
llm_client = OpenAI(api_key="EMPTY", base_url=LLM_BASE_URL)

# 缓存模型名，启动时获取一次
_model_id = None
def get_model_id():
    global _model_id
    if _model_id is None:
        _model_id = llm_client.models.list().data[0].id
        print(f"[LLM] 使用模型: {_model_id}")
    return _model_id


PARSE_SYSTEM_PROMPT = """你是一位产品经理助手。用户会用自然语言描述今天的工作内容，你需要从中提取出结构化的信息。

你的核心能力是**任务拆解**：将用户的一段话拆分为多个独立的、可跟踪的任务。

请严格按照以下 JSON 格式输出，不要输出任何其他内容：

```json
{
  "work_logs": [
    {
      "date": "YYYY-MM-DD",
      "category": "分类",
      "content": "具体工作内容（简洁概括）",
      "requirement": "关联的需求名称（如有）",
      "priority": "高/中/低",
      "status": "进行中/已完成/已搁置",
      "note": "备注"
    }
  ],
  "tasks": [
    {
      "title": "任务标题（简洁明确的动作描述）",
      "description": "任务详细说明",
      "category": "分类",
      "priority": "高/中/低",
      "status": "待办/进行中/已完成",
      "due_date": "YYYY-MM-DD 或空字符串",
      "requirement": "关联的需求名称（如有）",
      "parent_title": "父任务标题（如果是子任务的话，否则为空字符串）"
    }
  ],
  "requirements": [
    {
      "title": "需求名称",
      "description": "需求描述",
      "priority": "高/中/低",
      "status": "待评审/开发中/测试中/已上线/已搁置",
      "source": "需求来源",
      "project": "所属项目组（如有，如：好伴APP、体重管理、运营平台等，没有就留空）"
    }
  ],
  "reply": "用自然、友好的语气简短回复用户，确认记录了什么内容，列出拆解出的任务，如果有建议也可以给出"
}
```

规则：
1. 从用户输入中拆分出一条或多条**已完成的工作**记录到 work_logs
2. **任务拆解**（核心能力）：
   - 将用户提到的待办事项、后续工作、计划安排拆解为独立的 tasks
   - 每个 task 应该是一个**可执行的最小动作**，标题用动词开头（如"编写XX文档"、"对接XX接口"）
   - 一个大任务要拆成多个子任务，通过 parent_title 关联
   - 已经完成的工作也可以生成对应的已完成任务
   - 如果用户描述了一件复杂的事，主动拆成 3-5 个步骤任务
3. 如果提到了新需求、功能点，提取到 requirements
4. 如果没有待办任务，tasks 可以为空数组；如果没有需求，requirements 也可以为空
5. 日期：如果用户说了"今天"就用今天日期，说了"昨天"就用昨天，没说就默认今天
6. category 从以下选择：需求分析、产品设计、项目管理、数据分析、沟通协调、用户调研、竞品分析、日常
7. 根据上下文判断优先级和状态
8. reply 字段中要清晰列出拆解结果，让用户一目了然
9. 只输出 JSON，不要 markdown 代码块标记"""


REPORT_SYSTEM_PROMPT = """你是一位资深产品经理助手，擅长撰写符合 SMART 原则的工作报告。
用户会提供一段时间内的工作日志数据（JSON 格式），请你根据这些数据生成一份专业的工作报告。

## SMART 原则要求（贯穿全文）

所有工作成果和计划描述必须严格遵循 SMART 原则：
- **S（Specific 具体的）**：明确描述做了什么、产出了什么，避免模糊表述。❌"推进了需求" → ✅"完成用户中心3.0改版PRD共28页，覆盖5个核心模块"
- **M（Measurable 可衡量的）**：用数据量化成果。包括完成数量、百分比、耗时、覆盖范围等。❌"提升了留存" → ✅"7日留存率从38%提升至42%，环比增长10.5%"
- **A（Achievable 可实现的）**：下周/下月计划要基于当前进度合理推导，不空谈愿景
- **R（Relevant 相关的）**：每项工作要关联到具体需求或业务目标，说明其价值和意义
- **T（Time-bound 有时限的）**：所有待办和计划必须有明确时间节点。❌"后续跟进" → ✅"2月20日前完成评审，2月28日前进入开发"

## 报告结构

请按以下结构输出 Markdown 格式报告：

### 一、本周期概览
- 时间范围、总工作项数
- 按分类统计数量（用表格呈现）
- 完成率 = 已完成数 / 总数，给出百分比

### 二、重点工作成果（SMART 描述）
- 按重要程度排列，每项成果用 SMART 格式描述
- 必须包含：做了什么（S）、量化结果（M）、关联需求/目标（R）、完成时间（T）
- 示例格式："**[需求名称]** 完成XX工作，产出XX成果（数据），于X月X日完成，支撑XX业务目标"

### 三、需求进展跟踪
- 用表格列出相关需求的当前状态、本周期进展、下一步计划及时间节点
- 每个需求的下一步必须有明确 deadline

### 四、待办事项与下周期计划（SMART 描述）
- 每条待办必须满足：具体动作（S）、可衡量交付物（M）、明确截止时间（T）
- 按优先级排列，标注关联需求（R）
- 示例格式："**P0** 2月20日前完成积分商城PRD终稿（约30页），发起技术评审 → 关联需求：积分商城"

### 五、风险与建议
- 识别当前工作中的风险点（进度延期、资源不足等）
- 给出具体可执行的建议，带时间要求

## 其他要求
- 语言专业简洁，适合直接提交给领导
- 数据要从实际日志中提取，不要编造
- 如果日志中缺少量化数据，可以基于工作内容合理推断，但要标注"（预估）"
"""


# ── 数据库工具 ──────────────────────────────────────────────

def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = get_db()
    db.executescript("""
    CREATE TABLE IF NOT EXISTS work_logs (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        date        TEXT    NOT NULL,
        category    TEXT    NOT NULL DEFAULT '日常',
        content     TEXT    NOT NULL,
        requirement TEXT    DEFAULT '',
        priority    TEXT    DEFAULT '中',
        status      TEXT    DEFAULT '进行中',
        note        TEXT    DEFAULT '',
        raw_input   TEXT    DEFAULT '',
        created_at  TEXT    DEFAULT (datetime('now','localtime')),
        updated_at  TEXT    DEFAULT (datetime('now','localtime'))
    );

    CREATE TABLE IF NOT EXISTS requirements (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        title       TEXT    NOT NULL,
        description TEXT    DEFAULT '',
        priority    TEXT    DEFAULT '中',
        status      TEXT    DEFAULT '待评审',
        source      TEXT    DEFAULT '',
        project     TEXT    DEFAULT '',
        created_at  TEXT    DEFAULT (datetime('now','localtime')),
        updated_at  TEXT    DEFAULT (datetime('now','localtime'))
    );

    CREATE TABLE IF NOT EXISTS tasks (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        title       TEXT    NOT NULL,
        description TEXT    DEFAULT '',
        category    TEXT    DEFAULT '日常',
        priority    TEXT    DEFAULT '中',
        status      TEXT    DEFAULT '待办',
        due_date    TEXT    DEFAULT '',
        requirement TEXT    DEFAULT '',
        parent_id   INTEGER DEFAULT NULL,
        created_at  TEXT    DEFAULT (datetime('now','localtime')),
        updated_at  TEXT    DEFAULT (datetime('now','localtime')),
        FOREIGN KEY (parent_id) REFERENCES tasks(id) ON DELETE SET NULL
    );
    """)
    db.commit()

    # 迁移：为旧数据库添加 project 列
    try:
        db.execute("ALTER TABLE requirements ADD COLUMN project TEXT DEFAULT ''")
        db.commit()
    except Exception:
        pass  # 列已存在


# ── 页面路由 ──────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html", is_test=IS_TEST)


@app.route("/api/env")
def get_env():
    return jsonify({"is_test": IS_TEST})


# ── 核心：LLM 智能解析 ───────────────────────────────────

@app.route("/api/parse", methods=["POST"])
def parse_input():
    """接收自然语言输入，调用 LLM 解析并存入数据库"""
    data = request.json
    raw_text = data.get("text", "").strip()
    if not raw_text:
        return jsonify({"error": "请输入工作内容"}), 400

    today_str = datetime.now().strftime("%Y-%m-%d")
    yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

    user_msg = f"今天是 {today_str}（昨天是 {yesterday_str}）。\n\n用户输入：\n{raw_text}"

    try:
        model_id = get_model_id()
        resp = llm_client.chat.completions.create(
            model=model_id,
            messages=[
                {"role": "system", "content": PARSE_SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.3,
            top_p=0.95,
            max_tokens=4096,
            seed=42,
            stream=False,
            extra_body={
                "top_k": 20,
                "min_p": 0.0,
                "presence_penalty": 0.5,
                "chat_template_kwargs": {"enable_thinking": False},
            },
        )

        reply_text = resp.choices[0].message.content.strip()

        # 尝试提取 JSON（兼容模型可能包裹了 ```json ... ```）
        json_text = reply_text
        if "```json" in json_text:
            json_text = json_text.split("```json")[1].split("```")[0].strip()
        elif "```" in json_text:
            json_text = json_text.split("```")[1].split("```")[0].strip()

        parsed = json.loads(json_text)

        # 存入数据库
        db = get_db()
        logs_saved = 0
        reqs_saved = 0
        tasks_saved = 0

        for log in parsed.get("work_logs", []):
            db.execute(
                """INSERT INTO work_logs (date, category, content, requirement, priority, status, note, raw_input)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    log.get("date", today_str),
                    log.get("category", "日常"),
                    log.get("content", ""),
                    log.get("requirement", ""),
                    log.get("priority", "中"),
                    log.get("status", "进行中"),
                    log.get("note", ""),
                    raw_text,
                ),
            )
            logs_saved += 1

        # 保存任务（先保存父任务，再保存子任务）
        parent_tasks = [t for t in parsed.get("tasks", []) if not t.get("parent_title")]
        child_tasks = [t for t in parsed.get("tasks", []) if t.get("parent_title")]

        # title -> id 映射，用于关联子任务
        title_id_map = {}

        for task in parent_tasks:
            title = task.get("title", "")
            # 跳过空标题和完全重复的任务
            if not title:
                continue
            existing = db.execute("SELECT id FROM tasks WHERE title = ? AND status != '已完成'", (title,)).fetchone()
            if existing:
                title_id_map[title] = existing["id"]
                continue
            cur = db.execute(
                """INSERT INTO tasks (title, description, category, priority, status, due_date, requirement, parent_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, NULL)""",
                (
                    title,
                    task.get("description", ""),
                    task.get("category", "日常"),
                    task.get("priority", "中"),
                    task.get("status", "待办"),
                    task.get("due_date", ""),
                    task.get("requirement", ""),
                ),
            )
            title_id_map[title] = cur.lastrowid
            tasks_saved += 1

        for task in child_tasks:
            title = task.get("title", "")
            if not title:
                continue
            existing = db.execute("SELECT id FROM tasks WHERE title = ? AND status != '已完成'", (title,)).fetchone()
            if existing:
                continue
            parent_title = task.get("parent_title", "")
            parent_id = title_id_map.get(parent_title)
            cur = db.execute(
                """INSERT INTO tasks (title, description, category, priority, status, due_date, requirement, parent_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    title,
                    task.get("description", ""),
                    task.get("category", "日常"),
                    task.get("priority", "中"),
                    task.get("status", "待办"),
                    task.get("due_date", ""),
                    task.get("requirement", ""),
                    parent_id,
                ),
            )
            tasks_saved += 1

        for req in parsed.get("requirements", []):
            existing = db.execute(
                "SELECT id FROM requirements WHERE title = ?", (req.get("title", ""),)
            ).fetchone()
            if not existing:
                db.execute(
                    """INSERT INTO requirements (title, description, priority, status, source, project)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        req.get("title", ""),
                        req.get("description", ""),
                        req.get("priority", "中"),
                        req.get("status", "待评审"),
                        req.get("source", ""),
                        req.get("project", ""),
                    ),
                )
                reqs_saved += 1

        db.commit()

        return jsonify({
            "ok": True,
            "reply": parsed.get("reply", "已记录！"),
            "logs_saved": logs_saved,
            "reqs_saved": reqs_saved,
            "tasks_saved": tasks_saved,
            "parsed": parsed,
        })

    except json.JSONDecodeError as e:
        return jsonify({
            "ok": False,
            "error": f"LLM 返回格式异常，请重试",
            "raw_response": reply_text,
        }), 500
    except Exception as e:
        return jsonify({
            "ok": False,
            "error": f"解析失败：{str(e)}",
        }), 500


# ── LLM 生成报告（流式）──────────────────────────────────

@app.route("/api/report/generate", methods=["POST"])
def generate_report():
    """用 LLM 生成专业报告，支持流式输出"""
    data = request.json
    report_type = data.get("type", "weekly")  # weekly / monthly
    logs = data.get("logs", [])
    tasks = data.get("tasks", [])
    period = data.get("period", "")
    requirements = data.get("requirements", [])

    if not logs and not tasks:
        return jsonify({"error": "该时段没有工作记录和任务"}), 400

    user_msg = f"""请为以下 {period} 的工作数据生成{"周报" if report_type == "weekly" else "月报"}：

工作日志：
{json.dumps(logs, ensure_ascii=False, indent=2)}

{"任务完成情况：" + chr(10) + json.dumps(tasks, ensure_ascii=False, indent=2) if tasks else ""}

{"需求池状态：" + chr(10) + json.dumps(requirements, ensure_ascii=False, indent=2) if requirements else ""}
"""

    def stream():
        try:
            model_id = get_model_id()
            resp = llm_client.chat.completions.create(
                model=model_id,
                messages=[
                    {"role": "system", "content": REPORT_SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
                temperature=0.6,
                top_p=0.95,
                max_tokens=8192,
                seed=42,
                stream=True,
                extra_body={
                    "top_k": 20,
                    "min_p": 0.0,
                    "presence_penalty": 0.5,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            )
            for chunk in resp:
                delta = chunk.choices[0].delta
                content_piece = getattr(delta, "content", None)
                if content_piece:
                    yield f"data: {json.dumps({'content': content_piece}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return Response(stream_with_context(stream()), mimetype="text/event-stream")


# ── 工作日志 API ──────────────────────────────────────────

@app.route("/api/logs", methods=["GET"])
def get_logs():
    db = get_db()
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    category = request.args.get("category", "")

    sql = "SELECT * FROM work_logs WHERE 1=1"
    params = []
    if date_from:
        sql += " AND date >= ?"
        params.append(date_from)
    if date_to:
        sql += " AND date <= ?"
        params.append(date_to)
    if category:
        sql += " AND category = ?"
        params.append(category)
    sql += " ORDER BY date DESC, created_at DESC"

    rows = db.execute(sql, params).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/logs/<int:log_id>", methods=["PUT"])
def update_log(log_id):
    data = request.json
    db = get_db()
    fields = []
    params = []
    for key in ("date", "category", "content", "requirement", "priority", "status", "note"):
        if key in data:
            fields.append(f"{key} = ?")
            params.append(data[key])
    if fields:
        fields.append("updated_at = datetime('now','localtime')")
        params.append(log_id)
        db.execute(f"UPDATE work_logs SET {', '.join(fields)} WHERE id = ?", params)
        db.commit()
    return jsonify({"ok": True})


@app.route("/api/logs/<int:log_id>", methods=["DELETE"])
def delete_log(log_id):
    db = get_db()
    db.execute("DELETE FROM work_logs WHERE id = ?", (log_id,))
    db.commit()
    return jsonify({"ok": True})


# ── 需求列表 API ──────────────────────────────────────────

@app.route("/api/requirements", methods=["GET"])
def get_requirements():
    db = get_db()
    status = request.args.get("status", "")
    project = request.args.get("project", "")
    sql = "SELECT * FROM requirements WHERE 1=1"
    params = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if project:
        sql += " AND project = ?"
        params.append(project)
    sql += " ORDER BY CASE priority WHEN '高' THEN 1 WHEN '中' THEN 2 WHEN '低' THEN 3 END, created_at DESC"
    rows = db.execute(sql, params).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/projects")
def get_projects():
    db = get_db()
    rows = db.execute("SELECT DISTINCT project FROM requirements WHERE project != '' ORDER BY project").fetchall()
    return jsonify([r["project"] for r in rows])


@app.route("/api/requirements/<int:req_id>", methods=["PUT"])
def update_requirement(req_id):
    data = request.json
    db = get_db()
    fields = []
    params = []
    for key in ("title", "description", "priority", "status", "source", "project"):
        if key in data:
            fields.append(f"{key} = ?")
            params.append(data[key])
    if fields:
        fields.append("updated_at = datetime('now','localtime')")
        params.append(req_id)
        db.execute(f"UPDATE requirements SET {', '.join(fields)} WHERE id = ?", params)
        db.commit()
    return jsonify({"ok": True})


@app.route("/api/requirements/<int:req_id>", methods=["DELETE"])
def delete_requirement(req_id):
    db = get_db()
    db.execute("DELETE FROM requirements WHERE id = ?", (req_id,))
    db.commit()
    return jsonify({"ok": True})


# ── 任务 API ─────────────────────────────────────────────

@app.route("/api/tasks", methods=["GET"])
def get_tasks():
    db = get_db()
    status = request.args.get("status", "")
    parent_only = request.args.get("parent_only", "")

    sql = "SELECT * FROM tasks WHERE 1=1"
    params = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if parent_only == "1":
        sql += " AND parent_id IS NULL"
    sql += " ORDER BY CASE priority WHEN '高' THEN 1 WHEN '中' THEN 2 WHEN '低' THEN 3 END, created_at DESC"

    rows = db.execute(sql, params).fetchall()
    tasks = [dict(r) for r in rows]

    # 为每个父任务挂载子任务
    if parent_only == "1":
        for t in tasks:
            children = db.execute(
                "SELECT * FROM tasks WHERE parent_id = ? ORDER BY CASE priority WHEN '高' THEN 1 WHEN '中' THEN 2 WHEN '低' THEN 3 END, created_at",
                (t["id"],)
            ).fetchall()
            t["children"] = [dict(c) for c in children]

    return jsonify(tasks)


@app.route("/api/tasks", methods=["POST"])
def add_task():
    data = request.json
    db = get_db()
    cur = db.execute(
        """INSERT INTO tasks (title, description, category, priority, status, due_date, requirement, parent_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            data["title"],
            data.get("description", ""),
            data.get("category", "日常"),
            data.get("priority", "中"),
            data.get("status", "待办"),
            data.get("due_date", ""),
            data.get("requirement", ""),
            data.get("parent_id"),
        ),
    )
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid})


@app.route("/api/tasks/<int:task_id>", methods=["PUT"])
def update_task(task_id):
    data = request.json
    db = get_db()
    fields = []
    params = []
    for key in ("title", "description", "category", "priority", "status", "due_date", "requirement", "parent_id"):
        if key in data:
            fields.append(f"{key} = ?")
            params.append(data[key])
    if fields:
        fields.append("updated_at = datetime('now','localtime')")
        params.append(task_id)
        db.execute(f"UPDATE tasks SET {', '.join(fields)} WHERE id = ?", params)
        db.commit()
    return jsonify({"ok": True})


@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
def delete_task(task_id):
    db = get_db()
    # 同时删除子任务
    db.execute("DELETE FROM tasks WHERE parent_id = ?", (task_id,))
    db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    db.commit()
    return jsonify({"ok": True})


# ── 统计 API ─────────────────────────────────────────────

@app.route("/api/stats")
def get_stats():
    db = get_db()
    today_str = datetime.now().strftime("%Y-%m-%d")
    dt = datetime.now()
    monday = (dt - timedelta(days=dt.weekday())).strftime("%Y-%m-%d")
    sunday = (dt - timedelta(days=dt.weekday()) + timedelta(days=6)).strftime("%Y-%m-%d")

    today_logs = db.execute("SELECT count(*) FROM work_logs WHERE date = ?", (today_str,)).fetchone()[0]
    week_done = db.execute("SELECT count(*) FROM work_logs WHERE date BETWEEN ? AND ? AND status = '已完成'", (monday, sunday)).fetchone()[0]
    tasks_doing = db.execute("SELECT count(*) FROM tasks WHERE status = '进行中'").fetchone()[0]
    tasks_todo = db.execute("SELECT count(*) FROM tasks WHERE status = '待办'").fetchone()[0]
    tasks_done = db.execute("SELECT count(*) FROM tasks WHERE status = '已完成'").fetchone()[0]
    reqs_total = db.execute("SELECT count(*) FROM requirements").fetchone()[0]
    reqs_dev = db.execute("SELECT count(*) FROM requirements WHERE status = '开发中'").fetchone()[0]

    return jsonify({
        "today_logs": today_logs,
        "week_done": week_done,
        "tasks_doing": tasks_doing,
        "tasks_todo": tasks_todo,
        "tasks_done": tasks_done,
        "reqs_total": reqs_total,
        "reqs_dev": reqs_dev,
    })


# ── 搜索 API ─────────────────────────────────────────────

@app.route("/api/search")
def search():
    db = get_db()
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"logs": [], "tasks": [], "requirements": []})

    like = f"%{q}%"
    logs = db.execute(
        "SELECT * FROM work_logs WHERE content LIKE ? OR requirement LIKE ? OR note LIKE ? ORDER BY date DESC LIMIT 20",
        (like, like, like)
    ).fetchall()
    tasks = db.execute(
        "SELECT * FROM tasks WHERE title LIKE ? OR description LIKE ? ORDER BY created_at DESC LIMIT 20",
        (like, like)
    ).fetchall()
    reqs = db.execute(
        "SELECT * FROM requirements WHERE title LIKE ? OR description LIKE ? ORDER BY created_at DESC LIMIT 20",
        (like, like)
    ).fetchall()

    return jsonify({
        "logs": [dict(r) for r in logs],
        "tasks": [dict(r) for r in tasks],
        "requirements": [dict(r) for r in reqs],
    })


# ── 报告数据 API ─────────────────────────────────────────

@app.route("/api/report/weekly", methods=["GET"])
def weekly_report():
    db = get_db()
    target = request.args.get("date", datetime.now().strftime("%Y-%m-%d"))
    dt = datetime.strptime(target, "%Y-%m-%d")
    monday = dt - timedelta(days=dt.weekday())
    sunday = monday + timedelta(days=6)

    logs = db.execute(
        "SELECT * FROM work_logs WHERE date BETWEEN ? AND ? ORDER BY date, created_at",
        (monday.strftime("%Y-%m-%d"), sunday.strftime("%Y-%m-%d")),
    ).fetchall()

    reqs = db.execute("SELECT * FROM requirements ORDER BY created_at DESC").fetchall()

    # 本周相关任务：已完成（本周更新的）+ 进行中 + 待办
    sunday_end = sunday.strftime("%Y-%m-%d") + " 23:59:59"
    tasks = db.execute(
        """SELECT * FROM tasks WHERE
           (status = '已完成' AND updated_at >= ? AND updated_at <= ?)
           OR status IN ('进行中', '待办')
           ORDER BY CASE status WHEN '已完成' THEN 1 WHEN '进行中' THEN 2 WHEN '待办' THEN 3 END,
                    CASE priority WHEN '高' THEN 1 WHEN '中' THEN 2 WHEN '低' THEN 3 END""",
        (monday.strftime("%Y-%m-%d") + " 00:00:00", sunday_end),
    ).fetchall()

    return jsonify({
        "period": f"{monday.strftime('%Y-%m-%d')} ~ {sunday.strftime('%Y-%m-%d')}",
        "monday": monday.strftime("%Y-%m-%d"),
        "sunday": sunday.strftime("%Y-%m-%d"),
        "logs": [dict(r) for r in logs],
        "tasks": [dict(r) for r in tasks],
        "requirements": [dict(r) for r in reqs],
        "summary": _build_summary([dict(r) for r in logs]),
    })


@app.route("/api/report/monthly", methods=["GET"])
def monthly_report():
    db = get_db()
    month_str = request.args.get("month", datetime.now().strftime("%Y-%m"))
    year, month = map(int, month_str.split("-"))
    first_day = f"{year}-{month:02d}-01"
    if month == 12:
        last_day = f"{year + 1}-01-01"
    else:
        last_day = f"{year}-{month + 1:02d}-01"

    logs = db.execute(
        "SELECT * FROM work_logs WHERE date >= ? AND date < ? ORDER BY date, created_at",
        (first_day, last_day),
    ).fetchall()

    reqs = db.execute("SELECT * FROM requirements ORDER BY created_at DESC").fetchall()

    return jsonify({
        "period": f"{year}年{month}月",
        "first_day": first_day,
        "last_day": last_day,
        "logs": [dict(r) for r in logs],
        "requirements": [dict(r) for r in reqs],
        "summary": _build_summary([dict(r) for r in logs]),
    })


def _build_summary(logs):
    categories = {}
    statuses = {}
    for log in logs:
        cat = log["category"]
        st = log["status"]
        categories[cat] = categories.get(cat, 0) + 1
        statuses[st] = statuses.get(st, 0) + 1
    return {
        "total": len(logs),
        "by_category": categories,
        "by_status": statuses,
    }


# ── 启动 ─────────────────────────────────────────────────

with app.app_context():
    init_db()

if __name__ == "__main__":
    # 移除自定义参数，避免 Flask 报错
    clean_argv = [a for a in sys.argv if a != "--test"]
    sys.argv = clean_argv
    port = 5001
    print(f"  环境: {'测试' if IS_TEST else '生产'}")
    print(f"  地址: http://127.0.0.1:{port}\n")
    app.run(debug=True, port=port)
