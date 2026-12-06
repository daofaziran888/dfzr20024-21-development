"""展品调换路由：逐件展品清单、批量调换核对单、分册办理与保险覆盖。

主路径前缀与通用资源路由一致（``/api``），并在路由汇总中先于
``resource`` 注册，使 ``/api/exhibit/swap-orders`` 等静态路径优先于
通用的 ``/api/{module}/{entry_id}`` 匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query

from app.services.exhibit_swap import swap_service

router = APIRouter(prefix="/api", tags=["展品调换"])


# ---------------------------------------------------------------------------
# 逐件展品清单
# ---------------------------------------------------------------------------

@router.get("/exhibit/{exhibition_id:int}/items")
def list_exhibit_items(exhibition_id: int) -> dict[str, Any]:
    """展览活动的逐件展品清单（含在展原册与替补实物的状态/去向）。"""
    if swap_service.get_exhibition(exhibition_id) is None:
        raise HTTPException(status_code=404, detail=f"展览活动 {exhibition_id} 不存在")
    return {"ok": True, **swap_service.manifest(exhibition_id)}


@router.get("/exhibit/{exhibition_id:int}/manifest")
def exhibit_manifest(exhibition_id: int) -> dict[str, Any]:
    """同 items：返回清单与当前展览实物口径。"""
    return list_exhibit_items(exhibition_id)


@router.post("/exhibit/{exhibition_id:int}/items")
def create_exhibit_item(exhibition_id: int, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """补录一件逐件展品或替补实物。"""
    if swap_service.get_exhibition(exhibition_id) is None:
        return {"ok": False, "message": f"展览活动 {exhibition_id} 不存在"}
    item, missing = swap_service.create_item(exhibition_id, payload)
    if missing:
        return {"ok": False, "message": f"缺少必填字段：{'、'.join(missing)}"}
    return {"ok": True, "message": f"展品「{item['展品代号']}」已登记到逐件清单", "item": item}


@router.get("/exhibit-items")
def list_all_exhibit_items(exhibition_id: int | None = Query(default=None)) -> dict[str, Any]:
    """跨展览的展品清单查询（可按 exhibition_id 过滤）。"""
    items = swap_service.list_items(exhibition_id)
    return {"ok": True, "total": len(items), "items": items}


# ---------------------------------------------------------------------------
# 批量调换核对单
# ---------------------------------------------------------------------------

@router.post("/exhibit/{exhibition_id:int}/swap-orders")
def create_swap_order(
    exhibition_id: int, payload: dict[str, Any] = Body(default_factory=dict)
) -> dict[str, Any]:
    """多选被换出展品 + 替补实物，一次提交整组，生成一张调换核对单。"""
    order, message, reused = swap_service.create_order(exhibition_id, payload)
    if order is None:
        return {"ok": False, "message": message}
    return {"ok": True, "message": message, "order": order, "reused": reused}


@router.get("/exhibit/{exhibition_id:int}/swap-orders")
def list_exhibit_swap_orders(exhibition_id: int) -> dict[str, Any]:
    """某展览下的全部调换核对单。"""
    orders = [swap_service.order_view(order) for order in swap_service.list_orders(exhibition_id)]
    return {"ok": True, "total": len(orders), "items": orders, "orders": orders}


@router.get("/exhibit/swap-orders")
def list_swap_orders(
    exhibition_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    """全部调换核对单（可按展览/状态过滤）。"""
    orders = [swap_service.order_view(order) for order in swap_service.list_orders(exhibition_id)]
    if status:
        orders = [order for order in orders if order.get("status") == status]
    return {"ok": True, "total": len(orders), "items": orders, "orders": orders}


@router.get("/exhibit/swap-orders/{order_ref}")
def get_swap_order(order_ref: str) -> dict[str, Any]:
    """取得一张展品调换核对单的完整逐条核对视图。"""
    order = swap_service.get_order(order_ref)
    if order is None:
        raise HTTPException(status_code=404, detail=f"展品调换核对单 {order_ref} 不存在")
    return {"ok": True, "order": swap_service.order_view(order)}


@router.post("/exhibit/swap-orders/{order_ref}/resume")
def resume_swap_order(order_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """恢复原请求：返回原核对单，不重复产生调换单。"""
    order, message = swap_service.resume_order(order_ref)
    if order is None:
        return {"ok": False, "message": message}
    return {"ok": True, "message": message, "order": order}


@router.post("/exhibit/swap-orders/{order_ref}/cancel")
def cancel_swap_order(order_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """取消整单：仅终止本单未办结明细，已办理结果与未选展品保留。"""
    order, message = swap_service.cancel_order(order_ref, payload)
    if order is None:
        return {"ok": False, "message": message}
    return {"ok": True, "message": message, "order": order}


@router.post("/exhibit/swap-orders/{order_ref}/lines/{line_ref}/actions")
def run_line_action(
    order_ref: str,
    line_ref: str,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    """明细动作统一入口：接收暂存 / 撤展交接 / 替补布展 / 核对保单 / 办理保险覆盖 / 取消明细。"""
    action = str(payload.get("action") or "").strip()
    if not action:
        return {"ok": False, "message": "缺少 action：接收暂存 / 撤展交接 / 替补布展 / 核对保单 / 办理保险覆盖"}
    order, line, message, ok = swap_service.line_action(order_ref, line_ref, action, payload)
    if order is None:
        return {"ok": False, "message": message}
    return {"ok": ok, "message": message, "order": order, "line": line}


def _line_shortcut(action: str):
    def endpoint(order_ref: str, line_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        payload = {**payload, "action": action}
        return run_line_action(order_ref, line_ref, payload)
    endpoint.__name__ = f"line_{action}"
    return endpoint


@router.post("/exhibit/swap-orders/{order_ref}/lines/{line_ref}/receive")
def line_receive(order_ref: str, line_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """替补实物接收暂存（登记保管人；暂存不等于布展）。"""
    return _line_shortcut("接收暂存")(order_ref, line_ref, payload)


@router.post("/exhibit/swap-orders/{order_ref}/lines/{line_ref}/withdraw")
def line_withdraw(order_ref: str, line_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """被换出展品完成实际撤展交接，明确实物去向并腾空展位。"""
    return _line_shortcut("撤展交接")(order_ref, line_ref, payload)


@router.post("/exhibit/swap-orders/{order_ref}/lines/{line_ref}/install")
def line_install(order_ref: str, line_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """替补实物实际布展、占用同一展位（前置规则全部满足才放行）。"""
    return _line_shortcut("替补布展")(order_ref, line_ref, payload)


@router.post("/exhibit/swap-orders/{order_ref}/lines/{line_ref}/cover")
def line_cover(order_ref: str, line_ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """保险工作台按本明细为替补册办理余下展期覆盖。"""
    return _line_shortcut("办理保险覆盖")(order_ref, line_ref, payload)


# ---------------------------------------------------------------------------
# 保险工作台联动
# ---------------------------------------------------------------------------

@router.get("/insurance/swap-checklist")
def insurance_swap_checklist(
    exhibition_id: int | None = Query(default=None),
    order_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """保险工作台：按调换核对单列出实际要覆盖的替补册、保单核对与余下展期。"""
    items = swap_service.insurance_checklist(exhibition_id=exhibition_id, order_ref=order_id)
    return {"ok": True, "total": len(items), "items": items, "checklist": items}


@router.post("/insurance/swap-cover")
def insurance_swap_cover(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按核对单确认/登记一条替补册的余下展期保险覆盖。"""
    order_ref = payload.get("order_id") or payload.get("order_ref") or payload.get("order_no")
    line_ref = payload.get("line_id") or payload.get("line_ref") or payload.get("line_uid") or payload.get("line_no")
    if order_ref is None or line_ref is None:
        return {"ok": False, "message": "请提供 order_id（或 order_no）与 line_id（或 line_uid/line_no）"}
    order = swap_service.get_order(order_ref)
    if order is None:
        return {"ok": False, "message": f"展品调换核对单 {order_ref} 不存在"}
    line = swap_service._find_line(order, str(line_ref))
    if line is None:
        return {"ok": False, "message": f"核对单 {order['order_no']} 中找不到明细「{line_ref}」"}
    coverage, line_view, message, ok = swap_service.confirm_coverage(order, line, payload)
    view = swap_service.order_view(order)
    refreshed = next(
        (item for item in view["lines"] if item["line_uid"] == line["line_uid"]), None
    )
    return {"ok": ok, "message": message, "coverage": coverage, "line": refreshed, "order": view}


