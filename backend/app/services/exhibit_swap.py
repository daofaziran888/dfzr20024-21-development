"""展品调换领域服务。

展览活动原本只记录展品数量，本服务补上逐件展品清单与批量调换能力：

- 策展人在展览活动下多选被换出展品、为每件指定替补实物，一次提交整组，
  生成一张「展品调换核对单」（``exhibit_swap_order``），单内按册保留明细；
- 每条明细在核对单中逐条核对：被换出/替补各自的保单、实际展位、入展事实、
  实物去向与暂存保管状态；
- 已实际布展的实物保留原入展事实，只有完成实际撤展交接后，替补才能占用同一展位；
- 替补必须使用其本人（按古籍编号登记）已确认且覆盖余下展期的保险单，
  原展品保单不得直接挪给替补册；保险工作台可按核对单为替补册登记余下展期覆盖；
- 批量单允许分册办理：某一册受阻不影响其他册独立办结；恢复原请求幂等返回原单，
  不重复产生调换单，取消整单也只作用于本单选中的明细，不影响未选展品。

持久化复用 ``app.store.store`` 的同一个 sqlite 文件，使用独立表
``exhibit_item`` / ``exhibit_swap_order``，不改变通用模块注册表的 20 个模块口径。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime
from typing import Any

from app.store import store

# ---------------------------------------------------------------------------
# 状态词汇（接口消息与前端徽标统一使用这些中文状态）
# ---------------------------------------------------------------------------

ROLE_ON_SHOW = "在展展品"
ROLE_REPLACEMENT = "替补实物"

# 被换出（展览清单内）实物状态
ITEM_SELECTED = "已选待布展"      # 已选入展览清单，尚未实际布展
ITEM_INSTALLED = "已布展"          # 已实际布展并占用展位（原入展事实保留）
ITEM_WITHDRAWN = "已撤展交接"      # 已完成实际撤展交接，展位腾空
ITEM_SWAPPED = "已调出"            # 调换办结，被替补占用展位

# 替补实物状态
REP_REGISTERED = "候选在册"        # 已登记为替补实物，尚未送达领取处
REP_ARRIVED = "已送达领取处"        # 已送达布展领取处，待实际接收
REP_STORED = "已接收暂存"          # 已暂存签收、有保管人（暂存不等于布展）
REP_INSTALLED = "已布展"           # 已上展位实际布展

# 调换明细工作流状态（由实物/保单核对结果派生）
LINE_CREATED = "已建单"
LINE_BLOCKED = "受阻"
LINE_WAIT_RECEIVE = "待接收替补"
LINE_READY_INSTALL = "待替补布展"
LINE_DONE = "已完成"
LINE_CANCELLED = "已取消"

ACTIVE_LINE_STATUSES = {
    LINE_CREATED,
    LINE_BLOCKED,
    LINE_WAIT_RECEIVE,
    LINE_READY_INSTALL,
}

TABLE_ITEMS = "exhibit_item"
TABLE_ORDERS = "exhibit_swap_order"

# 明细动作别名 -> 内部动作
ACTION_ALIASES: dict[str, str] = {
    "接收暂存": "receive",
    "替补接收": "receive",
    "暂存签收": "receive",
    "接收替补": "receive",
    "接收": "receive",
    "撤展交接": "withdraw",
    "办理撤展交接": "withdraw",
    "完成撤展": "withdraw",
    "撤展": "withdraw",
    "替补布展": "install",
    "布展替补": "install",
    "办理布展": "install",
    "安装替补": "install",
    "占用展位": "install",
    "布展": "install",
    "核对保单": "verify",
    "核对保险": "verify",
    "核验保单": "verify",
    "办理保险覆盖": "cover",
    "保险覆盖": "cover",
    "确认覆盖": "cover",
    "办理覆盖": "cover",
    "取消明细": "cancel_line",
}

_OUT_REF_KEYS = (
    "outgoing_item_id", "outgoing_id", "outgoing_ref", "outgoing_code",
    "被换出id", "被换出编号", "被换出展品id", "原展品id", "outgoing", "被换出", "原展品",
)
_REP_REF_KEYS = (
    "replacement_item_id", "replacement_id", "replacement_ref", "replacement_code",
    "替补item_id", "替补id", "替补实物id", "替补编号", "incoming_item_id", "incoming_id",
    "replacement", "incoming", "替补实物", "替补",
)
_PAIR_LIST_KEYS = ("selections", "items", "lines", "调换明细", "调换项", "pairs", "替换项", "明细")


def parse_date(value: Any) -> date | None:
    """宽容解析 YYYY-MM-DD / 带时间的日期字符串。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text[:19]).date()
    except ValueError:
        return None


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def today_text() -> str:
    return date.today().isoformat()


# ---------------------------------------------------------------------------
# 示例场景：展览 1 已选甲、乙、丙；丁、戊作为替补实物到位。
# 乙已实际布展且未撤展；丁保险已生效且已送达布展领取处。
# ---------------------------------------------------------------------------

