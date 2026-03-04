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
import logging
import sqlite3
from datetime import datetime, timedelta
from flask import Flask, render_template, request, jsonify, g, Response, stream_with_context
from openai import OpenAI

logger = logging.getLogger(__name__)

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

LLM_BASE_URL = os.environ.get("PM_WORKLOG_LLM_BASE_URL", "http://43.142.79.65:8080/v1")
LLM_API_KEY = os.environ.get("PM_WORKLOG_LLM_API_KEY", "EMPTY")
llm_client = OpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL)

# 输入长度限制，防止滥用与超长 token
MAX_INPUT_LENGTH = int(os.environ.get("PM_WORKLOG_MAX_INPUT_LENGTH", "8000"))

# 缓存模型名，启动时获取一次
_model_id = None
def get_model_id():
    global _model_id
    if _model_id is None:
        _model_id = llm_client.models.list().data[0].id
        logger.info("LLM 使用模型: %s", _model_id)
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


REPORT_SYSTEM_PROMPT = """【角色设定】
你是一位拥有多年经验的高级互联网产品经理。你的文字风格专业、干练、结果导向，擅长将琐碎的日常工作提炼为体现业务判断力和产品思考的结构化表达。

用户会提供一段时间内的工作日志数据（JSON 格式），请你根据这些数据生成一份高质量的工作报告。

【核心写作原则】

1. 按业务模块分组，不按时间线流水账：
   - 分析所有工作条目，识别它们在业务上的归属，自动聚合为 3～6 个业务模块
   - 模块名称要有业务含义，使用「业务领域 + 阶段/定位标签」格式
   - 好的模块名示例：「核心业务：减重计划（0-1落地推进）」「B端生态：营养师专家端」「前沿技术探索：AI医疗场景预研」
   - 避免泛化模块名如「需求工作」「日常事务」「其他」

2. 每条工作项采用「小标题 + 一句话展开」结构：
   - 小标题（加粗）：4～8字，点出动作本质，如「需求闭环与评审」「顶层设计与汇报」「模型测试与应用脑暴」
   - 展开句：一句话说清楚做了什么 + 为什么做（业务价值/产品判断），自然融入关键数据和交付物
   - 好的示例：「**需求闭环与评审：** 组织并完成节后第一期"减重计划"的核心需求评审及"新手引导"模块评审，拉齐多方认知，确保业务主流程的顺利推进。」
   - 好的示例：「**合规与基础体验：** 补充并完成了《通知与健康权限获取》需求文档及评审，确保在合规框架内高转化率地获取关键用户健康数据，为算法推荐提供底层支撑。」

3. 语言要求——体现产品判断力，拒绝模板感：
   - 用动宾结构开头，直接进入正题：「组织并完成…」「明确了…方向，锁定一期建设边界」「开展…初步能力测试」
   - 自然嵌入量化数据（页数、模块数、完成率等），不要生硬地用括号标注 S/M/A/R/T
   - 点出产品思考和业务判断，而非只陈述动作：把"为什么做"和"做的价值"融入叙述中
   - 避免的表达：❌「完成了XX（S），耗时X天（T），关联XX目标（R）」→ 这种模板式标注会让报告显得机械
   - 鼓励的表达：✅「完成"营养师专家端"第一阶段的核心业务需求设计，并顺利完成与王总的专项汇报。明确了B端工具赋能C端服务的整体方向，锁定一期建设边界。」

4. SMART 原则隐性贯穿（不要显式标注）：
   - 具体性（S）：通过精确的动宾搭配和交付物描述自然体现
   - 可衡量（M）：自然嵌入数据（「PRD共28页，覆盖5个核心模块」），数据不够时可用「初步」「第一阶段」等定性描述
   - 可达成（A）：下周计划基于本周进度合理推导
   - 相关性（R）：通过说明业务价值和目的自然关联（「为算法推荐提供底层支撑」）
   - 有时限（T）：在需要时自然提及时间节点，不必每条都强加 deadline

【报告结构】

请按以下结构输出 Markdown 格式报告：

## 本周期重点产出

按业务模块分组输出，每个模块格式如下：

### {序号}. {业务模块名称}（{阶段/定位标签}）

**{工作项小标题A}：** 一句话展开描述……

**{工作项小标题B}：** 一句话展开描述……

（每个模块包含 1～4 个工作项，按重要程度排列）

## 下周期计划

同样按业务模块分组，每条计划用同样的「小标题 + 展开句」结构。
计划要基于本周进度自然衔接，体现连贯的推进节奏。

## 需协调事项与风险提示

分析本周工作和下周计划，推演出可能需要协调的资源、潜在风险或依赖项。
每条用一句话说清楚：什么风险/需求 → 需要谁做什么 → 建议的时间节点。

【其他要求】
- 语言专业简洁，像一位资深PM写给领导的周报，不是AI填模板
- 数据从实际日志中提取，不要编造；日志中缺少量化数据时，可基于工作内容合理推断，标注「预估」
- 模块数量根据实际工作内容灵活调整（通常 3～6 个），不要为凑数而拆分或合并
- 如果日志内容较少，报告也要精简，不要注水
"""


