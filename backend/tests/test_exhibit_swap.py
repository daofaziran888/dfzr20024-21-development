"""展品调换（批量核对单 + 分册办理 + 保险联动）关键业务测试。

覆盖任务场景：展览已选甲、乙、丙，策展人用丁、戊替换乙、丙；
乙已实际布展未撤展、丁保险已生效且已送达领取处；提交后丁接收与乙展位占用冲突；
已布展实物保留原入展事实，完成撤展交接后替补才能占用同一展位；
批量单分册保留结果，丙的独立调换可办结；恢复原请求不重复建单；
取消只影响本单选中明细；替补必须使用本人已确认且覆盖余下展期的保单，
原展品保单不得挪用；保险工作台按核对单登记替补册与余下展期覆盖。
"""
from __future__ import annotations

import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# 本文件单独运行时使用一次性新库，保证种子场景处于初始状态；
# 若外部已指定 WORKBENCH_DB（整库联跑）则沿用外部库。
os.environ.setdefault(
    "WORKBENCH_DB", f"/tmp/exhibit_swap_pytest_{uuid.uuid4().hex}.sqlite3"
)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.store import store  # noqa: E402
from app.services.exhibit_swap import swap_service  # noqa: E402
from contextlib import closing  # noqa: E402

client = TestClient(app)

EXHIBITION_ID = 1  # seed.py 中的「千年丹青」展览


def _reset_swap_domain() -> None:
    """把展品调换域恢复到题目初始种子，保证本文件可在同一库上重复运行。"""
    with closing(swap_service._connect()) as db, db:
        db.execute("DELETE FROM exhibit_swap_order")
        db.execute("DELETE FROM exhibit_item")
    swap_service._seed_items()
    # 清掉此前运行写入保险模块的调换覆盖记录（种子保单不含“调换单号”）
    with store.edit("insurance"):
        records = store.rows("insurance")
        records[:] = [row for row in records if not row.get("调换单号")]


_reset_swap_domain()


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

def _item_map(exhibition_id: int = EXHIBITION_ID) -> dict[str, dict]:
    resp = client.get(f"/api/exhibit/{exhibition_id}/items")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    return {item["展品代号"]: item for item in data["items"]}


def _submit_yi_bing() -> dict:
    """提交题目中的整组：乙→丁、丙→戊。"""
    resp = client.post(
        f"/api/exhibit/{EXHIBITION_ID}/swap-orders",
        json={
            "策展人": "陈策展",
            "remark": "题目场景批量调换",
            "selections": [
                {"被换出": "乙", "替补": "丁"},
                {"被换出": "丙", "替补": "戊"},
            ],
        },
    )
    assert resp.status_code == 200
    return resp.json()


def _line(order: dict, code_out: str) -> dict:
    return next(line for line in order["lines"] if line["outgoing_code"] == code_out)


def _action(order_id: int, line_ref: str, action: str, **payload) -> dict:
    resp = client.post(
        f"/api/exhibit/swap-orders/{order_id}/lines/{line_ref}/actions",
        json={"action": action, **payload},
    )
    assert resp.status_code == 200
    return resp.json()


def _create_exhibition(suffix: str) -> int:
    resp = client.post("/api/exhibit", json={"values": {
        "展览主题": f"调换测试展-{suffix}",
        "展品数量": 4,
        "开展日期": "2026-10-01",
        "结束日期": "2027-01-31",
        "场地": "测试展厅",
        "策展人": "测试策展",
    }})
    data = resp.json()
    assert data["ok"] is True, data
    return data["entry"]["id"]


def _create_item(exhibition_id: int, code: str, book: str, role: str, **extra) -> dict:
    values = {
        "展品代号": code,
        "展品名称": f"{code}册（测试）",
        "古籍编号": book,
        "角色": role,
    }
    values.update(extra)
    resp = client.post(f"/api/exhibit/{exhibition_id}/items", json=values)
    data = resp.json()
    assert data["ok"] is True, data
    return data["item"]


def _add_confirmed_insurance(book: str, end: str = "2027-12-31", start: str = "2026-01-01") -> None:
    resp = client.post("/api/insurance", json={"values": {
        "古籍编号": book,
        "保险公司": "测试保险公司",
        "保额": "500000",
        "起保日期": start,
        "到期日期": end,
        "保费": "1000",
        "经办人": "测试财务",
    }})
    data = resp.json()
    assert data["ok"] is True, data
    ins_id = data["entry"]["id"]
    for action in ("提交确认", "提交保险单"):
        r = client.post(f"/api/insurance/{ins_id}/actions", json={"action": action})
        assert r.json()["ok"] is True, r.json()


