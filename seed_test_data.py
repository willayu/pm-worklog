"""
测试数据灌入脚本
用法：python3 seed_test_data.py
功能：清空 worklog_test.db 并灌入样例数据
"""

import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(__file__), "worklog_test.db")

def seed():
    db = sqlite3.connect(DB_PATH)

    # 建表（与 app.py init_db 一致）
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

    # 清空旧数据
    db.execute("DELETE FROM work_logs")
    db.execute("DELETE FROM tasks")
    db.execute("DELETE FROM requirements")

    # ── 工作日志 ────────────────────────
    logs = [
        ('2026-02-09', '沟通协调', '参加产品部周会，同步各项目进展', '', '高', '已完成', '明确本周重点'),
        ('2026-02-09', '需求分析', '整理运营提交的春季活动需求清单', '春季营销活动', '中', '已完成', '共12条需求'),
        ('2026-02-10', '产品设计', '完成好伴APP健康打卡功能的交互稿', '健康打卡功能', '高', '已完成', '已同步给UI'),
        ('2026-02-10', '竞品分析', '分析薄荷健康、Keep的打卡机制', '健康打卡功能', '中', '已完成', '输出竞品分析文档'),
        ('2026-02-10', '沟通协调', '与算法团队对齐打卡提醒推送策略', '健康打卡功能', '中', '已完成', ''),
        ('2026-02-11', '项目管理', '跟进体重管理模块开发进度，协调接口联调', '体重管理优化', '高', '已完成', '后端接口延期1天'),
        ('2026-02-11', '产品设计', '设计会员等级体系的成长值规则', '会员等级体系', '高', '进行中', '参考竞品方案'),
        ('2026-02-11', '数据分析', '分析上周用户留存数据，输出留存报告', '', '中', '已完成', '7日留存42%'),
        ('2026-02-12', '需求分析', '收集客服反馈的用户高频问题', '', '中', '已完成', '整理了Top20问题'),
        ('2026-02-12', '产品设计', '输出积分商城PRD初稿', '积分商城', '高', '进行中', '预计明天完成'),
        ('2026-02-12', '沟通协调', '与iOS/Android开发确认3.2版本排期', '', '高', '已完成', '3月1日提审'),
        ('2026-02-13', '用户调研', '组织5名核心用户进行健康功能体验访谈', '健康打卡功能', '中', '已完成', '收集到有价值反馈'),
        ('2026-02-13', '产品设计', '根据用户反馈迭代打卡功能原型', '健康打卡功能', '高', '已完成', ''),
        ('2026-02-13', '项目管理', '主持健康打卡功能需求评审会', '健康打卡功能', '高', '已完成', '评审通过，进入开发'),
        ('2026-02-14', '产品设计', '继续完善积分商城PRD，补充兑换规则', '积分商城', '高', '进行中', ''),
        ('2026-02-14', '数据分析', '复盘春节活动数据效果', '', '中', '已完成', '转化率提升15%'),
        ('2026-02-14', '沟通协调', '与设计团队对齐会员等级视觉方案', '会员等级体系', '中', '进行中', ''),
        ('2026-02-02', '产品设计', '完成体重管理模块改版方案', '体重管理优化', '高', '已完成', ''),
        ('2026-02-03', '项目管理', '制定好伴APP 3.2版本迭代计划', '', '高', '已完成', ''),
        ('2026-02-04', '需求分析', '梳理3.2版本需求优先级', '', '高', '已完成', 'P0需求5个'),
        ('2026-02-05', '沟通协调', '与技术负责人评估3.2技术方案可行性', '', '高', '已完成', ''),
        ('2026-02-06', '产品设计', '输出体重管理模块UI设计需求文档', '体重管理优化', '中', '已完成', ''),
    ]
    for l in logs:
        db.execute("INSERT INTO work_logs (date,category,content,requirement,priority,status,note) VALUES (?,?,?,?,?,?,?)", l)

    # ── 需求池 ──────────────────────────
    reqs = [
        ('健康打卡功能', '支持每日健康打卡，包括饮水、运动、睡眠等维度，配合提醒推送', '高', '开发中', '产品规划'),
        ('体重管理优化', '重构体重记录模块，新增趋势图表、目标设定、智能建议', '高', '开发中', '用户反馈'),
        ('积分商城', '搭建积分兑换体系，支持虚拟权益和实物商品兑换', '高', '待评审', '产品规划'),
        ('会员等级体系', '设计成长值体系，划分会员等级，差异化权益', '高', '待评审', '产品规划'),
        ('春季营销活动', '配合运营团队策划春季健康挑战赛活动', '中', '待评审', '运营团队'),
        ('第三方登录', '支持微信、Apple ID 一键登录', '中', '待评审', '用户反馈'),
        ('消息中心改版', '优化消息推送分类和展示，支持消息免打扰设置', '低', '待评审', '客服反馈'),
        ('深色模式适配', '全APP适配深色模式', '低', '已搁置', '用户反馈'),
    ]
    for r in reqs:
        db.execute("INSERT INTO requirements (title,description,priority,status,source,project) VALUES (?,?,?,?,?,?)", (*r, ''))

    # ── 任务（父任务）─────────────────────
    parent_tasks = [
        ('完善积分商城PRD', '补充兑换规则、积分获取路径、风控策略等细节', '产品设计', '高', '进行中', '2026-02-17', '积分商城'),
        ('推进会员等级体系设计', '确定等级划分、成长值规则、权益内容', '产品设计', '高', '进行中', '2026-02-20', '会员等级体系'),
        ('跟进健康打卡开发进度', '确保开发按期完成，协调测试资源', '项目管理', '高', '待办', '2026-02-28', '健康打卡功能'),
        ('准备3.2版本提审材料', '整理应用商店截图、更新说明、审核材料', '项目管理', '中', '待办', '2026-02-27', ''),
        ('春季活动方案策划', '与运营共同策划活动玩法和产品配合方案', '需求分析', '中', '待办', '2026-02-21', '春季营销活动'),
    ]
    parent_ids = {}
    for t in parent_tasks:
        cur = db.execute("INSERT INTO tasks (title,description,category,priority,status,due_date,requirement,parent_id) VALUES (?,?,?,?,?,?,?,NULL)", t)
        parent_ids[t[0]] = cur.lastrowid

    # ── 子任务 ──────────────────────────
    child_tasks = [
        ('梳理积分获取渠道和规则', '', '产品设计', '高', '已完成', '2026-02-15', '积分商城', parent_ids['完善积分商城PRD']),
        ('设计积分兑换流程和页面', '', '产品设计', '高', '进行中', '2026-02-16', '积分商城', parent_ids['完善积分商城PRD']),
        ('制定积分风控和防刷策略', '', '产品设计', '中', '待办', '2026-02-17', '积分商城', parent_ids['完善积分商城PRD']),
        ('输出PRD终稿并发起评审', '', '产品设计', '高', '待办', '2026-02-17', '积分商城', parent_ids['完善积分商城PRD']),
        ('调研竞品会员体系方案', '', '竞品分析', '中', '已完成', '2026-02-14', '会员等级体系', parent_ids['推进会员等级体系设计']),
        ('确定等级划分标准和成长值算法', '', '产品设计', '高', '进行中', '2026-02-18', '会员等级体系', parent_ids['推进会员等级体系设计']),
        ('设计各等级权益内容', '', '产品设计', '高', '待办', '2026-02-19', '会员等级体系', parent_ids['推进会员等级体系设计']),
        ('与设计团队对齐会员页视觉方案', '', '沟通协调', '中', '进行中', '2026-02-20', '会员等级体系', parent_ids['推进会员等级体系设计']),
        ('制定开发里程碑和验收标准', '', '项目管理', '高', '待办', '2026-02-16', '健康打卡功能', parent_ids['跟进健康打卡开发进度']),
        ('每日同步开发进度并记录风险', '', '项目管理', '中', '待办', '2026-02-28', '健康打卡功能', parent_ids['跟进健康打卡开发进度']),
        ('协调测试团队准备测试用例', '', '项目管理', '中', '待办', '2026-02-22', '健康打卡功能', parent_ids['跟进健康打卡开发进度']),
        ('整理应用商店更新文案', '', '日常', '中', '待办', '2026-02-25', '', parent_ids['准备3.2版本提审材料']),
        ('制作应用商店截图和预览视频', '', '日常', '中', '待办', '2026-02-26', '', parent_ids['准备3.2版本提审材料']),
        ('提交审核并跟进审核状态', '', '日常', '高', '待办', '2026-02-27', '', parent_ids['准备3.2版本提审材料']),
    ]
    for t in child_tasks:
        db.execute("INSERT INTO tasks (title,description,category,priority,status,due_date,requirement,parent_id) VALUES (?,?,?,?,?,?,?,?)", t)

    db.commit()

    # 统计
    print(f"数据库: {DB_PATH}")
    print(f"工作日志: {db.execute('SELECT count(*) FROM work_logs').fetchone()[0]} 条")
    print(f"需求池:   {db.execute('SELECT count(*) FROM requirements').fetchone()[0]} 条")
    print(f"任务:     {db.execute('SELECT count(*) FROM tasks WHERE parent_id IS NULL').fetchone()[0]} 个父任务 + "
          f"{db.execute('SELECT count(*) FROM tasks WHERE parent_id IS NOT NULL').fetchone()[0]} 个子任务")
    print("测试数据灌入完成！")
    db.close()


if __name__ == "__main__":
    seed()
