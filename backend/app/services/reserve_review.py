"""待补评受理单领域服务。

覆盖储量缺评后的补评受理全流程：
- 受理单与原申请（开采方案）绑定，待办归属始终留在原方案；
- 评估人领取、现场采样、出具结论；失败后可在原方案重试并重派；
- 另一机构的独立正式报告可单独登记，系统据此判断同一申请是否已被满足；
- 同一申请只允许一份有效批准；同一轮补评重试不得重复派给同一评估人员。
"""
from __future__ import annotations

from typing import Any

from app.config import current_date
from app.services.base import BaseModuleService
from app.store import store


def _service_for(module: str):
    # 惰性导入，避免 services 包初始化期间的循环导入。
    from app.services import service_for
    return service_for(module)

# 补评受理单状态
ST_DRAFT = "草稿"
ST_WAITING = "待领取"
ST_CLAIMED = "已领取"
ST_SAMPLED = "已采样待结论"
ST_FORMAL = "正式报告已满足"
ST_DONE = "已完成"
ST_FAILED = "补评失败"
ST_WITHDRAWN = "已撤回"

OPEN_STATUSES = (ST_DRAFT, ST_WAITING, ST_CLAIMED, ST_SAMPLED, ST_FAILED)


class ReserveReviewService(BaseModuleService):
    MODULE = "reserve_review"
    ENTITY = "待补评受理单"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["受理单号", "矿区编号", "矿种", "原申请号", "缺评原因", "评估人", "状态"]
    REQUIRED_FIELDS = ["受理单号", "矿区编号", "矿种", "原申请号"]
    STATUS_ORDER = [
        ST_DRAFT, ST_WAITING, ST_CLAIMED, ST_SAMPLED,
        ST_FORMAL, ST_DONE, ST_FAILED, ST_WITHDRAWN,
    ]
    ACTION_RULES = {
        "提交确认": ST_WAITING,
        "撤回受理单": ST_WITHDRAWN,
    }
    NEGATIVE_ACTIONS = ["撤回受理单"]

    # ------------------------------------------------------------ 查询辅助
    def open_for_zone(self, zone_no: str) -> dict[str, Any] | None:
        """该矿区当前在办（未完成/未撤回）的补评受理单。"""
        rows = store.rows(self.MODULE)
        matches = [
            row for row in rows
            if row.get("矿区编号") == zone_no and row.get("状态") in OPEN_STATUSES
        ]
        return max(matches, key=lambda row: int(row.get("id", 0)), default=None)

    def guidance(self, review_id: int) -> dict[str, Any]:
        """评估人指引：本次补评还能否出具用于原方案的结论，或已被正式报告满足。"""
        entry = store.find(self.MODULE, review_id)
        if entry is None:
            return {"ok": False, "message": f"受理单 {review_id} 不存在或已归档"}
        reserve = _service_for("reserve")
        valid = reserve.valid_record(str(entry.get("矿区编号", "")))
        if valid is not None:
            return {
                "ok": True,
                "受理单号": entry.get("受理单号"),
                "评估人": entry.get("评估人"),
                "状态": entry.get("状态"),
                "can_issue_conclusion": False,
                "satisfied_by_formal_report": True,
                "satisfying_record_id": valid.get("id"),
                "message": (
                    f"原申请{entry.get('原申请号')}已由正式评估报告（记录{valid['id']}）"
                    "独立确认并满足，同一申请不得再出具第二份有效批准；"
                    "本次现场采样事实仅作现场回查，不再出具用于原方案的批准结论"
                ),
            }
        if entry.get("状态") in (ST_CLAIMED, ST_SAMPLED, ST_WAITING, ST_FAILED):
            return {
                "ok": True,
                "受理单号": entry.get("受理单号"),
                "评估人": entry.get("评估人"),
                "状态": entry.get("状态"),
                "can_issue_conclusion": entry.get("状态") == ST_SAMPLED,
                "satisfied_by_formal_report": False,
                "satisfying_record_id": None,
                "message": (
                    "原申请尚无有效评估，本次补评仍可继续：完成现场采样并审核通过后，"
                    "可出具用于原方案的储量评估结论"
                    if entry.get("状态") == ST_SAMPLED
                    else "原申请尚无有效评估，请先领取并完成现场采样，再出具补评结论"
                ),
            }
        return {
            "ok": True,
            "受理单号": entry.get("受理单号"),
            "评估人": entry.get("评估人"),
            "状态": entry.get("状态"),
            "can_issue_conclusion": False,
            "satisfied_by_formal_report": False,
            "satisfying_record_id": None,
            "message": f"受理单当前状态为{entry.get('状态')}，不能出具补评结论",
        }

    # ------------------------------------------------------------ 受理建档
    def create_supplement(
        self, *, zone_no: str, mineral: str, source_application: str,
        reason: str = "", provided_evidence: list[str] | None = None,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            zone_no = str(zone_no or "").strip()
            mineral = str(mineral or "").strip()
            source_application = str(source_application or "").strip()
            missing = [
                name for name, value in (
                    ("矿区编号", zone_no), ("矿种", mineral), ("原申请号", source_application),
                ) if not value
            ]
            if missing:
                return None, [f"缺少必填字段：{name}" for name in missing]

            existing = self.open_for_zone(zone_no)
            if existing is not None:
                return None, [
                    f"矿区{zone_no}已有在办补评受理单{existing['受理单号']}（状态{existing['状态']}），"
                    "不得重复发起；补评失败可在原方案重试"
                ]

            reserve = _service_for("reserve")
            required = reserve.evidence_required(mineral)
            provided = [str(item).strip() for item in (provided_evidence or []) if str(item).strip()]
            absent = [item for item in required if item not in provided]

            rows = store.rows(self.MODULE)
            entry: dict[str, Any] = {
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                "受理单号": f"BR-{zone_no}-{current_date().strftime('%Y%m%d')}",
                "矿区编号": zone_no,
                "矿种": mineral,
                "原申请号": source_application,
                "缺评原因": reason,
                "状态": ST_WAITING,
                "status": ST_WAITING,
                "pending": True,
                "abnormal": False,
                "评估人": "",
                "派发轮次": 1,
                "历任评估人": [],
                "已交证据": provided,
                "缺失证据": absent,
                "所需证据": required,
                "采样记录": "",
                "正式报告编号": "",
                "关联评估记录": None,
                "创建日期": current_date().isoformat(),
            }
            # 同号保护：极端情况下同日重复受理追加序号。
            if any(row.get("受理单号") == entry["受理单号"] for row in rows):
                entry["受理单号"] = f"{entry['受理单号']}-{entry['id']}"
            rows.append(entry)
            return dict(entry), []

    # ------------------------------------------------------------ 领取与采样
    def claim(self, review_id: int, assessor: str) -> tuple[dict[str, Any] | None, str]:
        assessor = str(assessor or "").strip()
        if not assessor:
            return None, "评估人不能为空"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, review_id)
            if entry is None:
                return None, f"受理单 {review_id} 不存在或已归档"
            if entry.get("状态") == ST_CLAIMED or entry.get("状态") == ST_SAMPLED:
                if entry.get("评估人") == assessor:
                    return entry, f"受理单已由{assessor}领取，无需重复领取"
                return None, (
                    f"受理单已被评估人{entry.get('评估人')}领取并在办，"
                    "请等待其交回或由系统重派，不能重复领取"
                )
            if entry.get("状态") not in (ST_WAITING, ST_FAILED):
                return None, f"受理单当前状态为{entry.get('状态')}，不可领取"
            # 同一轮补评重试不能重复派给同一评估人员。
            if assessor in entry.get("历任评估人", []):
                return None, (
                    f"评估人{assessor}已承担过本受理单第{entry.get('派发轮次')}轮补评，"
                    "同一轮重试不得重复派给同一评估人员，请改派其他评估人"
                )
            entry["评估人"] = assessor
            history = list(entry.get("历任评估人", []))
            if assessor not in history:
                history.append(assessor)
            entry["历任评估人"] = history
            entry["状态"] = ST_CLAIMED
            entry["status"] = ST_CLAIMED
            entry["abnormal"] = False
            entry["pending"] = True
            return entry, f"受理单{entry['受理单号']}已由{assessor}领取"

    def submit_sampling(self, review_id: int, sampling_fact: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, review_id)
            if entry is None:
                return None, f"受理单 {review_id} 不存在或已归档"
            if entry.get("状态") != ST_CLAIMED:
                return None, f"仅已领取的受理单可提交现场采样，当前状态为{entry.get('状态')}"
            if not str(sampling_fact or "").strip():
                return None, "现场采样事实不能为空"
            entry["采样记录"] = str(sampling_fact).strip()
            entry["状态"] = ST_SAMPLED
            entry["status"] = ST_SAMPLED
            entry["pending"] = True
            return entry, "现场采样已交回，等待审核并出具补评结论"

    # ------------------------------------------------------------ 正式报告
    def register_formal_report(
        self, review_id: int, report_no: str, agency: str,
        validity: str, evidence: list[str] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        report_no = str(report_no or "").strip()
        agency = str(agency or "").strip()
        validity = str(validity or "").strip()
        if not report_no or not agency or not validity:
            return None, "正式报告编号、评估机构和有效期均不能为空"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, review_id)
            if entry is None:
                return None, f"受理单 {review_id} 不存在或已归档"
            if entry.get("状态") in (ST_DONE, ST_FORMAL, ST_WITHDRAWN):
                return None, f"受理单已处于{entry.get('状态')}，不能再登记正式报告"

            reserve = _service_for("reserve")
            required = list(entry.get("所需证据") or reserve.evidence_required(entry.get("矿种", "")))
            provided = [str(item).strip() for item in (evidence or []) if str(item).strip()]
            absent = [item for item in required if item not in provided]
            if absent:
                return None, f"正式报告材料不完整，尚缺：{'、'.join(absent)}"

            zone_no = str(entry.get("矿区编号", ""))
            if reserve.valid_record(zone_no) is not None:
                return None, (
                    f"矿区{zone_no}已存在有效评估，同一申请不得同时给两份有效批准，"
                    "该正式报告不能重复登记为有效批准"
                )

            created, missing = reserve.create_entry({
                "矿区编号": zone_no,
                "矿种": entry.get("矿种", ""),
                "探明储量": "以正式报告为准",
                "可采储量": "以正式报告为准",
                "评估日期": current_date().isoformat(),
                "评估机构": agency,
                "有效期": validity,
            })
            if missing:
                return None, f"正式报告登记失败，缺少字段：{'、'.join(missing)}"
            confirmed, message = reserve.run_action(int(created["id"]), "提交储量评估")
            if confirmed is None:
                return None, f"正式报告未通过有效性确认：{message}"

            entry["正式报告编号"] = report_no
            entry["已交证据"] = provided
            entry["缺失证据"] = []
            entry["关联评估记录"] = confirmed["id"]
            entry["状态"] = ST_FORMAL
            entry["status"] = ST_FORMAL
            # 原申请已被正式报告满足，受理单不再是待办；现场采样只保留为回查事实。
            entry["pending"] = False
            entry["abnormal"] = False
            return entry, (
                f"正式报告{report_no}已独立确认有效（评估记录{confirmed['id']}），"
                f"原申请{entry.get('原申请号')}已满足；在办采样事实仅作现场回查"
            )

    # ------------------------------------------------------------ 结论与失败
    def submit_evidence(self, review_id: int, evidence: list[str]) -> tuple[dict[str, Any] | None, str]:
        """补交补评材料：按该矿种所需证据核对，到齐后清空缺件清单。"""
        items = [str(item).strip() for item in (evidence or []) if str(item).strip()]
        if not items:
            return None, "补交证据不能为空"
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, review_id)
            if entry is None:
                return None, f"受理单 {review_id} 不存在或已归档"
            if entry.get("状态") in (ST_DONE, ST_FORMAL, ST_WITHDRAWN):
                return None, f"受理单已处于{entry.get('状态')}，不能补交证据"
            provided = list(entry.get("已交证据", []))
            for item in items:
                if item not in provided:
                    provided.append(item)
            required = list(entry.get("所需证据", []))
            absent = [item for item in required if item not in provided]
            entry["已交证据"] = provided
            entry["缺失证据"] = absent
            if absent:
                return entry, f"证据尚未到齐，仍缺：{'、'.join(absent)}"
            return entry, "补评所需证据已全部到齐，可出具用于原方案的结论"

    def issue_conclusion(self, review_id: int, conclusion: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, review_id)
            if entry is None:
                return None, f"受理单 {review_id} 不存在或已归档"
            reserve = _service_for("reserve")
            zone_no = str(entry.get("矿区编号", ""))
            # 互斥优先：原申请已被正式报告满足时，明确告知只能作现场回查。
            if reserve.valid_record(zone_no) is not None:
                return None, (
                    "原申请已由正式报告满足，同一申请不得再出具第二份有效批准，"
                    "本次采样事实仅作现场回查"
                )
            if entry.get("状态") != ST_SAMPLED:
                return None, (
                    f"仅已完成现场采样的受理单可出具结论，当前状态为{entry.get('状态')}"
                )
            if entry.get("缺失证据"):
                return None, (
                    "补评证据尚未到齐，尚缺："
                    f"{'、'.join(entry['缺失证据'])}；不能出具用于原方案的结论"
                )
            created, missing = reserve.create_entry({
                "矿区编号": zone_no,
                "矿种": entry.get("矿种", ""),
                "探明储量": str(conclusion or "补评结论待量化"),
                "可采储量": "以补评结论为准",
                "评估日期": current_date().isoformat(),
                "评估机构": f"补评评估人：{entry.get('评估人', '')}",
                "有效期": f"{current_date().isoformat()}至{current_date().replace(year=current_date().year + 3).isoformat()}",
            })
            if missing:
                return None, f"结论落库失败，缺少字段：{'、'.join(missing)}"
            confirmed, message = reserve.run_action(int(created["id"]), "提交储量评估")
            if confirmed is None:
                return None, f"补评结论未通过有效性确认：{message}"

            entry["关联评估记录"] = confirmed["id"]
            entry["状态"] = ST_DONE
            entry["status"] = ST_DONE
            entry["pending"] = False
            entry["abnormal"] = False
            return entry, f"补评结论已出具并确认（评估记录{confirmed['id']}），可继续办理原方案"

    def mark_failed(self, review_id: int, reason: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, review_id)
            if entry is None:
                return None, f"受理单 {review_id} 不存在或已归档"
            if entry.get("状态") not in (ST_CLAIMED, ST_SAMPLED):
                return None, f"仅在办受理单可标记补评失败，当前状态为{entry.get('状态')}"
            entry["失败原因"] = str(reason or "补评未通过").strip()
            entry["状态"] = ST_FAILED
            entry["status"] = ST_FAILED
            entry["pending"] = True
            entry["abnormal"] = True
            return entry, "补评失败：可在原方案重试，系统将重派给其他评估人员"

    def redispatch(self, review_id: int) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, review_id)
            if entry is None:
                return None, f"受理单 {review_id} 不存在或已归档"
            if entry.get("状态") != ST_FAILED:
                return None, f"仅补评失败的受理单可重派，当前状态为{entry.get('状态')}"
            previous = entry.get("评估人", "")
            entry["评估人"] = ""
            entry["派发轮次"] = int(entry.get("派发轮次", 1)) + 1
            entry["状态"] = ST_WAITING
            entry["status"] = ST_WAITING
            entry["pending"] = True
            entry["abnormal"] = False
            return entry, (
                f"受理单已重新派发（第{entry['派发轮次']}轮），待办仍归属原申请"
                f"{entry.get('原申请号')}；{previous}本轮不得再次领取"
            )

    # ------------------------------------------------------------ 撤回
    def withdraw(self, review_id: int) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, review_id)
            if entry is None:
                return None, f"受理单 {review_id} 不存在或已归档"
            if entry.get("状态") in (ST_DONE, ST_FORMAL, ST_WITHDRAWN):
                return None, f"受理单已处于{entry.get('状态')}，不能撤回"
            entry["状态"] = ST_WITHDRAWN
            entry["status"] = ST_WITHDRAWN
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, f"受理单{entry.get('受理单号')}已撤回，原申请待办保持不变"