@router.post("/insurance/swap-cover-all")
def insurance_swap_cover_all(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """为指定核对单（或全部在途单）中保单已通过的明细批量办理覆盖。"""
    results = swap_service.cover_all(
        order_ref=payload.get("order_id") or payload.get("order_ref") or payload.get("order_no"),
        exhibition_id=payload.get("exhibition_id"),
        payload=payload,
    )
    succeeded = sum(1 for item in results if item["ok"])
    return {
        "ok": True,
        "message": f"保险覆盖办理完成：成功 {succeeded} 条，跳过/未通过 {len(results) - succeeded} 条",
        "results": results,
        "total": len(results),
    }


# ---------------------------------------------------------------------------
# 路径别名：兼容 /api/exhibit-swap/... 与 /api/exhibit_swap/... 两种命名
# ---------------------------------------------------------------------------

def _alias_collection_create(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    exhibition_id = payload.get("exhibition_id") or payload.get("展览id") or 1
    return create_swap_order(int(exhibition_id), payload)


def _alias_collection_list(
    exhibition_id: int | None = Query(default=None),
) -> dict[str, Any]:
    orders = [
        swap_service.order_view(order)
        for order in swap_service.list_orders(exhibition_id)
    ]
    return {"ok": True, "total": len(orders), "items": orders, "orders": orders}


def _alias_detail(order_ref: str) -> dict[str, Any]:
    return get_swap_order(order_ref)


def _alias_line_action(
    order_ref: str,
    line_ref: str,
    payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    return run_line_action(order_ref, line_ref, payload)


for _prefix in ("/exhibit-swap", "/exhibit_swap"):
    router.add_api_route(
        f"{_prefix}/orders", _alias_collection_create, methods=["POST"], response_model=None,
    )
    router.add_api_route(
        f"{_prefix}/orders", _alias_collection_list, methods=["GET"], response_model=None,
    )
    router.add_api_route(
        f"{_prefix}/orders/{{order_ref}}", _alias_detail, methods=["GET"], response_model=None,
    )
    router.add_api_route(
        f"{_prefix}/orders/{{order_ref}}/lines/{{line_ref}}/actions",
        _alias_line_action, methods=["POST"], response_model=None,
    )
    # 集合根路径：GET 列表 / POST 建单（兼容 {values: {...}} 通用封装）
    router.add_api_route(_prefix, _alias_collection_list, methods=["GET"], response_model=None)
    router.add_api_route(_prefix, _alias_collection_create, methods=["POST"], response_model=None)
    router.add_api_route(
        f"{_prefix}/{{order_ref}}", _alias_detail, methods=["GET"], response_model=None,
    )

# 展览资源下的短路径别名：POST /api/exhibit/{id}/swap
router.add_api_route(
    "/exhibit/{exhibition_id:int}/swap",
    create_swap_order,
    methods=["POST"],
    response_model=None,
)
router.add_api_route(
    "/exhibit/swap/{order_ref}",
    get_swap_order,
    methods=["GET"],
    response_model=None,
)