# ---------------------------------------------------------------------------
# 1. 种子场景与通用模块口径
# ---------------------------------------------------------------------------

def test_health_still_reports_twenty_modules():
    """新增独立表不改变通用模块注册数量，既有健康检查口径不变。"""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["modules"] == 20


def test_seed_scenario_items_and_policies():
    """展览 1 已选甲、乙、丙；乙已布展未撤展；丁已送达领取处且自有保险覆盖余下展期。"""
    items = _item_map()
    assert {"甲", "乙", "丙", "丁", "戊"} <= set(items)

    yi = items["乙"]
    assert yi["角色"] == "在展展品"
    assert yi["布展状态"] == "已布展"
    assert yi["展位编号"] == "特展A区-02"
    assert yi["撤展交接"] is None
    # 原入展事实必须存在且保留展位信息
    assert yi["入展事实"]["事实类型"] == "已办理入展"
    assert yi["入展事实"]["展位编号"] == "特展A区-02"

    bing = items["丙"]
    assert bing["布展状态"] == "已选待布展"
    assert "未实际布展" in bing["实物去向"]

    ding = items["丁"]
    assert ding["角色"] == "替补实物"
    assert ding["布展状态"] == "已送达领取处"
    assert not ding.get("保管人")

    # 丁本人名下（BK-0005）有已确认保单，且覆盖展览结束日 2027-01-31
    policies = client.get("/api/insurance?size=200").json()["items"]
    ding_policy = next(p for p in policies if p["古籍编号"] == "BK-0005")
    assert ding_policy["status"] == "已确认"
    assert ding_policy["到期日期"] >= "2027-01-31"
    assert ding_policy["起保日期"] <= "2026-12-06"


# ---------------------------------------------------------------------------
# 2. 整组提交 -> 一张核对单 -> 冲突分册可见
# ---------------------------------------------------------------------------

def test_batch_submit_creates_one_checklist_with_booth_conflict():
    data = _submit_yi_bing()
    assert data["ok"] is True
    assert data["reused"] is False
    order = data["order"]
    assert order["order_no"].startswith("THD-")
    assert len(order["lines"]) == 2
    assert order["summary"]["total"] == 2

    line_yi = _line(order, "乙")
    line_bing = _line(order, "丙")

    # 乙→丁：展位冲突 + 丁待接收，明细受阻
    assert line_yi["status"] == "受阻"
    codes = {b["code"] for b in line_yi["blockers"]}
    assert "BOOTH_OCCUPIED" in codes
    booth_msg = next(b["message"] for b in line_yi["blockers"] if b["code"] == "BOOTH_OCCUPIED")
    assert "撤展交接" in booth_msg and "特展A区-02" in booth_msg and "原入展事实" in booth_msg
    assert "REP_NOT_RECEIVED" in codes
    # 丁的保单核对通过（自有、已生效、覆盖余下展期 56 天）
    assert line_yi["insurance_check"]["ok"] is True
    assert line_yi["insurance_check"]["remaining_days"] == 56

    # 丙→戊：丙未实际布展，没有展位占用冲突，仅等待戊接收
    assert line_bing["status"] == "待接收替补"
    assert not any(b["code"] == "BOOTH_OCCUPIED" for b in line_bing["blockers"])
    assert line_bing["insurance_check"]["ok"] is True

    # 核对单详情可单独取回
    detail = client.get(f"/api/exhibit/swap-orders/{order['id']}").json()
    assert detail["ok"] is True and detail["order"]["order_no"] == order["order_no"]


def test_resubmit_same_group_is_idempotent_and_resume_returns_same_order():
    first = _submit_yi_bing()["order"]
    again = _submit_yi_bing()
    assert again["ok"] is True
    assert again["reused"] is True
    assert again["order"]["id"] == first["id"]
    assert "未重复产生调换单" in again["message"]

    resumed = client.post(f"/api/exhibit/swap-orders/{first['id']}/resume", json={}).json()
    assert resumed["ok"] is True
    assert resumed["order"]["id"] == first["id"]
    assert resumed["order"]["resume_count"] >= 1

    orders = client.get(f"/api/exhibit/{EXHIBITION_ID}/swap-orders").json()["items"]
    # 题目整组在展览 1 上始终只有这一张单（其他测试不向展览 1 建单）
    same_group = [
        o for o in orders
        if { (l["outgoing_code"], l["replacement_code"]) for l in o["lines"] }
        == {("乙", "丁"), ("丙", "戊")}
    ]
    assert len(same_group) == 1