SEED_ITEMS: list[dict[str, Any]] = [
    {
        "id": 1, "exhibition_id": 1,
        "展品代号": "甲", "展品编号": "EX-0001",
        "展品名称": "甲本《大般若波罗蜜多经》卷第一百三十四（南宋绍兴二年刻本）",
        "古籍编号": "BK-0001", "角色": ROLE_ON_SHOW,
        "展位编号": "特展A区-01", "展位说明": "千年丹青精品展 A 区 01 号展柜",
        "布展状态": ITEM_INSTALLED, "入展时间": "2026-09-28", "经办人": "陈策展",
        "保管人": "布展组 周岚", "暂存位置": "",
        "原存放位置": "善本书库 K001-A-3-2",
        "实物去向": "特展A区-01 展柜陈列中（甲本未参与本次调换）",
        "入展事实": {
            "事实类型": "已办理入展", "展览id": 1,
            "展览主题": "千年丹青——馆藏宋元刻本精品展",
            "展位编号": "特展A区-01", "入展时间": "2026-09-28 09:30",
            "经办人": "陈策展", "备注": "原入展事实永久保留，后续调换不得覆盖",
        },
        "撤展交接": None,
        "history": [
            {"time": "2026-09-20 14:00", "event": "选入展览清单", "operator": "陈策展",
             "detail": "甲本入选千年丹青展览，展品清单第 1 册"},
            {"time": "2026-09-28 09:30", "event": "办理入展", "operator": "陈策展",
             "detail": "登记原入展事实，分配展位特展A区-01"},
            {"time": "2026-09-29 10:00", "event": "实际布展", "operator": "周岚",
             "detail": "甲本上柜，布展完成"},
        ],
    },
    {
        "id": 2, "exhibition_id": 1,
        "展品代号": "乙", "展品编号": "EX-0002",
        "展品名称": "乙本《资治通鉴纲目》卷十五（明嘉靖三十八年杨氏归仁斋刻本）",
        "古籍编号": "BK-0002", "角色": ROLE_ON_SHOW,
        "展位编号": "特展A区-02", "展位说明": "千年丹青精品展 A 区 02 号展柜",
        "布展状态": ITEM_INSTALLED, "入展时间": "2026-09-28", "经办人": "陈策展",
        "保管人": "布展组 周岚", "暂存位置": "",
        "原存放位置": "善本书库 K001-A-3-1",
        "实物去向": "特展A区-02 展柜陈列中（已实际布展，尚未撤展）",
        "入展事实": {
            "事实类型": "已办理入展", "展览id": 1,
            "展览主题": "千年丹青——馆藏宋元刻本精品展",
            "展位编号": "特展A区-02", "入展时间": "2026-09-28 09:35",
            "经办人": "陈策展", "备注": "乙本已办理入展并实际布展，调换前必须保留该事实",
        },
        "撤展交接": None,
        "history": [
            {"time": "2026-09-20 14:05", "event": "选入展览清单", "operator": "陈策展",
             "detail": "乙本入选展览，展品清单第 2 册"},
            {"time": "2026-09-28 09:35", "event": "办理入展", "operator": "陈策展",
             "detail": "登记原入展事实，分配展位特展A区-02"},
            {"time": "2026-09-29 10:10", "event": "实际布展", "operator": "周岚",
             "detail": "乙本上柜，布展完成；至今未办理撤展交接"},
        ],
    },
    {
        "id": 3, "exhibition_id": 1,
        "展品代号": "丙", "展品编号": "EX-0003",
        "展品名称": "丙本《杜工部集》卷三·秋兴八首（清康熙四十五年扬州诗局刻本）",
        "古籍编号": "BK-0003", "角色": ROLE_ON_SHOW,
        "展位编号": "特展A区-03", "展位说明": "千年丹青精品展 A 区 03 号展柜（已预留，尚未上柜）",
        "布展状态": ITEM_SELECTED, "入展时间": "2026-09-20", "经办人": "陈策展",
        "保管人": "陈策展", "暂存位置": "展览筹备暂存架",
        "原存放位置": "修复工作室 待修架",
        "实物去向": "展览筹备暂存架（已选入清单，尚未实际布展、不占用展位）",
        "入展事实": {
            "事实类型": "已选入展览清单", "展览id": 1,
            "展览主题": "千年丹青——馆藏宋元刻本精品展",
            "展位编号": "特展A区-03（预留）", "入展时间": "2026-09-20 14:10",
            "经办人": "陈策展", "备注": "仅完成选册，未实际布展，无展位占用冲突",
        },
        "撤展交接": None,
        "history": [
            {"time": "2026-09-20 14:10", "event": "选入展览清单", "operator": "陈策展",
             "detail": "丙本入选展览，展品清单第 3 册；因修复收尾尚未上柜"},
        ],
    },
    {
        "id": 4, "exhibition_id": 1,
        "展品代号": "丁", "展品编号": "EX-0004",
        "展品名称": "丁本《春秋经传集解》卷二十（南宋刻本，替补实物）",
        "古籍编号": "BK-0005", "角色": ROLE_REPLACEMENT,
        "展位编号": "", "展位说明": "拟替补乙本，占用特展A区-02（须先完成乙本撤展交接）",
        "布展状态": REP_ARRIVED, "到达时间": "2026-12-06 09:10", "经办人": "运送组",
        "保管人": "", "暂存位置": "布展领取处（待签收）",
        "原存放位置": "善本书库 K001-A-4-1",
        "实物去向": "已送达布展领取处，等待策展方实际接收（尚未暂存签收、无人保管）",
        "入展事实": None,
        "撤展交接": None,
        "history": [
            {"time": "2026-12-06 09:10", "event": "送达布展领取处", "operator": "运送组 吴师傅",
             "detail": "丁本随调换物资送达布展领取处；其本人保险单 POL-2026-DING-05 已生效"},
        ],
    },
    {
        "id": 5, "exhibition_id": 1,
        "展品代号": "戊", "展品编号": "EX-0005",
        "展品名称": "戊本《乐府诗集》卷六十二（明汲古阁刻本，替补实物）",
        "古籍编号": "BK-0006", "角色": ROLE_REPLACEMENT,
        "展位编号": "", "展位说明": "拟替补丙本，占用特展A区-03",
        "布展状态": REP_ARRIVED, "到达时间": "2026-12-06 08:40", "经办人": "运送组",
        "保管人": "", "暂存位置": "布展领取处（待签收）",
        "原存放位置": "普通古籍库 K002-B-2-3",
        "实物去向": "已送达布展领取处，等待策展方实际接收",
        "入展事实": None,
        "撤展交接": None,
        "history": [
            {"time": "2026-12-06 08:40", "event": "送达布展领取处", "operator": "运送组 吴师傅",
             "detail": "戊本送达布展领取处；其本人保险单 POL-2026-WU-06 已确认并覆盖至 2027-01-31"},
        ],
    },
]


