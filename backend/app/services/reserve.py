"""储量评估领域服务：评估有效性判定、缺评原因、矿种证据清单与确认守卫。"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.config import current_date
from app.services.base import BaseModuleService
from app.store import store

# 缺评原因代码：无材料与材料过期必须使用不同依据。
REASON_MISSING = "MISSING"          # 从未报评 / 无任何资料
REASON_DRAFT = "DRAFT"              # 只有草稿，未形成有效评估
REASON_EXPIRED = "EXPIRED"          # 曾有评估但有效期已过
REASON_INCOMPLETE = "INCOMPLETE"    # 有记录但关键材料不完整

REASON_TEXT = {
    REASON_MISSING: "无有效资料：该矿区从未报送储量评估",
    REASON_DRAFT: "无有效资料：现有储量评估仅为草稿，尚未提交确认",
    REASON_EXPIRED: "无有效资料：现有储量评估有效期已过",
    REASON_INCOMPLETE: "无有效资料：储量评估关键材料不完整",
}

# 各矿种报评必须到齐的证据；未列明矿种适用默认清单。
EVIDENCE_BY_MINERAL: dict[str, list[str]] = {
    "无烟煤": ["资源储量核实报告", "评审意见书", "储量评审备案证明"],
    "烟煤": ["资源储量核实报告", "评审意见书", "储量评审备案证明"],
    "钼矿": ["地质勘查报告", "资源储量核实报告", "评审备案证明"],
    "钒钛磁铁矿": ["地质勘查报告", "资源储量核实报告", "评审备案证明"],
    "铁矿": ["地质勘查报告", "资源储量核实报告", "评审备案证明"],
    "铜矿": ["地质勘查报告", "资源储量核实报告", "评审备案证明"],
    "金矿": ["地质勘查报告", "资源储量核实报告", "评审备案证明", "压覆矿产评估说明"],
}
DEFAULT_EVIDENCE = ["资源储量核实报告", "评审意见书", "储量评审备案证明"]

_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


class ReserveService(BaseModuleService):
    MODULE = "reserve"
    ENTITY = "储量评估"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["矿区编号", "矿种", "探明储量", "可采储量", "评估日期", "评估机构", "有效期"]
    REQUIRED_FIELDS = ["矿区编号", "矿种", "探明储量"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交储量评估": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------------ 证据
    def evidence_required(self, mineral: str) -> list[str]:
        """返回该矿种报评所需的全部证据（用于补评受理时核对所缺证据）。"""
        mineral = str(mineral or "").strip()
        return list(EVIDENCE_BY_MINERAL.get(mineral, DEFAULT_EVIDENCE))

    # ------------------------------------------------------------- 日期与效力
    @staticmethod
    def _validity_end(row: dict[str, Any]) -> date | None:
        match = _DATE_RE.findall(str(row.get("有效期", "")))
        if not match:
            return None
        return date.fromisoformat(match[-1])

    def _is_expired(self, row: dict[str, Any]) -> bool:
        end = self._validity_end(row)
        return end is not None and end < current_date()

    def _is_effective(self, row: dict[str, Any]) -> bool:
        """只有已确认、有效期可识别且未届满的记录才是有效批准。"""
        if row.get("status") != "已确认":
            return False
        end = self._validity_end(row)
        return end is not None and end >= current_date()

    def records_for_zone(self, zone_no: str) -> list[dict[str, Any]]:
        return [row for row in store.rows(self.MODULE) if row.get("矿区编号") == zone_no]

    def valid_record(self, zone_no: str) -> dict[str, Any] | None:
        """返回该矿区当前有效的评估记录；没有有效记录时返回 None。"""
        effective = [row for row in self.records_for_zone(zone_no) if self._is_effective(row)]
        if not effective:
            return None
        return max(effective, key=lambda row: int(row.get("id", 0)))

    # ------------------------------------------------------------- 缺评查询
    def evaluate_zone(self, zone_no: str, mineral: str = "") -> dict[str, Any]:
        """评估查询：返回是否存在有效评估，以及缺评原因、依据和待办。"""
        mineral = str(mineral or "").strip()
        rows = self.records_for_zone(zone_no)
        evidence = self.evidence_required(mineral)
        today = current_date().isoformat()

        def result(reason: str, basis: str, todo: str,
                   current: dict[str, Any] | None = None) -> dict[str, Any]:
            return {
                "矿区编号": zone_no,
                "矿种": mineral,
                "valid": reason == "",
                "reason": reason,
                "reason_text": REASON_TEXT.get(reason, ""),
                "basis": basis,
                "todo": todo,
                "evidence_required": evidence,
                "current_record": current,
                "query_date": today,
            }

        if not rows:
            return result(
                REASON_MISSING,
                "无任何储量评估记录（从未报评）",
                f"发起补评：按矿种「{mineral or '未知'}」补齐{ '、'.join(evidence) }后重新报评，再继续原申请",
            )

        effective = [row for row in rows if self._is_effective(row)]
        if effective:
            current = max(effective, key=lambda row: int(row.get("id", 0)))
            return result("", f"评估记录{current['id']}在有效期内", "无需补评，可继续办理原方案", current)

        expired = [
            row for row in rows
            if row.get("status") in ("已确认", "待确认") and self._is_expired(row)
        ]
        if expired:
            row = max(expired, key=lambda item: int(item.get("id", 0)))
            end = self._validity_end(row)
            return result(
                REASON_EXPIRED,
                f"评估记录{row['id']}有效期至{end.isoformat() if end else '未知'}，已于{today}届满",
                "发起补评：现有评估有效期已过，须重新采样评估并提交在有效期内的报告后继续原申请",
                row,
            )

        drafts = [
            row for row in rows
            if row.get("status") in ("草稿", "待确认")
        ]
        if drafts:
            row = max(drafts, key=lambda item: int(item.get("id", 0)))
            status = row.get("status")
            return result(
                REASON_DRAFT,
                f"评估记录{row['id']}处于{status}状态，未完成确认，不产生有效效力",
                "发起补评：完成该评估的提交确认，或重新报评有效材料后继续原申请",
                row,
            )

        return result(
            REASON_INCOMPLETE,
            "现有记录无法认定为有效评估（已撤回或关键材料不全）",
            f"发起补评：补齐{ '、'.join(evidence) }及有效期限后重新报评，再继续原申请",
        )

    # ------------------------------------------------------------- 确认守卫
    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "提交储量评估":
            if self._validity_end(entry) is None:
                return None, "无法确认：有效期缺失或格式无效，不能作为有效评估批准"
            if self._is_expired(entry):
                return None, "无法确认：该评估有效期已过，应发起补评而不是确认过期材料"
            existing = self.valid_record(str(entry.get("矿区编号", "")))
            if existing is not None and int(existing.get("id", 0)) != entry_id:
                return None, (
                    f"无法确认：矿区{entry.get('矿区编号')}已有有效评估记录{existing['id']}，"
                    "同一申请不得同时存在两份有效批准"
                )
        return super()._run_action(entry_id, action)
