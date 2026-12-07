"""储量补评流程：缺评原因、受理单生命周期、原方案续办与互斥规则。"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


class ReserveReviewTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            "WORKBENCH_DB": str(Path(temp) / "workbench.sqlite3"),
            "WORKBENCH_DATE": "2026-12-07",
        }))
        # 在设置好环境变量后再导入，保证 store 使用临时库。
        from app.services import service_for
        self.reserve = service_for("reserve")
        self.review = service_for("reserve_review")
        self.plan = service_for("plan")
        self.zone = service_for("zone")
        self.service_for = service_for

    def _zone(self, zone_no="ZONE-TS-001", mineral="金矿"):
        entry, missing = self.zone.create_entry({
            "矿区编号": zone_no, "矿区名称": "测试矿区", "矿种": mineral,
        })
        self.assertFalse(missing)
        return entry

    def _plan(self, zone_no, plan_no, capacity="30万吨/年", mineral="金矿"):
        entry, missing = self.plan.create_entry({
            "矿区编号": zone_no, "方案编号": plan_no, "开采方式": "地下开采",
            "设计产能": capacity, "矿种": mineral,
        })
        self.assertFalse(missing)
        return entry

    # ------------------------------------------------------------ 1. 缺评原因
    def test_missing_and_expired_have_distinct_basis(self):
        # 从未报评
        self._zone("ZONE-TS-100")
        never = self.reserve.evaluate_zone("ZONE-TS-100", "金矿")
        self.assertFalse(never["valid"])
        self.assertEqual(never["reason"], "MISSING")
        self.assertIn("从未报评", never["basis"])
        self.assertTrue(never["todo"])
        self.assertIn("压覆矿产评估说明", never["evidence_required"])

        # 材料已过期：依据必须不同（构造一份历史上已确认、如今届满的评估）
        self._zone("ZONE-TS-101", "铜矿")
        from app.store import store as _store
        with _store.edit("reserve"):
            rows = _store.rows("reserve")
            rows.append({
                "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                "status": "已确认", "pending": False, "abnormal": False,
                "矿区编号": "ZONE-TS-101", "矿种": "铜矿", "探明储量": "10万吨",
                "可采储量": "6万吨", "评估日期": "2024-01-01",
                "评估机构": "某勘查院", "有效期": "2024-01-01至2025-12-31",
            })
        expired = self.reserve.evaluate_zone("ZONE-TS-101", "铜矿")
        self.assertEqual(expired["reason"], "EXPIRED")
        self.assertIn("2025-12-31", expired["basis"])
        self.assertIn("届满", expired["basis"])
        self.assertNotEqual(never["basis"], expired["basis"])
        self.assertNotEqual(never["reason"], expired["reason"])

    def test_draft_only_zone_is_reported_with_todo(self):
        self._zone("ZONE-TS-102", "铜矿")
        draft, _ = self.reserve.create_entry({
            "矿区编号": "ZONE-TS-102", "矿种": "铜矿", "探明储量": "5万吨",
            "有效期": "2026-12-01至2031-11-30",
        })
        self.assertEqual(draft["status"], "草稿")
        result = self.reserve.evaluate_zone("ZONE-TS-102", "铜矿")
        self.assertEqual(result["reason"], "DRAFT")
        self.assertIn("草稿", result["basis"])
        self.assertTrue(result["todo"])

    # ------------------------------------------------------------ 2. 发起补评后继续
    def test_continue_creates_supplement_and_resumes_when_complete(self):
        self._zone("ZONE-TS-200")
        plan = self._plan("ZONE-TS-200", "PLAN-TS-200")

        outcome = self.plan.continue_application(plan["id"])
        self.assertFalse(outcome["ok"])
        supplement_id = outcome["supplement_id"]
        self.assertIsNotNone(supplement_id)
        review = self.review.get_entry(supplement_id)
        self.assertEqual(review["状态"], "待领取")
        self.assertEqual(review["原申请号"], "PLAN-TS-200")
        # 同一申请重复继续不得重复建单。
        again = self.plan.continue_application(plan["id"])
        self.assertEqual(again["supplement_id"], supplement_id)

        # 领取 -> 采样 -> 证据到齐 -> 出结论
        self.review.claim(supplement_id, "评估员乙")
        self.review.submit_sampling(supplement_id, "钻孔采样完成，品位正常")
        required = self.reserve.evidence_required("金矿")
        filled, ev_msg = self.review.submit_evidence(supplement_id, required)
        self.assertEqual(filled["缺失证据"], [])
        done, msg = self.review.issue_conclusion(supplement_id, "金金属量2.1吨")
        self.assertIsNotNone(done, msg)
        self.assertEqual(done["状态"], "已完成")

        # 评估到齐后继续处理原申请
        resumed = self.plan.continue_application(plan["id"])
        self.assertTrue(resumed["ok"], resumed["message"])
        self.assertEqual(resumed["plan"]["status"], "已确认")

    # ------------------------------------------------------------ 3. 甲的场景
    def test_concurrent_formal_report_satisfies_application_and_guides_assessor(self):
        self._zone("ZONE-TS-300")
        plan = self._plan("ZONE-TS-300", "PLAN-TS-300")
        outcome = self.plan.continue_application(plan["id"])
        rid = outcome["supplement_id"]

        # 甲已领取并完成现场采样，尚未出结论
        self.review.claim(rid, "甲")
        self.review.submit_sampling(rid, "甲的现场采样记录")
        self.assertEqual(self.review.get_entry(rid)["状态"], "已采样待结论")

        # 另一机构提交完整材料且独立确认有效的正式报告
        evidence = self.reserve.evidence_required("金矿")
        formal, msg = self.review.register_formal_report(
            rid, "RPT-FORMAL-1", "独立地质勘查机构",
            "2026-12-07至2031-12-06", evidence)
        self.assertIsNotNone(formal, msg)
        self.assertEqual(formal["状态"], "正式报告已满足")

        # 甲必须能获知：不能再出具用于原方案的结论，现场事实只作回查
        guide = self.review.guidance(rid)
        self.assertFalse(guide["can_issue_conclusion"])
        self.assertTrue(guide["satisfied_by_formal_report"])
        self.assertIn("现场回查", guide["message"])

        # 甲强行出结论必须被拒绝，避免同一申请两份有效批准
        blocked, message = self.review.issue_conclusion(rid, "甲的补评结论")
        self.assertIsNone(blocked)
        self.assertIn("有效批准", message)
        self.assertIn("现场回查", message)

        # 原申请由正式报告满足，审核员继续办原方案
        resumed = self.plan.continue_application(plan["id"])
        self.assertTrue(resumed["ok"])
        self.assertEqual(resumed["reserve_record_id"], formal["关联评估记录"])

    # ------------------------------------------------------------ 4. 不得两份有效批准
    def test_cannot_confirm_second_effective_reserve(self):
        self._zone("ZONE-TS-400", "铜矿")
        first, _ = self.reserve.create_entry({
            "矿区编号": "ZONE-TS-400", "矿种": "铜矿", "探明储量": "10万吨",
            "有效期": "2026-10-01至2031-09-30",
        })
        ok, msg = self.reserve.run_action(first["id"], "提交储量评估")
        self.assertIsNotNone(ok)

        second, _ = self.reserve.create_entry({
            "矿区编号": "ZONE-TS-400", "矿种": "铜矿", "探明储量": "12万吨",
            "有效期": "2026-11-01至2031-10-31",
        })
        blocked, message = self.reserve.run_action(second["id"], "提交储量评估")
        self.assertIsNone(blocked)
        self.assertIn("两份有效批准", message)

    # ------------------------------------------------------------ 5. 零产能占位
    def test_zero_capacity_cannot_confirm_plan_with_missing_material(self):
        self._zone("ZONE-TS-500")
        plan = self._plan("ZONE-TS-500", "PLAN-TS-500", capacity="0")
        blocked, message = self.plan.run_action(plan["id"], "提交开采方案")
        self.assertIsNone(blocked)
        self.assertIn("零产能", message)

        plan2 = self._plan("ZONE-TS-500", "PLAN-TS-501", capacity="待确认")
        blocked2, message2 = self.plan.run_action(plan2["id"], "提交开采方案")
        self.assertIsNone(blocked2)
        self.assertIn("零产能", message2)

    # ------------------------------------------------------------ 6. 失败重派
    def test_failed_supplement_redispatch_cannot_reassign_same_assessor(self):
        self._zone("ZONE-TS-600", "铜矿")
        supplement, _ = self.review.create_supplement(
            zone_no="ZONE-TS-600", mineral="铜矿",
            source_application="PLAN-TS-600", reason="EXPIRED")
        rid = supplement["id"]
        self.review.claim(rid, "评估员丙")
        self.review.submit_sampling(rid, "采样完成")
        failed, _ = self.review.mark_failed(rid, "样品化验不合格")
        self.assertEqual(failed["状态"], "补评失败")
        self.assertTrue(failed["abnormal"])

        redispatched, msg = self.review.redispatch(rid)
        self.assertEqual(redispatched["状态"], "待领取")
        self.assertEqual(redispatched["派发轮次"], 2)
        self.assertIn("PLAN-TS-600", msg)

        # 同一轮重试不能重复派给原评估人员
        blocked, message = self.review.claim(rid, "评估员丙")
        self.assertIsNone(blocked)
        self.assertIn("同一轮", message)

        # 其他评估人员可以领取
        ok, _ = self.review.claim(rid, "评估员丁")
        self.assertIsNotNone(ok)
        self.assertEqual(ok["评估人"], "评估员丁")

    # ------------------------------------------------------------ 7. 已领取不可重复领取
    def test_claimed_supplement_cannot_be_claimed_by_another_assessor(self):
        self._zone("ZONE-TS-700", "铜矿")
        supplement, _ = self.review.create_supplement(
            zone_no="ZONE-TS-700", mineral="铜矿",
            source_application="PLAN-TS-700", reason="MISSING")
        rid = supplement["id"]
        self.review.claim(rid, "甲")
        blocked, message = self.review.claim(rid, "乙")
        self.assertIsNone(blocked)
        self.assertIn("甲", message)
        # 本人重复领取是幂等的
        same, _ = self.review.claim(rid, "甲")
        self.assertEqual(same["评估人"], "甲")

    # ------------------------------------------------------------ 8. 矿种证据核对
    def test_supplement_tracks_mineral_specific_missing_evidence(self):
        self._zone("ZONE-TS-800", "金矿")
        supplement, _ = self.review.create_supplement(
            zone_no="ZONE-TS-800", mineral="金矿",
            source_application="PLAN-TS-800", reason="MISSING",
            provided_evidence=["地质勘查报告"])
        self.assertIn("压覆矿产评估说明", supplement["缺失证据"])
        self.assertNotIn("地质勘查报告", supplement["缺失证据"])
        # 证据不齐时正式报告登记被拒
        blocked, msg = self.review.register_formal_report(
            supplement["id"], "RPT-X", "机构", "2026-12-07至2031-12-06",
            ["地质勘查报告"])
        self.assertIsNone(blocked)
        self.assertIn("尚缺", msg)

    # ------------------------------------------------------------ 9. 撤回不改变原待办
    def test_withdraw_keeps_original_todo_intact(self):
        self._zone("ZONE-TS-900", "铜矿")
        plan = self._plan("ZONE-TS-900", "PLAN-TS-900")
        outcome = self.plan.continue_application(plan["id"])
        rid = outcome["supplement_id"]
        withdrawn, msg = self.review.withdraw(rid)
        self.assertEqual(withdrawn["状态"], "已撤回")
        # 原方案仍是草稿待办
        self.assertEqual(self.plan.get_entry(plan["id"])["status"], "草稿")
        # 撤回后可重新发起补评
        again = self.plan.continue_application(plan["id"])
        self.assertIsNotNone(again["supplement_id"])
        self.assertNotEqual(again["supplement_id"], rid)


if __name__ == "__main__":
    unittest.main()
