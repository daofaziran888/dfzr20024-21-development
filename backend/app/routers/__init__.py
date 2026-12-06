"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import exhibit_swap, cross_module, resource

# 展品调换路由含 /api/exhibit/swap-orders 等静态路径，必须先于通用
# resource 路由（/api/{module}/{entry_id}）注册，避免静态段被当作 entry_id。
ROUTERS = [exhibit_swap, cross_module, resource]