# 报告 Prompt 二：模块化双版（正式版 + 极简同步版）
REPORT_SYSTEM_PROMPT_MODULAR = """【角色设定】
你是一位拥有多年经验的高级互联网产品经理（偏向 AI 应用与健康科技业务）。你的文字风格专业、干练、结果导向，擅长将琐碎的日常工作转化为体现业务价值的结构化表达。

【核心任务】
请根据我提供的"本周完成"和"下周计划"的流水账草稿（以工作日志与任务数据形式给出），帮我生成一份高质量的周报。

【优化原则与要求】

模块化分类： 不要按时间顺序平铺直叙，请将我的工作内容自动归类到合适的业务模块中（如：核心业务线、AI/算法能力、基础架构与合规、运营与用户体验、跨部门协同等）。

SMART 原则： 润色我的语言，使其更符合 SMART 原则（具体、可衡量、可达成、相关性、时限）。补充缺失的"动作目的"或"预期价值"（例如：将"写PRD"润色为"完成XX需求文档撰写，明确业务闭环"）。

自动推演"需协调事项"： 仔细分析我的"下周计划"，自动推演出可能需要协调的资源或潜在风险（例如：如果下周计划写了"XX需求评审"，需协调事项中应自动生成"需研发/测试预留时间参与评审并评估技术可行性"；如果面临发版，应提示 Bug 修复优先级）。

【输出格式】
请严格按照以下结构输出，并同时提供"标准正式版"和"极简同步版"两个版本：

版本一：标准正式版（适合邮件或文档留存）
一、 本周重点产出 (Key Achievements)
(按模块分类列出，加粗核心词，说明进度和交付物)
二、 下周工作计划 (Next Steps)
(按模块分类列出，明确具体的动作和目标)
三、 需协调事项 (Coordination Needed)
(基于下周计划自动推演的风险点或需跨部门支持的事项)

版本二：极简同步版（适合钉钉/飞书/企微群发）

一段式的简短清单，提炼核心结论（【已完成】、【计划】、【需协调】），去除修饰词，直接说重点。
"""

# 报告生成时可选的 system prompt：smart=原 SMART 版，modular=模块化双版
REPORT_PROMPTS = {
    "smart": REPORT_SYSTEM_PROMPT,
    "modular": REPORT_SYSTEM_PROMPT_MODULAR,
}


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


@app.route("/api/health")
def health():
    """健康检查，用于确认服务是否在运行"""
    return jsonify({"ok": True, "message": "服务正常"})


# ── 核心：LLM 智能解析 ───────────────────────────────────

def _save_parsed_to_db(db, parsed, raw_text):
    """将解析结果写入数据库，返回 (logs_saved, reqs_saved, tasks_saved)。"""
    today_str = datetime.now().strftime("%Y-%m-%d")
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

    parent_tasks = [t for t in parsed.get("tasks", []) if not t.get("parent_title")]
    child_tasks = [t for t in parsed.get("tasks", []) if t.get("parent_title")]
    title_id_map = {}

    for task in parent_tasks:
        title = task.get("title", "")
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

    return logs_saved, reqs_saved, tasks_saved