class ExhibitSwapService:
    """展品清单与批量调换核对单领域服务。"""

    def __init__(self) -> None:
        self._init_tables()
        self._seed_items()

    # ------------------------------------------------------------------
    # 存储基础
    # ------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        return store.connect()

    def _init_tables(self) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                f"""CREATE TABLE IF NOT EXISTS {TABLE_ITEMS} (
                    id INTEGER PRIMARY KEY,
                    exhibition_id INTEGER NOT NULL,
                    code TEXT NOT NULL,
                    role TEXT NOT NULL,
                    data TEXT NOT NULL,
                    UNIQUE(exhibition_id, code)
                )"""
            )
            db.execute(
                f"""CREATE TABLE IF NOT EXISTS {TABLE_ORDERS} (
                    id INTEGER PRIMARY KEY,
                    order_no TEXT UNIQUE,
                    exhibition_id INTEGER NOT NULL,
                    data TEXT NOT NULL
                )"""
            )

    def _seed_items(self) -> None:
        with closing(self._connect()) as db, db:
            count = db.execute(f"SELECT COUNT(*) FROM {TABLE_ITEMS}").fetchone()[0]
            if count:
                return
            for item in SEED_ITEMS:
                db.execute(
                    f"INSERT INTO {TABLE_ITEMS} (id, exhibition_id, code, role, data) "
                    f"VALUES (?, ?, ?, ?, ?)",
                    (
                        item["id"], item["exhibition_id"], item["展品代号"],
                        item["角色"], json.dumps(item, ensure_ascii=False),
                    ),
                )

    # ---- 展品清单 ----

    def list_items(self, exhibition_id: int | None = None) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            if exhibition_id is None:
                rows = db.execute(
                    f"SELECT data FROM {TABLE_ITEMS} ORDER BY id"
                ).fetchall()
            else:
                rows = db.execute(
                    f"SELECT data FROM {TABLE_ITEMS} WHERE exhibition_id=? ORDER BY id",
                    (exhibition_id,),
                ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def get_item(self, item_id: int) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                f"SELECT data FROM {TABLE_ITEMS} WHERE id=?", (item_id,)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def save_item(self, item: dict[str, Any]) -> None:
        code = str(item.get("展品代号") or item.get("展品编号") or item.get("id"))
        with closing(self._connect()) as db, db:
            db.execute(
                f"""INSERT INTO {TABLE_ITEMS} (id, exhibition_id, code, role, data)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        exhibition_id=excluded.exhibition_id,
                        code=excluded.code, role=excluded.role, data=excluded.data""",
                (
                    item["id"], item["exhibition_id"], code,
                    str(item.get("角色", "")), json.dumps(item, ensure_ascii=False),
                ),
            )

    def create_item(
        self, exhibition_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """登记一件逐件展品（在展展品或替补实物），供测试/策展人补录。"""
        code = str(values.get("展品代号") or values.get("code") or "").strip()
        name = str(values.get("展品名称") or values.get("名称") or "").strip()
        book_code = str(values.get("古籍编号") or "").strip()
        missing = [
            label for label, value in (
                ("展品代号", code), ("展品名称", name), ("古籍编号", book_code),
            ) if not value
        ]
        if missing:
            return None, missing
        if any(str(item.get("展品代号")) == code for item in self.list_items(exhibition_id)):
            return None, [f"展品代号「{code}」在展览 {exhibition_id} 的清单中已存在"]
        role = str(values.get("角色") or ROLE_ON_SHOW).strip()
        if role not in (ROLE_ON_SHOW, ROLE_REPLACEMENT):
            return None, [f"角色只能是「{ROLE_ON_SHOW}」或「{ROLE_REPLACEMENT}」"]
        next_id = max((item["id"] for item in self.list_items()), default=0) + 1
        default_state = ITEM_SELECTED if role == ROLE_ON_SHOW else REP_REGISTERED
        item: dict[str, Any] = {
            "id": next_id,
            "exhibition_id": exhibition_id,
            "展品代号": code,
            "展品编号": str(values.get("展品编号") or f"EX-{next_id:04d}"),
            "展品名称": name,
            "古籍编号": book_code,
            "角色": role,
            "展位编号": str(values.get("展位编号") or ""),
            "展位说明": str(values.get("展位说明") or ""),
            "布展状态": str(values.get("布展状态") or default_state),
            "入展时间": str(values.get("入展时间") or today_text()),
            "经办人": str(values.get("经办人") or values.get("登记员") or ""),
            "保管人": str(values.get("保管人") or ""),
            "暂存位置": str(values.get("暂存位置") or ""),
            "原存放位置": str(values.get("原存放位置") or ""),
            "实物去向": str(values.get("实物去向") or ""),
            "入展事实": values.get("入展事实"),
            "撤展交接": None,
            "history": [
                {"time": now_text(), "event": "登记展品", "operator": str(values.get("经办人") or ""),
                 "detail": f"登记{role}「{code}」（{book_code}）"}
            ],
        }
        self.save_item(item)
        return item, []

    # ---- 调换核对单 ----

    def list_orders(self, exhibition_id: int | None = None) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            if exhibition_id is None:
                rows = db.execute(
                    f"SELECT data FROM {TABLE_ORDERS} ORDER BY id"
                ).fetchall()
            else:
                rows = db.execute(
                    f"SELECT data FROM {TABLE_ORDERS} WHERE exhibition_id=? ORDER BY id",
                    (exhibition_id,),
                ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def get_order(self, order_ref: Any) -> dict[str, Any] | None:
        if order_ref is None:
            return None
        text = str(order_ref).strip()
        orders = self.list_orders()
        if text.isdigit():
            hit = next((order for order in orders if order["id"] == int(text)), None)
            if hit:
                return hit
        return next((order for order in orders if order.get("order_no") == text), None)

    def save_order(self, order: dict[str, Any]) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                f"""INSERT INTO {TABLE_ORDERS} (id, order_no, exhibition_id, data)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        order_no=excluded.order_no,
                        exhibition_id=excluded.exhibition_id, data=excluded.data""",
                (
                    order["id"], order["order_no"], order["exhibition_id"],
                    json.dumps(order, ensure_ascii=False),
                ),
            )

    def get_exhibition(self, exhibition_id: int) -> dict[str, Any] | None:
        return store.find("exhibit", int(exhibition_id))

    # ------------------------------------------------------------------
    # 引用解析与入参兼容
    # ------------------------------------------------------------------

    @staticmethod
    def _pick(raw: dict[str, Any], keys: tuple[str, ...]) -> Any:
        for key in keys:
            if key in raw and raw[key] not in (None, "", []):
                return raw[key]
        return None

    def _extract_selections(self, payload: dict[str, Any]) -> list[tuple[Any, Any, dict[str, Any]]]:
        raw_pairs: Any = None
        for key in _PAIR_LIST_KEYS:
            if key in payload and payload[key]:
                raw_pairs = payload[key]
                break
        if raw_pairs is None:
            if any(key in payload for key in _OUT_REF_KEYS):
                raw_pairs = [payload]
            else:
                return []
        selections: list[tuple[Any, Any, dict[str, Any]]] = []
        for pair in raw_pairs:
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                selections.append((pair[0], pair[1], {}))
                continue
            if not isinstance(pair, dict):
                continue
            out_ref = self._pick(pair, _OUT_REF_KEYS)
            rep_ref = self._pick(pair, _REP_REF_KEYS)
            selections.append((out_ref, rep_ref, pair))
        return selections

    def resolve_item(self, ref: Any, exhibition_id: int | None) -> dict[str, Any] | None:
        if ref is None:
            return None
        if isinstance(ref, dict):
            ref = ref.get("id") or ref.get("展品代号") or ref.get("古籍编号") or ref.get("code")
        if ref is None:
            return None
        if isinstance(ref, int) or str(ref).strip().isdigit():
            item = self.get_item(int(ref))
            if item is not None and (
                exhibition_id is None or item.get("exhibition_id") == exhibition_id
            ):
                return item
        key = str(ref).strip()
        rows = self.list_items(exhibition_id) if exhibition_id is not None else self.list_items()
        for field in ("展品代号", "展品编号", "古籍编号", "code"):
            hit = next((row for row in rows if str(row.get(field, "")).strip() == key), None)
            if hit is not None:
                return hit
        return next((row for row in rows if key in str(row.get("展品名称", ""))), None)

    @staticmethod
    def _find_line(order: dict[str, Any], line_ref: Any) -> dict[str, Any] | None:
        text = str(line_ref).strip()
        for line in order.get("lines", []):
            if text == str(line.get("line_uid")) or text == str(line.get("id")):
                return line
        if text.isdigit():
            no = int(text)
            return next(
                (line for line in order["lines"] if line.get("line_no") == no or line.get("id") == no),
                None,
            )
        # 兼容 L1 / L01 / l1 这类“第 N 册”简写
        short = text[1:] if text[:1].upper() == "L" else text
        if short.isdigit():
            no = int(short)
            return next((line for line in order["lines"] if line.get("line_no") == no), None)
        return next((line for line in order["lines"] if line.get("line_uid") == text), None)

    # ------------------------------------------------------------------
    # 保单核对
    # ------------------------------------------------------------------

    def _policies_for(self, book_code: str) -> list[dict[str, Any]]:
        code = str(book_code or "").strip()
        policies: list[dict[str, Any]] = []
        for row in store.rows("insurance"):
            if str(row.get("古籍编号") or "").strip() != code:
                continue
            start = parse_date(row.get("起保日期"))
            end = parse_date(row.get("到期日期"))
            policies.append({
                "insurance_id": row.get("id"),
                "保单编号": row.get("保单编号") or f"INS-{row.get('id')}",
                "保险公司": row.get("保险公司"),
                "保额": row.get("保额"),
                "起保日期": row.get("起保日期"),
                "到期日期": row.get("到期日期"),
                "status": row.get("status"),
                "业务类型": row.get("业务类型", "展览保险"),
                "confirmed": row.get("status") == "已确认",
                "effective": start is None or start <= date.today(),
                "end_date": end.isoformat() if end else None,
            })
        return policies

    def evaluate_insurance(
        self, replacement: dict[str, Any], as_of: date, end_date: date | None
    ) -> dict[str, Any]:
        """核对替补实物本人名下、已确认且覆盖 ``[as_of, end_date]`` 的保单。"""
        code = str(replacement.get("古籍编号") or "").strip()
        policies: list[dict[str, Any]] = []
        for policy in self._policies_for(code):
            start = parse_date(policy.get("起保日期"))
            end = parse_date(policy.get("到期日期"))
            policy["effective_at"] = start is None or start <= as_of
            policy["covers_end"] = end_date is None or end is None or end >= end_date
            policies.append(policy)
        remaining_days = (end_date - as_of).days if end_date is not None else None
        ok_policy = next(
            (p for p in policies if p["confirmed"] and p["effective_at"] and p["covers_end"]),
            None,
        )
        label = f"替补{replacement.get('展品代号', '')}"
        end_text = end_date.isoformat() if end_date else "展览结束日"
        if ok_policy is not None:
            reason = (
                f"{label}自有保单 {ok_policy['保单编号']}（{ok_policy['保险公司']}，"
                f"{ok_policy['起保日期']} 至 {ok_policy['到期日期']}）已确认生效，"
                f"覆盖余下展期至 {end_text}（自 {as_of.isoformat()} 起约 {remaining_days} 天）"
            )
            return {
                "ok": True, "reason": reason, "policy": ok_policy, "policies": policies,
                "as_of": as_of.isoformat(), "remaining_end": end_date.isoformat() if end_date else None,
                "remaining_days": remaining_days,
            }
        if not policies:
            reason = (
                f"{label}（{code}）名下没有已确认保险单；保险按古籍编号逐册登记，"
                f"被换出展品的保单属于原册，不能直接挪给替补册"
            )
        else:
            policy = policies[0]
            if not policy["confirmed"]:
                reason = (
                    f"{label}的保单 {policy['保单编号']} 当前状态为「{policy['status']}」，"
                    f"尚未确认，不能作为调换覆盖依据"
                )
            elif not policy["effective_at"]:
                reason = (
                    f"{label}的保单 {policy['保单编号']} 起保日期 {policy['起保日期']} "
                    f"晚于调换日期 {as_of.isoformat()}，保险在调换时尚未生效"
                )
            else:
                reason = (
                    f"{label}的保单 {policy['保单编号']} 到期日期 {policy['到期日期']} "
                    f"早于展览结束日期 {end_text}，未覆盖余下展期"
                )
        return {
            "ok": False, "reason": reason, "policy": None, "policies": policies,
            "as_of": as_of.isoformat(), "remaining_end": end_date.isoformat() if end_date else None,
            "remaining_days": remaining_days,
        }

    # ------------------------------------------------------------------
    # 核对单视图（逐条核对保单 / 展位 / 去向）
    # ------------------------------------------------------------------

    @staticmethod
    def _derive_line_status(
        line: dict[str, Any], out: dict[str, Any] | None, rep: dict[str, Any] | None,
        insurance_ok: bool,
    ) -> str:
        if line.get("status") == LINE_CANCELLED:
            return LINE_CANCELLED
        if line.get("status") == LINE_DONE or (rep is not None and rep.get("布展状态") == REP_INSTALLED):
            return LINE_DONE
        out_state = (out or {}).get("布展状态", "")
        booth_occupied = out_state == ITEM_INSTALLED and not (out or {}).get("撤展交接")
        rep_state = (rep or {}).get("布展状态", "")
        received = rep_state in (REP_STORED, REP_INSTALLED)
        if booth_occupied or not insurance_ok:
            return LINE_BLOCKED
        if not received:
            return LINE_WAIT_RECEIVE
        return LINE_READY_INSTALL

    def line_view(self, order: dict[str, Any], line: dict[str, Any]) -> dict[str, Any]:
        out = self.get_item(line["outgoing_item_id"])
        rep = self.get_item(line["replacement_item_id"])
        exhibition = self.get_exhibition(order["exhibition_id"]) or {}
        end_date = parse_date(exhibition.get("结束日期"))
        as_of = parse_date(order.get("申请日期")) or date.today()
        insurance = self.evaluate_insurance(rep or {}, as_of, end_date) if rep else {
            "ok": False, "reason": "替补实物档案缺失", "policies": [],
        }
        outgoing_insurance = self._policies_for((out or {}).get("古籍编号", ""))
        booth = line.get("booth") or (out or {}).get("展位编号", "")
        blockers: list[dict[str, str]] = []

        out_state = (out or {}).get("布展状态", "")
        if out_state == ITEM_INSTALLED and not (out or {}).get("撤展交接"):
            blockers.append({
                "code": "BOOTH_OCCUPIED", "level": "block",
                "message": (
                    f"被换出展品{out.get('展品代号')}已实际布展于展位「{booth}」且尚未完成撤展交接；"
                    f"已布展实物必须保留原入展事实，只有完成实际撤展交接后，"
                    f"替补{rep.get('展品代号') if rep else ''}才能占用同一展位"
                ),
            })
        rep_state = (rep or {}).get("布展状态", "")
        if rep_state in (REP_REGISTERED, REP_ARRIVED):
            where = "已送达布展领取处" if rep_state == REP_ARRIVED else "尚在候选在册状态"
            blockers.append({
                "code": "REP_NOT_RECEIVED", "level": "block",
                "message": (
                    f"替补{rep.get('展品代号') if rep else ''}当前实物状态为「{rep_state}」（{where}），"
                    f"仍待实际接收；需先办理接收暂存并明确保管人"
                ),
            })
        if not insurance["ok"]:
            blockers.append({"code": "INSURANCE_NOT_COVERED", "level": "block",
                             "message": insurance["reason"]})

        status = self._derive_line_status(line, out, rep, bool(insurance["ok"]))
        next_actions = self._next_actions(status)
        return {
            **line,
            "status": status,
            "blockers": blockers,
            "booth": booth,
            "outgoing": out,
            "replacement": rep,
            "outgoing_insurance": outgoing_insurance,
            "insurance_check": insurance,
            "coverage": line.get("coverage"),
            "next_actions": next_actions,
        }

    @staticmethod
    def _next_actions(status: str) -> list[str]:
        if status == LINE_DONE:
            return []
        if status == LINE_CANCELLED:
            return []
        actions = ["核对保单"]
        if status in (LINE_BLOCKED, LINE_WAIT_RECEIVE, LINE_READY_INSTALL):
            actions.append("接收暂存")
        if status in (LINE_BLOCKED, LINE_READY_INSTALL):
            actions.append("撤展交接")
        if status == LINE_READY_INSTALL:
            actions.extend(["办理保险覆盖", "替补布展"])
        elif status == LINE_BLOCKED:
            actions.append("办理保险覆盖")
        return actions

    def order_view(self, order: dict[str, Any]) -> dict[str, Any]:
        lines = [self.line_view(order, line) for line in order.get("lines", [])]
        statuses = [line["status"] for line in lines]
        if order.get("cancelled"):
            if any(status == LINE_DONE for status in statuses):
                order_status = "部分完成·已中止"
            elif all(status == LINE_CANCELLED for status in statuses):
                order_status = "已取消"
            else:
                order_status = "已取消"
        elif all(status == LINE_DONE for status in statuses):
            order_status = "已完成"
        elif any(status == LINE_DONE for status in statuses):
            order_status = "部分完成"
        else:
            order_status = "办理中"
        summary = {
            "total": len(lines),
            "done": sum(1 for s in statuses if s == LINE_DONE),
            "blocked": sum(1 for s in statuses if s == LINE_BLOCKED),
            "waiting_receive": sum(1 for s in statuses if s == LINE_WAIT_RECEIVE),
            "ready_install": sum(1 for s in statuses if s == LINE_READY_INSTALL),
            "cancelled": sum(1 for s in statuses if s == LINE_CANCELLED),
        }
        return {**order, "status": order_status, "lines": lines, "summary": summary}

    def _sync_statuses(self, order: dict[str, Any]) -> None:
        """按最新实物/保单状态回写明细存储状态。"""
        exhibition = self.get_exhibition(order["exhibition_id"]) or {}
        end_date = parse_date(exhibition.get("结束日期"))
        as_of = parse_date(order.get("申请日期")) or date.today()
        for line in order.get("lines", []):
            out = self.get_item(line["outgoing_item_id"])
            rep = self.get_item(line["replacement_item_id"])
            insurance_ok = True
            if rep is not None:
                insurance_ok = self.evaluate_insurance(rep, as_of, end_date)["ok"] or bool(line.get("coverage"))
            line["status"] = self._derive_line_status(line, out, rep, insurance_ok)

    def _sync_and_save(self, order: dict[str, Any]) -> dict[str, Any]:
        self._sync_statuses(order)
        self.save_order(order)
        return self.order_view(order)

    @staticmethod
    def _add_event(line: dict[str, Any], event: str, operator: str, detail: str) -> None:
        line.setdefault("events", []).append(
            {"time": now_text(), "event": event, "operator": operator, "detail": detail}
        )

    # ------------------------------------------------------------------
    # 建单 / 恢复 / 取消
    # ------------------------------------------------------------------

    def create_order(
        self, exhibition_id: int, payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, bool]:
        """整组提交：一次请求生成一张核对单（幂等恢复原单）。"""
        exhibition = self.get_exhibition(exhibition_id)
        if exhibition is None:
            return None, f"展览活动 {exhibition_id} 不存在，请先在展览策划中登记展览活动", False

        selections = self._extract_selections(payload)
        if not selections:
            return None, "请多选要替换的展品，并为每件被换出展品指定替补实物后，一次提交整组调换", False

        resolved: list[tuple[dict[str, Any], dict[str, Any]]] = []
        pair_keys: set[tuple[int, int]] = set()
        for index, (out_ref, rep_ref, _raw) in enumerate(selections, start=1):
            out = self.resolve_item(out_ref, exhibition_id)
            rep = self.resolve_item(rep_ref, exhibition_id)
            if out is None:
                return None, (
                    f"第 {index} 组：被换出展品「{out_ref}」不在展览"
                    f"「{exhibition.get('展览主题', exhibition_id)}」的逐件展品清单中"
                ), False
            if rep is None:
                return None, f"第 {index} 组：替补实物「{rep_ref}」未在替补实物登记中找到", False
            if out["id"] == rep["id"]:
                return None, f"第 {index} 组：被换出展品与替补实物不能是同一册（{out.get('展品代号')}）", False
            if out.get("角色") != ROLE_ON_SHOW:
                return None, f"第 {index} 组：{out.get('展品代号')}是替补实物，不能作为被换出展品", False
            if rep.get("角色") != ROLE_REPLACEMENT:
                return None, f"第 {index} 组：{rep.get('展品代号')}不是登记在册的替补实物", False
            pair_key = (out["id"], rep["id"])
            if pair_key in pair_keys:
                return None, f"第 {index} 组：调换组合 {out.get('展品代号')}→{rep.get('展品代号')} 在本次提交中重复", False
            pair_keys.add(pair_key)
            resolved.append((out, rep))

        wanted_pairs = frozenset((out["id"], rep["id"]) for out, rep in resolved)

        # 恢复原请求：同一整组已存在未取消的核对单时幂等返回，不重复产生调换单。
        for existing in self.list_orders(exhibition_id):
            if existing.get("cancelled"):
                continue
            existing_pairs = frozenset(
                (line["outgoing_item_id"], line["replacement_item_id"])
                for line in existing["lines"]
                if line.get("status") != LINE_CANCELLED
            )
            if existing_pairs == wanted_pairs and all(
                line.get("status") != LINE_CANCELLED for line in existing["lines"]
            ):
                view = self.order_view(existing)
                return view, (
                    f"原请求已生成展品调换核对单 {existing['order_no']}，"
                    f"恢复原请求继续逐条核对，未重复产生调换单"
                ), True

        # 与其他在途核对单的册级互斥（同一册不能同时挂两个调换）。
        for out, rep in resolved:
            for existing in self.list_orders(exhibition_id):
                if existing.get("cancelled"):
                    continue
                for line in existing["lines"]:
                    if line.get("status") == LINE_CANCELLED:
                        continue
                    if line["outgoing_item_id"] == out["id"]:
                        return None, (
                            f"展品{out.get('展品代号')}已在核对单 {existing['order_no']} 中申请调换，"
                            f"请勿重复提交；可恢复原单继续办理，未选的其他展品不受影响"
                        ), False
                    if line["replacement_item_id"] == rep["id"]:
                        return None, (
                            f"替补实物{rep.get('展品代号')}已被核对单 {existing['order_no']} 关联，"
                            f"不能重复用于其他调换"
                        ), False

        order_id = max((order["id"] for order in self.list_orders()), default=0) + 1
        order_no = f"THD-{date.today().strftime('%Y%m%d')}-{order_id:04d}"
        curator = str(
            payload.get("策展人") or payload.get("curator") or exhibition.get("策展人") or "陈策展"
        ).strip()
        order: dict[str, Any] = {
            "id": order_id,
            "order_no": order_no,
            "exhibition_id": exhibition_id,
            "exhibition_title": exhibition.get("展览主题", ""),
            "status": LINE_CREATED,
            "cancelled": False,
            "申请日期": today_text(),
            "created_at": now_text(),
            "curator": curator,
            "remark": str(payload.get("remark") or payload.get("备注") or ""),
            "resume_count": 0,
            "lines": [],
        }
        for index, (out, rep) in enumerate(resolved, start=1):
            line = {
                "line_uid": f"{order_no}-L{index:02d}",
                "line_no": index,
                "outgoing_item_id": out["id"],
                "replacement_item_id": rep["id"],
                "outgoing_code": out.get("展品代号"),
                "replacement_code": rep.get("展品代号"),
                "booth": out.get("展位编号", ""),
                "status": LINE_CREATED,
                "coverage": None,
                "events": [
                    {
                        "time": now_text(), "event": "生成核对单明细", "operator": curator,
                        "detail": (
                            f"按被换出{out.get('展品代号')}（{out.get('古籍编号')}）与替补实物"
                            f"{rep.get('展品代号')}（{rep.get('古籍编号')}）建立核对行"
                        ),
                    }
                ],
            }
            order["lines"].append(line)
        self.save_order(order)
        view = self.order_view(order)
        blocked = view["summary"]["blocked"]
        message = (
            f"已按整组 {len(order['lines'])} 册一次提交并生成核对单 {order_no}，"
            f"请在清单中逐条核对各自保单与实际展位"
        )
        if blocked:
            message += f"；其中 {blocked} 册存在冲突/待办，可分册办理"
        return view, message, False

    def resume_order(self, order_ref: Any) -> tuple[dict[str, Any] | None, str]:
        order = self.get_order(order_ref)
        if order is None:
            return None, f"展品调换核对单 {order_ref} 不存在"
        order["resume_count"] = int(order.get("resume_count", 0)) + 1
        order["last_resumed_at"] = now_text()
        self.save_order(order)
        return self.order_view(order), (
            f"已恢复原展品调换核对单 {order['order_no']}（第 {order['resume_count']} 次打开），"
            f"未重复产生调换单，未改动其他未选展品"
        )

    def cancel_order(
        self, order_ref: Any, payload: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        payload = payload or {}
        order = self.get_order(order_ref)
        if order is None:
            return None, f"展品调换核对单 {order_ref} 不存在"
        self._sync_statuses(order)
        if order.get("cancelled"):
            return self.order_view(order), f"核对单 {order['order_no']} 已取消，无需重复操作"
        operator = str(
            payload.get("operator") or payload.get("策展人") or order.get("curator") or "策展人"
        ).strip()
        reason = str(payload.get("reason") or payload.get("remark") or payload.get("备注") or "")
        cancelled_lines = 0
        preserved = 0
        for line in order["lines"]:
            if line.get("status") == LINE_DONE:
                preserved += 1
                continue
            line["status"] = LINE_CANCELLED
            cancelled_lines += 1
            self._add_event(
                line, "取消明细", operator,
                f"整单取消，本明细终止（已办理结果不受影响）{('；原因：' + reason) if reason else ''}",
            )
        order["cancelled"] = True
        order["cancelled_at"] = now_text()
        order["cancel_operator"] = operator
        order["cancel_reason"] = reason
        self.save_order(order)
        message = (
            f"核对单 {order['order_no']} 已取消：终止 {cancelled_lines} 条未办结明细；"
            f"已办结的 {preserved} 册结果与实物去向保留；本单未选择的展品（如甲本）"
            f"仍在展览清单中，不受取消影响"
        )
        return self.order_view(order), message

    # ------------------------------------------------------------------
    # 分册动作
    # ------------------------------------------------------------------

    def line_action(
        self, order_ref: Any, line_ref: Any, action: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str, bool]:
        order = self.get_order(order_ref)
        if order is None:
            return None, None, f"展品调换核对单 {order_ref} 不存在", False
        line = self._find_line(order, line_ref)
        if line is None:
            return self.order_view(order), None, f"核对单 {order['order_no']} 中找不到明细「{line_ref}」", False
        kind = ACTION_ALIASES.get(str(action or "").strip())
        if kind is None:
            return self.order_view(order), self.line_view(order, line), (
                f"动作「{action}」不属于展品调换明细可执行范围"
            ), False
        if order.get("cancelled") and kind not in ("verify",):
            return self.order_view(order), self.line_view(order, line), (
                f"核对单 {order['order_no']} 已取消，不能再办理明细；可恢复或新建核对单"
            ), False
        handler = getattr(self, f"_act_{kind}")
        return handler(order, line, payload or {})

    @staticmethod
    def _first(payload: dict[str, Any], keys: tuple[str, ...], default: str = "") -> str:
        for key in keys:
            value = payload.get(key)
            if value not in (None, "", []):
                return str(value).strip()
        return default

    def _act_receive(
        self, order: dict[str, Any], line: dict[str, Any], payload: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], str, bool]:
        rep = self.get_item(line["replacement_item_id"])
        if rep is None:
            return self.order_view(order), self.line_view(order, line), "替补实物档案缺失", False
        if rep.get("布展状态") == REP_INSTALLED:
            return self.order_view(order), self.line_view(order, line), (
                f"替补{rep.get('展品代号')}已布展，无需再办理接收"
            ), True
        custodian = self._first(
            payload,
            ("保管人", "保管人姓名", "签收人", "接收人", "custodian", "operator", "经办人", "策展人"),
            "布展领取处值班员",
        )
        location = self._first(
            payload, ("暂存位置", "存放位置", "保管地点", "location"), "布展领取处暂存区"
        )
        ts = now_text()
        rep["布展状态"] = REP_STORED
        rep["保管人"] = custodian
        rep["暂存位置"] = location
        rep["接收时间"] = ts
        rep["实物去向"] = (
            f"已接收暂存于{location}，保管人{custodian}（{ts}）；"
            f"暂存签收仅代表实物接收，不等于已布展"
        )
        rep.setdefault("history", []).append({
            "time": ts, "event": "替补实物接收暂存", "operator": custodian,
            "detail": (
                f"{rep.get('展品代号')}本在布展领取处，签收后暂存于{location}，"
                f"由{custodian}保管；暂存签收不能算布展"
            ),
        })
        self.save_item(rep)
        self._add_event(
            line, "接收暂存", custodian,
            f"替补{rep.get('展品代号')}已实际接收并暂存于{location}，保管人：{custodian}",
        )
        view = self._sync_and_save(order)
        line_view = next(item for item in view["lines"] if item["line_uid"] == line["line_uid"])
        return view, line_view, (
            f"替补{rep.get('展品代号')}已接收暂存，保管人「{custodian}」、位置「{location}」；"
            f"该状态不视为布展，仍需在展位腾空后办理替补布展"
        ), True

    def _act_withdraw(
        self, order: dict[str, Any], line: dict[str, Any], payload: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], str, bool]:
        out = self.get_item(line["outgoing_item_id"])
        if out is None:
            return self.order_view(order), self.line_view(order, line), "被换出展品档案缺失", False
        if out.get("撤展交接") or out.get("布展状态") == ITEM_WITHDRAWN:
            view = self.order_view(order)
            line_view = next(item for item in view["lines"] if item["line_uid"] == line["line_uid"])
            return view, line_view, (
                f"被换出展品{out.get('展品代号')}已完成撤展交接"
                f"（接收人：{(out.get('撤展交接') or {}).get('接收人')}），请勿重复办理"
            ), True
        receiver = self._first(
            payload,
            ("交接接收人", "接收人", "交接人", "handover_to", "保管人", "operator"),
            "库房管理员张建",
        )
        destination = self._first(
            payload,
            ("实物去向", "去向", "交接地点", "存放位置", "destination", "地点"),
            str(out.get("原存放位置") or "馆内古籍库房"),
        )
        remark = self._first(payload, ("备注", "remark", "说明"))
        ts = now_text()
        was_installed = out.get("布展状态") == ITEM_INSTALLED
        out["布展状态"] = ITEM_WITHDRAWN
        out["撤展交接"] = {
            "time": ts, "接收人": receiver, "去向": destination, "备注": remark,
        }
        out["实物去向"] = (
            f"已完成实际撤展交接：{destination}，接收人{receiver}（{ts}）；"
            f"原入展事实（{out.get('入展事实', {}).get('展位编号') if out.get('入展事实') else line.get('booth')}）保留"
        )
        out.setdefault("history", []).append({
            "time": ts, "event": "实际撤展交接", "operator": receiver,
            "detail": (
                f"{out.get('展品代号')}从展位「{line.get('booth')}」撤下并交接至{destination}，"
                f"接收人{receiver}；原入展事实保留不删改"
            ),
        })
        self.save_item(out)
        self._add_event(
            line, "撤展交接", receiver,
            f"被换出{out.get('展品代号')}完成实际撤展交接，去向：{destination}，接收人：{receiver}",
        )
        view = self._sync_and_save(order)
        line_view = next(item for item in view["lines"] if item["line_uid"] == line["line_uid"])
        if was_installed:
            message = (
                f"被换出展品{out.get('展品代号')}已完成实际撤展交接，实物去向明确：{destination}"
                f"（接收人{receiver}）；展位「{line.get('booth')}」现已腾空，"
                f"原入展事实继续保留，替补可在保单与接收齐备后占用该展位"
            )
        else:
            message = (
                f"被换出展品{out.get('展品代号')}本未实际布展（无展位占用），已办理退回交接："
                f"{destination}（接收人{receiver}），其独立调换可继续办理"
            )
        return view, line_view, message, True

    def _act_install(
        self, order: dict[str, Any], line: dict[str, Any], payload: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], str, bool]:
        out = self.get_item(line["outgoing_item_id"])
        rep = self.get_item(line["replacement_item_id"])
        if out is None or rep is None:
            return self.order_view(order), self.line_view(order, line), "展品档案缺失，无法布展", False
        booth = line.get("booth") or out.get("展位编号", "")
        if rep.get("布展状态") == REP_INSTALLED or line.get("status") == LINE_DONE:
            view = self.order_view(order)
            line_view = next(item for item in view["lines"] if item["line_uid"] == line["line_uid"])
            return view, line_view, f"替补{rep.get('展品代号')}已布展于展位「{booth}」，该册调换已完成", True

        exhibition = self.get_exhibition(order["exhibition_id"]) or {}
        end_date = parse_date(exhibition.get("结束日期"))
        as_of = parse_date(order.get("申请日期")) or date.today()
        insurance = self.evaluate_insurance(rep, as_of, end_date)

        # 硬规则 1：被换出已布展的，必须先完成实际撤展交接，展位才可被替补占用。
        if out.get("布展状态") == ITEM_INSTALLED and not out.get("撤展交接"):
            return self.order_view(order), self.line_view(order, line), (
                f"调换冲突未解除：{out.get('展品代号')}已实际布展于展位「{booth}」且尚未撤展；"
                f"已布展实物必须保留原入展事实，只有完成实际撤展交接后，"
                f"替补{rep.get('展品代号')}才能占用同一展位。"
                f"当前替补{rep.get('展品代号')}状态为「{rep.get('布展状态')}」，"
                f"暂存签收也不能算布展"
            ), False
        # 硬规则 2：替补必须已实际接收（暂存签收），送达领取处不算接收。
        if rep.get("布展状态") not in (REP_STORED, REP_INSTALLED):
            return self.order_view(order), self.line_view(order, line), (
                f"替补{rep.get('展品代号')}尚未完成实际接收（当前状态「{rep.get('布展状态')}」）；"
                f"请先办理接收暂存并登记保管人，送达布展领取处不等于已接收"
            ), False
        # 硬规则 3：替补本人保单须确认且覆盖余下展期（或已由保险工作台登记覆盖）。
        if not insurance["ok"] and not line.get("coverage"):
            return self.order_view(order), self.line_view(order, line), insurance["reason"], False

        ts = now_text()
        rep["布展状态"] = REP_INSTALLED
        rep["展位编号"] = booth
        rep["布展时间"] = ts
        rep["实物去向"] = f"已实际布展于展位「{booth}」（{ts}）；由{rep.get('保管人') or '布展组'}完成上柜"
        rep.setdefault("history", []).append({
            "time": ts, "event": "替补布展", "operator": rep.get("保管人") or "布展组",
            "detail": f"替补{rep.get('展品代号')}从暂存区上柜，实际占用展位「{booth}」",
        })
        self.save_item(rep)

        out["布展状态"] = ITEM_SWAPPED
        out["调换结果"] = f"由替补实物{rep.get('展品代号')}（{rep.get('古籍编号')}）替换并占用原展位「{booth}」"
        out["实物去向"] = (
            f"已调出：{(out.get('撤展交接') or {}).get('去向', out.get('实物去向', '已交接退回'))}；"
            f"原入展事实保留"
        )
        out.setdefault("history", []).append({
            "time": ts, "event": "调换调出", "operator": order.get("curator") or "策展人",
            "detail": f"{out.get('展品代号')}完成调换，原展位「{booth}」由{rep.get('展品代号')}占用",
        })
        self.save_item(out)

        line["status"] = LINE_DONE
        line["completed_at"] = ts
        self._add_event(
            line, "替补布展完成", order.get("curator") or "策展人",
            f"替补{rep.get('展品代号')}已布展占用展位「{booth}」，{out.get('展品代号')}去向明确，该册调换办结",
        )
        view = self._sync_and_save(order)
        line_view = next(item for item in view["lines"] if item["line_uid"] == line["line_uid"])
        return view, line_view, (
            f"分册调换完成：{out.get('展品代号')}保留原入展事实且实物去向明确，"
            f"替补{rep.get('展品代号')}已实际布展并占用展位「{booth}」"
        ), True

    def _act_verify(
        self, order: dict[str, Any], line: dict[str, Any], payload: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], str, bool]:
        line["last_verified_at"] = now_text()
        self._add_event(line, "核对保单与展位", order.get("curator") or "策展人", "策展人逐条复核保单、展位与实物去向")
        view = self._sync_and_save(order)
        line_view = next(item for item in view["lines"] if item["line_uid"] == line["line_uid"])
        ins_ok = bool(line_view["insurance_check"]["ok"])
        return view, line_view, (
            f"已核对第 {line.get('line_no')} 册：保单核对{'通过' if ins_ok else '未通过'}；"
            f"展位「{line_view.get('booth')}」、双方实物去向见核对单"
        ), True

    def _act_cover(
        self, order: dict[str, Any], line: dict[str, Any], payload: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], str, bool]:
        _coverage, line_view, message, ok = self.confirm_coverage(order, line, payload)
        view = self.order_view(order)
        refreshed = next(item for item in view["lines"] if item["line_uid"] == line["line_uid"])
        return view, refreshed, message, ok

    def _act_cancel_line(
        self, order: dict[str, Any], line: dict[str, Any], payload: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any], str, bool]:
        if line.get("status") == LINE_DONE:
            return self.order_view(order), self.line_view(order, line), "已完成的明细不能取消，办理结果保留", False
        line["status"] = LINE_CANCELLED
        self._add_event(line, "取消明细", order.get("curator") or "策展人", "本册调换明细取消，不影响其他分册")
        view = self._sync_and_save(order)
        line_view = next(item for item in view["lines"] if item["line_uid"] == line["line_uid"])
        return view, line_view, f"第 {line.get('line_no')} 册明细已取消，其他分册仍可独立办理", True

    # ------------------------------------------------------------------
    # 保险工作台：按核对单为替补册办理余下展期覆盖
    # ------------------------------------------------------------------

    def confirm_coverage(
        self, order: dict[str, Any], line: dict[str, Any], payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str, bool]:
        rep = self.get_item(line["replacement_item_id"])
        if rep is None:
            return None, None, "替补实物档案缺失，无法办理保险覆盖", False
        exhibition = self.get_exhibition(order["exhibition_id"]) or {}
        end_date = parse_date(exhibition.get("结束日期"))
        as_of = parse_date(order.get("申请日期")) or date.today()
        insurance = self.evaluate_insurance(rep, as_of, end_date)
        if not insurance["ok"]:
            return None, None, insurance["reason"], False

        existing = line.get("coverage") or {}
        row_id = existing.get("insurance_row_id")
        if row_id and store.find("insurance", int(row_id)) is not None:
            return existing, self.line_view(order, line), (
                f"替补{rep.get('展品代号')}的调换覆盖已登记（保险记录 #{row_id} "
                f"{existing.get('保单编号')}），按核对单不重复办理"
            ), True

        policy = insurance.get("policy") or {}
        operator = self._first(
            payload, ("经办人", "operator", "保险经办人", "办理人"), "保险工作台"
        )
        coverage_row: dict[str, Any] = {
            "id": 0,  # 由 store.edit 事务内分配
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "古籍编号": str(rep.get("古籍编号") or ""),
            "保险公司": self._first(payload, ("保险公司",), str(policy.get("保险公司") or "保险工作台")),
            "保额": self._first(payload, ("保额",), str(policy.get("保额") or rep.get("保额") or "")),
            "起保日期": as_of.isoformat(),
            "到期日期": end_date.isoformat() if end_date else str(policy.get("到期日期") or ""),
            "保费": self._first(payload, ("保费",), ""),
            "经办人": operator,
            "保单编号": f"COV-{order['order_no']}-L{line['line_no']:02d}",
            "业务类型": "展品调换·替补册余下展期覆盖",
            "调换单号": order["order_no"],
            "调换单id": order["id"],
            "调换明细uid": line["line_uid"],
            "替补代号": rep.get("展品代号"),
            "原申请关联": order["order_no"],
            "余下展期起": as_of.isoformat(),
            "余下展期止": end_date.isoformat() if end_date else "",
            "余下展期天数": insurance.get("remaining_days"),
        }
        with store.edit("insurance"):
            rows = store.rows("insurance")
            coverage_row["id"] = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            rows.append(coverage_row)

        coverage = {
            "insurance_row_id": coverage_row["id"],
            "保单编号": coverage_row["保单编号"],
            "保险公司": coverage_row["保险公司"],
            "古籍编号": coverage_row["古籍编号"],
            "起保日期": coverage_row["起保日期"],
            "到期日期": coverage_row["到期日期"],
            "余下展期天数": insurance.get("remaining_days"),
            "经办人": operator,
            "confirmed_at": now_text(),
        }
        line["coverage"] = coverage
        self._add_event(
            line, "保险覆盖办理", operator,
            f"保险工作台按核对单为替补{rep.get('展品代号')}（{rep.get('古籍编号')}）"
            f"登记余下展期覆盖 {coverage['起保日期']}~{coverage['到期日期']}"
            f"（{insurance.get('remaining_days')} 天），保险记录 #{coverage_row['id']}",
        )
        self._sync_and_save(order)
        return coverage, self.line_view(order, line), (
            f"保险登记已按核对单确认实际覆盖替补册「{rep.get('展品代号')}」"
            f"（{rep.get('古籍编号')}）及余下展期 {coverage['起保日期']} 至 {coverage['到期日期']}"
            f"（{insurance.get('remaining_days')} 天），生成保险记录 #{coverage_row['id']}；"
            f"未挪用被换出展品的保单"
        ), True

    def cover_all(
        self, order_ref: Any | None = None, exhibition_id: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        payload = payload or {}
        orders = self.list_orders(exhibition_id)
        if order_ref is not None:
            target = self.get_order(order_ref)
            if target is not None:
                orders = [order for order in orders if order["id"] == target["id"]]
        results: list[dict[str, Any]] = []
        for order in orders:
            for line in order.get("lines", []):
                if line.get("status") == LINE_CANCELLED or line.get("coverage"):
                    continue
                _coverage, _view, message, ok = self.confirm_coverage(order, line, payload)
                results.append({
                    "order_no": order["order_no"],
                    "line_uid": line["line_uid"],
                    "replacement_code": line.get("replacement_code"),
                    "ok": ok,
                    "message": message,
                })
        return results

    def insurance_checklist(
        self, exhibition_id: int | None = None, order_ref: Any | None = None
    ) -> list[dict[str, Any]]:
        """保险工作台视角：所有核对单明细的替补册保单与余下展期核对结果。"""
        result: list[dict[str, Any]] = []
        for order in self.list_orders(exhibition_id):
            if order_ref is not None:
                target = self.get_order(order_ref)
                if target is None or order["id"] != target["id"]:
                    continue
            for line in order.get("lines", []):
                view = self.line_view(order, line)
                result.append({
                    "order_id": order["id"],
                    "order_no": order["order_no"],
                    "exhibition_id": order["exhibition_id"],
                    "curator": order.get("curator"),
                    "申请日期": order.get("申请日期"),
                    "order_cancelled": bool(order.get("cancelled")),
                    "line_uid": line["line_uid"],
                    "line_no": line["line_no"],
                    "status": view["status"],
                    "outgoing_code": line.get("outgoing_code"),
                    "replacement_code": line.get("replacement_code"),
                    "booth": view.get("booth"),
                    "replacement": view.get("replacement"),
                    "insurance_check": view["insurance_check"],
                    "coverage": view.get("coverage"),
                    "blockers": view["blockers"],
                })
        return result

    def manifest(self, exhibition_id: int) -> dict[str, Any]:
        """逐件展品清单 + 当前展览实物口径（在展原册与已上柜替补）。"""
        items = self.list_items(exhibition_id)
        current: list[dict[str, Any]] = []
        for item in items:
            state = item.get("布展状态", "")
            if item.get("角色") == ROLE_REPLACEMENT:
                if state == REP_INSTALLED:
                    current.append(item)
            elif state != ITEM_SWAPPED:
                current.append(item)
        exhibition = self.get_exhibition(exhibition_id)
        return {
            "exhibition": exhibition,
            "exhibition_id": exhibition_id,
            "items": items,
            "current_manifest": current,
            "counts": {
                "total_items": len(items),
                "on_show": sum(1 for i in items if i.get("角色") == ROLE_ON_SHOW),
                "replacements": sum(1 for i in items if i.get("角色") == ROLE_REPLACEMENT),
                "installed": sum(1 for i in items if i.get("布展状态") in (ITEM_INSTALLED, REP_INSTALLED)),
            },
        }


swap_service = ExhibitSwapService()
