# 矿产资源开采审批调度服务

接收矿区登记、开采方案与安全核查请求，分配可过期的审批租约并核对回执。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 储量补评流程

矿区没有有效储量评估（只有草稿、有效期已过或从未报评）时，评估查询会返回缺评原因、依据和待办，经办人可发起补评后继续办理原方案。

```sh
# 评估查询：返回 valid、缺评原因（MISSING/DRAFT/EXPIRED/INCOMPLETE）、依据、待办与矿种所需证据
curl 'http://127.0.0.1:8000/api/reserve/evaluation/ZONE-GZ-005?mineral=金矿'

# 经办人只按原申请号继续核验：有效则续办原方案，无效则挂到待补评受理单（不指定取谁的报告）
curl -X POST http://127.0.0.1:8000/api/plan/4/continue

# 受理单全流程：领取、采样、补交证据、出结论、失败重派、撤回
curl -X POST http://127.0.0.1:8000/api/reserve_review/1/claim   -H 'Content-Type: application/json' -d '{"评估人":"甲"}'
curl -X POST http://127.0.0.1:8000/api/reserve_review/1/sampling -H 'Content-Type: application/json' -d '{"采样事实":"现场采样完成"}'
# 另一机构的独立正式报告：材料完整且独立确认有效后满足原申请，在办采样仅作现场回查
curl -X POST http://127.0.0.1:8000/api/reserve_review/1/formal-report -H 'Content-Type: application/json' \
  -d '{"报告编号":"RPT-1","评估机构":"国家地质评审中心","有效期":"2026-12-07至2031-12-06","完整材料":["地质勘查报告","资源储量核实报告","评审备案证明","压覆矿产评估说明"]}'
# 评估人指引：本次补评还能否出具用于原方案的结论
curl http://127.0.0.1:8000/api/reserve_review/1/guidance
```

规则要点：

- 无材料（MISSING）与材料过期（EXPIRED）返回不同原因代码与依据，草稿（DRAFT）单列。
- 同一申请不得同时存在两份有效批准：正式报告满足后，在办补评不能再出具批准结论，只能作现场回查。
- 补评失败可在原方案重试并自动重派；同一轮重试不得重复派给同一评估人员。
- 暂缺材料不能以零产能/占位产能确认新方案；补评受理单按矿种核对所缺证据，到齐后按原申请号继续处理。
- 撤回补评受理单不改变原方案待办归属，之后可重新发起补评。