# ---------------------------------------------------------------------------
# 3. 完整叙事：丙线独立办结；乙线经接收->撤展交接->布展办结
# ---------------------------------------------------------------------------

def test_full_narrative_partial_progress_and_each_volume_destination():
    order = _submit_yi_bing()["order"]
    oid = order["id"]

    # 3.1 丁在未接收、乙未撤展时直接布展 -> 拒绝，冲突信息明确
    r = _action(oid, 1, "替补布展")
    assert r["ok"] is False
    assert "撤展交接" in r["message"] and "特展A区-02" in r["message"]

    # 3.2 接收丁暂存，登记保管人；暂存不等于布展
    r = _action(oid, 1, "接收暂存", 保管人="暂存员小周", 暂存位置="领取处北侧暂存柜")
    assert r["ok"] is True
    ding = r["line"]["replacement"]
    assert ding["布展状态"] == "已接收暂存"
    assert ding["保管人"] == "暂存员小周"
    assert "不等于已布展" in r["message"] or "不视为布展" in r["message"]

    # 3.3 丁已暂存但乙仍占展位 -> 布展仍被拒绝
    r = _action(oid, 1, "替补布展")
    assert r["ok"] is False
    assert "撤展交接" in r["message"]

    # 3.4 丙→戊独立办理：接收戊后直接布展（丙从未实际布展，无展位冲突）
    r = _action(oid, 2, "接收暂存", 保管人="暂存员小周")
    assert r["ok"] is True
    r = _action(oid, 2, "替补布展")
    assert r["ok"] is True, r["message"]
    assert r["line"]["status"] == "已完成"
    wu = r["line"]["replacement"]
    assert wu["布展状态"] == "已布展"
    assert wu["展位编号"] == "特展A区-03"
    # 整单进入部分完成，乙线仍受阻
    assert r["order"]["status"] == "部分完成"
    assert r["order"]["summary"]["done"] == 1
    yi_line_now = next(l for l in r["order"]["lines"] if l["outgoing_code"] == "乙")
    assert yi_line_now["status"] == "受阻"

    # 3.5 乙完成实际撤展交接，明确去向与接收人；原入展事实保留
    r = _action(
        oid, 1, "撤展交接",
        交接接收人="库房管理员张建", 实物去向="善本书库 K001-A-3-1",
    )
    assert r["ok"] is True
    yi = r["line"]["outgoing"]
    assert yi["布展状态"] == "已撤展交接"
    assert yi["撤展交接"]["接收人"] == "库房管理员张建"
    assert "K001-A-3-1" in yi["实物去向"]
    assert yi["入展事实"]["展位编号"] == "特展A区-02"  # 原入展事实未被覆盖

    # 3.6 丁占用同一展位布展成功，乙、丁各有明确实物去向
    r = _action(oid, 1, "替补布展")
    assert r["ok"] is True, r["message"]
    assert r["line"]["status"] == "已完成"
    ding = r["line"]["replacement"]
    yi = r["line"]["outgoing"]
    assert ding["布展状态"] == "已布展" and ding["展位编号"] == "特展A区-02"
    assert "特展A区-02" in ding["实物去向"]
    assert yi["布展状态"] == "已调出"
    assert "K001-A-3-1" in yi["实物去向"]
    assert yi["入展事实"] is not None  # 原入展事实保留
    assert r["order"]["status"] == "已完成"
    assert r["order"]["summary"]["done"] == 2

    # 3.7 甲本（未选）全程原样
    items = _item_map()
    jia = items["甲"]
    assert jia["布展状态"] == "已布展"
    assert jia["撤展交接"] is None
    assert "甲本未参与本次调换" in jia["实物去向"]


# ---------------------------------------------------------------------------
# 4. 保险工作台：按核对单办理余下展期覆盖，幂等且不挪用原保单
# ---------------------------------------------------------------------------