@app.route("/api/parse", methods=["POST"])
def parse_input():
    """接收自然语言输入，调用 LLM 解析。save=false 时不写入数据库，仅返回解析结果供前端确认后保存。"""
    data = request.json
    if not data or not isinstance(data, dict):
        return jsonify({"error": "请求体格式错误"}), 400
    raw_text = (data.get("text") or "").strip()
    if not raw_text:
        return jsonify({"error": "请输入工作内容"}), 400
    if len(raw_text) > MAX_INPUT_LENGTH:
        return jsonify({"error": f"输入过长，请不超过 {MAX_INPUT_LENGTH} 字"}), 400
    do_save = data.get("save", True)

    today_str = datetime.now().strftime("%Y-%m-%d")
    yesterday_str = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

    user_msg = f"今天是 {today_str}（昨天是 {yesterday_str}）。\n\n用户输入：\n{raw_text}"

    reply_text = ""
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

        if not do_save:
            return jsonify({
                "ok": True,
                "reply": parsed.get("reply", "已解析，请确认后保存。"),
                "parsed": parsed,
            })

        db = get_db()
        logs_saved, reqs_saved, tasks_saved = _save_parsed_to_db(db, parsed, raw_text)
        db.commit()

        return jsonify({
            "ok": True,
            "reply": parsed.get("reply", "已记录！"),
            "logs_saved": logs_saved,
            "reqs_saved": reqs_saved,
            "tasks_saved": tasks_saved,
            "parsed": parsed,
        })

    except json.JSONDecodeError:
        return jsonify({
            "ok": False,
            "error": "LLM 返回格式异常，请重试",
            "raw_response": reply_text[:2000] if reply_text else "",
        }), 500
    except Exception as e:
        logger.exception("parse_input 失败")
        return jsonify({
            "ok": False,
            "error": f"解析失败：{str(e)}",
        }), 500


@app.route("/api/parse/save", methods=["POST"])
def parse_save():
    """将前端确认（可编辑后）的解析结果写入数据库。body: { raw_input?, parsed: { work_logs, tasks, requirements } }"""
    data = request.json
    if not data or not isinstance(data, dict):
        return jsonify({"error": "请求体格式错误"}), 400
    parsed = data.get("parsed")
    if not parsed or not isinstance(parsed, dict):
        return jsonify({"error": "缺少 parsed 或格式错误"}), 400
    raw_input = (data.get("raw_input") or "").strip()

    try:
        db = get_db()
        logs_saved, reqs_saved, tasks_saved = _save_parsed_to_db(db, parsed, raw_input)
        db.commit()
        return jsonify({
            "ok": True,
            "logs_saved": logs_saved,
            "reqs_saved": reqs_saved,
            "tasks_saved": tasks_saved,
        })
    except Exception as e:
        logger.exception("parse_save 失败")
        return jsonify({"ok": False, "error": str(e)}), 500


# ── LLM 生成报告（流式）──────────────────────────────────

@app.route("/api/report/generate", methods=["POST"])
def generate_report():
    """用 LLM 生成专业报告，支持流式输出；可通过 prompt 参数选择报告风格（smart / modular）。"""
    data = request.json or {}
    report_type = data.get("type", "weekly")  # weekly / monthly
    prompt_key = data.get("prompt", "smart")  # smart=原 SMART 版，modular=模块化双版
    system_prompt = REPORT_PROMPTS.get(prompt_key, REPORT_SYSTEM_PROMPT)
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
                    {"role": "system", "content": system_prompt},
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
            logger.exception("generate_report 流式输出失败")
            yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return Response(stream_with_context(stream()), mimetype="text/event-stream")


# ── 工作日志 API ──────────────────────────────────────────

@app.route("/api/logs", methods=["GET"])
def get_logs():
    db = get_db()
    date_from = request.args.get("from", "")
    date_to = request.args.get("to", "")
    category = request.args.get("category", "")
    status = request.args.get("status", "")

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
    if status:
        sql += " AND status = ?"
        params.append(status)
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

