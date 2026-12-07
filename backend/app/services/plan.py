"""开采方案领域服务：确认前的储量核验、零产能占位拦截与待补评续办。"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


def _service_for(module: str):
    # 惰性导入，避免 services 包初始化期间的循环导入。
    from app.services import service_for
    return service_for(module)

PLACEHOLDER_CAPACITY = {"", "—", "-", "待确认", "待定", "估算中", "无", "暂无"}


class PlanService(BaseModuleService):
    MODULE = "plan"
    ENTITY = "开采方案"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["矿区编号", "方案编号", "开采方式", "设计产能", "设计年限", "编制单位", "审核状态"]
    REQUIRED_FIELDS = ["矿区编号", "方案编号", "开采方式"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交开采方案": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _is_placeholder_capacity(self, value: Any) -> bool:
        text = str(value or "").strip()
        if text in PLACEHOLDER_CAPACITY:
            return True
        number = re.search(r"\d+(?:\.\d+)?", text)
        return bool(number) and float(number.group()) <= 0

    def _mineral_of(self, zone_no: str, fallback: str = "") -> str:
        """方案本身不登记矿种时，回退到矿区登记的矿种。"""
        mineral = str(fallback or "").strip()
        if mineral:
            return mineral
        zone = next(
            (row for row in store.rows("zone") if row.get("矿区编号") == zone_no),
            None,
        )
        return str(zone.get("矿种", "")) if zone else ""

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "提交开采方案":
            # 暂缺储量材料时不允许用零产能/占位产能确认新方案。
            if self._is_placeholder_capacity(entry.get("设计产能")):
                return None, (
                    "无法确认：设计产能为零或未确定，暂缺材料不能以零产能代替，"
                    "须取得有效储量评估后再确认开采方案"
                )
            reserve = _service_for("reserve")
            mineral = self._mineral_of(entry.get("矿区编号", ""), entry.get("矿种", ""))
            evaluation = reserve.evaluate_zone(str(entry.get("矿区编号", "")), mineral)
            if not evaluation["valid"]:
                return None, (
                    f"无法确认：{evaluation['reason_text']}（依据：{evaluation['basis']}）；"
                    f"待办：{evaluation['todo']}"
                )
        return super()._run_action(entry_id, action)

    def continue_application(self, plan_id: int) -> dict[str, Any]:
        """经办人只按原申请号继续核验：有有效评估则续办原方案，否则挂起到补评受理单。

        不指定取用哪份报告、也不在此撤回任何在办补评；归属保持在原方案待办。
        """
        plan = store.find(self.MODULE, plan_id)
        if plan is None:
            return {"ok": False, "message": f"开采方案 {plan_id} 不存在或已归档"}

        zone_no = str(plan.get("矿区编号", ""))
        mineral = self._mineral_of(zone_no, plan.get("矿种", ""))
        reserve = _service_for("reserve")
        evaluation = reserve.evaluate_zone(zone_no, mineral)

        if evaluation["valid"]:
            entry, message = self.run_action(plan_id, "提交开采方案")
            return {
                "ok": entry is not None,
                "message": message,
                "plan": entry,
                "evaluation": evaluation,
                "reserve_record_id": evaluation["current_record"]["id"]
                if evaluation["current_record"] else None,
                "supplement_id": None,
            }

        review = _service_for("reserve_review")
        supplement = review.open_for_zone(zone_no)
        if supplement is None:
            supplement, errors = review.create_supplement(
                zone_no=zone_no,
                mineral=mineral,
                source_application=plan.get("方案编号", ""),
                reason=evaluation["reason"],
            )
            if supplement is None:
                return {"ok": False, "message": "；".join(errors), "evaluation": evaluation}
        return {
            "ok": False,
            "message": (
                f"原方案暂挂：{evaluation['reason_text']}；已通过待补评受理单"
                f"{supplement['受理单号']}重新提交，{evaluation['todo']}；"
                "补评到齐后按原申请号继续处理，待办仍归属原方案"
            ),
            "plan": plan,
            "evaluation": evaluation,
            "reserve_record_id": None,
            "supplement_id": supplement["id"],
        }