def test_insurance_workbench_coverage_for_replacement_remaining_term():
    checklist = client.get("/api/insurance/swap-checklist").json()
    assert checklist["total"] >= 2
    entry = next(x for x in checklist["items"] if x["replacement_code"] == "丁")
    assert entry["insurance_check"]["ok"] is True
    assert entry["insurance_check"]["remaining_end"] == "2027-01-31"

    order = client.get("/api/exhibit/swap-orders?exhibition_id=1").json()["items"][0]
    ono = order["order_no"]
    # 为丁线登记覆盖（L1 简写引用也应可解析）
    resp = client.post("/api/insurance/swap-cover", json={
        "order_id": ono, "line_id": "L1", "经办人": "保险工作台 林敏",
    })
    data = resp.json()
    assert data["ok"] is True, data.get("message")
    assert data["coverage"]["古籍编号"] == "BK-0005"
    assert data["coverage"]["起保日期"] == "2026-12-06"
    assert data["coverage"]["到期日期"] == "2027-01-31"
    assert data["coverage"]["余下展期天数"] == 56

    # 保险登记模块中能看到关联核对单的覆盖记录
    insurance_rows = client.get("/api/insurance?size=200").json()["items"]
    covers = [row for row in insurance_rows if row.get("调换单号") == ono
              and row.get("古籍编号") == "BK-0005"]
    assert len(covers) == 1
    assert covers[0]["业务类型"].startswith("展品调换")
    assert covers[0]["调换明细uid"].endswith("-L01")

    # 重复办理不产生第二条覆盖
    again = client.post("/api/insurance/swap-cover", json={"order_id": ono, "line_id": 1})
    assert again.json()["ok"] is True and "不重复" in again.json()["message"]
    insurance_rows = client.get("/api/insurance?size=200").json()["items"]
    assert len([row for row in insurance_rows if row.get("调换单号") == ono]) == 1


def test_replacement_without_own_policy_cannot_use_outgoing_policy():
    suffix = uuid.uuid4().hex[:8]
    eid = _create_exhibition(suffix)
    old_book = f"BK-OLD-{suffix}"
    new_book = f"BK-NEW-{suffix}"
    _add_confirmed_insurance(old_book)  # 被换出旧册有保单
    _create_item(eid, f"旧{suffix}", old_book, "在展展品",
                 布展状态="已布展", 展位编号=f"B-OLD-{suffix}",
                 入展事实={"事实类型": "已办理入展", "展位编号": f"B-OLD-{suffix}"})
    _create_item(eid, f"新{suffix}", new_book, "替补实物", 布展状态="已送达领取处")

    resp = client.post(f"/api/exhibit/{eid}/swap-orders", json={"selections": [
        {"outgoing_code": f"旧{suffix}", "replacement_code": f"新{suffix}"}]})
    order = resp.json()["order"]
    line = order["lines"][0]
    assert line["insurance_check"]["ok"] is False
    assert "不能直接挪给替补册" in line["insurance_check"]["reason"]

    # 保险工作台拒绝为无自有保单的替补办理覆盖
    cover = client.post("/api/insurance/swap-cover", json={
        "order_id": order["id"], "line_id": 1}).json()
    assert cover["ok"] is False and "不能直接挪给替补册" in cover["message"]

    # 没有任何以替补编号登记的覆盖记录，旧保单仍只属于旧册
    rows = client.get("/api/insurance?size=200").json()["items"]
    assert not [r for r in rows if r.get("古籍编号") == new_book and r.get("调换单号")]
    old_policies = [r for r in rows if r.get("古籍编号") == old_book]
    assert len(old_policies) == 1 and not old_policies[0].get("调换单号")

    # 为替补补登本人已确认、覆盖余下展期的保单后，覆盖与布展链路放行
    _add_confirmed_insurance(new_book)
    cover = client.post("/api/insurance/swap-cover", json={
        "order_id": order["id"], "line_id": 1, "经办人": "保险工作台"})
    assert cover.json()["ok"] is True, cover.json().get("message")

    r = _action(order["id"], 1, "接收暂存", 保管人="测试保管")
    assert r["ok"] is True
    # 旧册仍占展位 -> 布展仍被撤展交接规则阻挡
    r = _action(order["id"], 1, "替补布展")
    assert r["ok"] is False and "撤展交接" in r["message"]
    r = _action(order["id"], 1, "撤展交接", 交接接收人="测试库管", 实物去向="测试书库")
    assert r["ok"] is True
    r = _action(order["id"], 1, "替补布展")
    assert r["ok"] is True, r["message"]
    assert r["line"]["status"] == "已完成"


# ---------------------------------------------------------------------------
# 5. 取消整单：只终止本单未办结明细，已办结果与未选展品保留
# ---------------------------------------------------------------------------