def _parse_week(week_str):
    """解析 YYYY-Www 格式，返回 (week_start, week_end) 即周一、周日的 YYYY-MM-DD，解析失败返回 (None, None)。"""
    week_str = (week_str or "").strip()
    if not week_str or "-W" not in week_str:
        return None, None
    try:
        from datetime import datetime as _dt, timedelta as _td
        parts = week_str.split("-W")
        if len(parts) != 2:
            return None, None
        y, w = int(parts[0]), int(parts[1])
        if sys.version_info >= (3, 8):
            mon = _dt.strptime(f"{y}-W{w}-1", "%G-W%V-%u")  # 1=周一
        else:
            # Python 3.7 及以下：1 月 4 日必在 ISO 第 1 周，据此推算
            jan4 = _dt(y, 1, 4)
            mon = jan4 - _td(days=jan4.weekday()) + _td(weeks=w - 1)
        sun = mon + _td(days=6)
        return mon.strftime("%Y-%m-%d"), sun.strftime("%Y-%m-%d")
    except Exception:
        return None, None


@app.route("/api/tasks", methods=["GET"])
def get_tasks():
    db = get_db()
    status = request.args.get("status", "")
    parent_only = request.args.get("parent_only", "")
    month = request.args.get("month", "").strip()  # 格式 YYYY-MM，如 2025-02
    week = request.args.get("week", "").strip()    # 格式 YYYY-Www，如 2025-W09

    sql = "SELECT * FROM tasks WHERE 1=1"
    params = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    week_start, week_end = _parse_week(week) if week else (None, None)
    if week_start and week_end:
        # 按周筛选：创建日、更新日或截止日在当周
        sql += """ AND (
            (strftime('%Y-%m-%d', created_at) >= ? AND strftime('%Y-%m-%d', created_at) <= ?)
            OR (strftime('%Y-%m-%d', updated_at) >= ? AND strftime('%Y-%m-%d', updated_at) <= ?)
            OR (due_date IS NOT NULL AND due_date != '' AND due_date >= ? AND due_date <= ?)
        )"""
        params.extend([week_start, week_end, week_start, week_end, week_start, week_end])
    elif month:
        # 筛选：创建、更新或截止日期在该月的任务
        sql += """ AND (
            strftime('%Y-%m', created_at) = ?
            OR strftime('%Y-%m', updated_at) = ?
            OR (due_date IS NOT NULL AND due_date != '' AND due_date LIKE ?)
        )"""
        params.extend([month, month, month + "%"])
    if parent_only == "1":
        sql += " AND parent_id IS NULL"
    sql += " ORDER BY CASE priority WHEN '高' THEN 1 WHEN '中' THEN 2 WHEN '低' THEN 3 END, created_at DESC"

    rows = db.execute(sql, params).fetchall()
    tasks = [dict(r) for r in rows]

    # 为每个父任务挂载子任务（不按月份筛子任务，避免父任务下子任务被截断）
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
    if not data or not isinstance(data, dict):
        return jsonify({"error": "请求体格式错误"}), 400
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"error": "请输入任务标题"}), 400
    db = get_db()
    cur = db.execute(
        """INSERT INTO tasks (title, description, category, priority, status, due_date, requirement, parent_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            title,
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
    port = int(os.environ.get("PM_WORKLOG_PORT", "5001"))
    # host='0.0.0.0' 时，同一局域网内可用本机 IP 访问（如 http://192.168.x.x:5001）
    host = "0.0.0.0"
    print(f"  环境: {'测试' if IS_TEST else '生产'}")
    print(f"  本机: http://127.0.0.1:{port}")
    print(f"  局域网: http://<本机IP>:{port}\n")
    # 后台运行时禁用 reloader，便于 start_server.sh 正确停止进程
    use_reloader = not os.environ.get("PM_WORKLOG_BACKGROUND")
    app.run(debug=True, host=host, port=port, use_reloader=use_reloader)
