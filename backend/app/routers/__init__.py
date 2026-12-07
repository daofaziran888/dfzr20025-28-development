"""业务路由汇总：所有模块共用一套资源路由，外加仪表盘与补评流程路由。"""
from __future__ import annotations

from app.routers import resource
from app.routers import dashboard
from app.routers import reserve_review

# 补评流程含更具体的 /api/reserve_review/... 路径，需在通用资源路由之前注册。
ROUTERS = [dashboard, reserve_review, resource]

# Export resource router for backward compatibility
router = resource.router