def test_cancel_order_isolates_selected_lines_and_unselected_exhibits():
    suffix = uuid.uuid4().hex[:8]
    eid = _create_exhibition(suffix)
    a_book, b_book, ra_book, rb_book = (f"BK-{tag}-{suffix}" for tag in ("OA", "OB", "RA", "RB"))
    _add_confirmed_insurance(ra_book)
    _add_confirmed_insurance(rb_book)

    out_a = _create_item(eid, f"出A{suffix}", a_book, "在展展品",
                         布展状态="已布展", 展位编号=f"BA-{suffix}",
                         入展事实={"事实类型": "已办理入展", "展位编号": f"BA-{suffix}"})
    out_b = _create_item(eid, f"出B{suffix}", b_book, "在展展品",
                         布展状态="已选待布展", 展位编号=f"BB-{suffix}")
    rep_a = _create_item(eid, f"替A{suffix}", ra_book, "替补实物", 布展状态="已送达领取处")
    rep_b = _create_item(eid, f"替B{suffix}", rb_book, "替补实物", 布展状态="已送达领取处")
    untouched = _create_item(eid, f"未选{suffix}", f"BK-UNSEL-{suffix}", "在展展品",
                             布展状态="已布展", 展位编号=f"BU-{suffix}")

    order = client.post(f"/api/exhibit/{eid}/swap-orders", json={"selections": [
        {"outgoing_item_id": out_a["id"], "replacement_item_id": rep_a["id"]},
        {"outgoing_item_id": out_b["id"], "replacement_item_id": rep_b["id"]},
    ]}).json()["order"]
    oid = order["id"]

    # 第二条（出B→替B）独立办结
    assert _action(oid, 2, "接收暂存", 保管人="取消测试保管")["ok"]
    done = _action(oid, 2, "替补布展")
    assert done["ok"] and done["line"]["status"] == "已完成"

    # 取消整单
    cancelled = client.post(f"/api/exhibit/swap-orders/{oid}/cancel",
                            json={"operator": "测试策展", "reason": "方案调整"}).json()
    assert cancelled["ok"] is True
    assert "未选" in cancelled["message"] or "不受取消影响" in cancelled["message"]
    co = cancelled["order"]
    assert co["cancelled"] is True
    assert co["status"] == "部分完成·已中止"
    line_a = next(l for l in co["lines"] if l["line_no"] == 1)
    line_b = next(l for l in co["lines"] if l["line_no"] == 2)
    assert line_a["status"] == "已取消"
    assert line_b["status"] == "已完成"  # 已办理结果保留

    # 实物状态：已办结的替B仍在展位；出A仍是已布展（取消不等于撤展）；未选册原样
    items = {i["id"]: i for i in client.get(f"/api/exhibit/{eid}/items").json()["items"]}
    assert items[rep_b["id"]]["布展状态"] == "已布展"
    assert items[out_a["id"]]["布展状态"] == "已布展"
    assert items[untouched["id"]]["布展状态"] == "已布展"
    assert items[untouched["id"]]["撤展交接"] is None

    # 已取消单上的册不再互斥：出A 可以重新发起调换
    new_order = client.post(f"/api/exhibit/{eid}/swap-orders", json={"selections": [
        {"outgoing_item_id": out_a["id"], "replacement_item_id": rep_a["id"]},
    ]}).json()
    assert new_order["ok"] is True and new_order["reused"] is False


# ---------------------------------------------------------------------------
# 6. 路由兼容与异常路径
# ---------------------------------------------------------------------------

def test_alias_routes_and_error_paths():
    assert client.get("/api/exhibit-swap/orders").status_code == 200
    assert client.get("/api/exhibit_swap/orders").status_code == 200
    assert client.get("/api/exhibit/swap-orders/999999").status_code == 404
    resp = client.post("/api/exhibit/swap-orders/999999/lines/1/actions",
                       json={"action": "接收暂存"})
    assert resp.status_code == 200 and resp.json()["ok"] is False

    # 空选择被拒绝
    resp = client.post(f"/api/exhibit/{EXHIBITION_ID}/swap-orders", json={"selections": []})
    assert resp.json()["ok"] is False and "多选" in resp.json()["message"]

    # 未知展品引用被拒绝
    resp = client.post(f"/api/exhibit/{EXHIBITION_ID}/swap-orders", json={"selections": [
        {"被换出": "不存在的册", "替补": "丁"}]})
    assert resp.json()["ok"] is False

    # 通用展览列表接口仍按原契约工作
    listing = client.get("/api/exhibit?size=200").json()
    assert listing["total"] >= 1
    exhibit_row = next(r for r in listing["items"] if r["id"] == EXHIBITION_ID)
    assert exhibit_row["展品数量"] == 20


def test_cover_all_endpoint_runs():
    resp = client.post("/api/insurance/swap-cover-all", json={})
    data = resp.json()
    assert data["ok"] is True
    assert "results" in data
