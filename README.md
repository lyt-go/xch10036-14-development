# 桥梁健康监测智能分析系统

桥梁工程师、检测技师和结构分析师共同监测桥梁健康状态，采集传感器数据，AI模型分析结构损伤趋势后按规范生成评估报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 桥梁档案 | `bridge_register` | 桥梁档案 | 桥梁编号、桥梁名称、结构类型 |
| 传感器部署 | `sensor_deploy` | 传感器档案 | 传感器编号、传感器类型、安装位置 |
| 应变数据 | `strain_data` | 应变记录 | 记录编号、传感器编号、应变值 |
| 振动数据 | `vibration_data` | 振动记录 | 记录编号、传感器编号、振动频率 |
| 位移监测 | `displacement_data` | 位移记录 | 记录编号、传感器编号、水平位移 |
| 巡检任务 | `inspection_task` | 巡检任务 | 任务编号、对应桥梁、巡检类型 |
| 病害记录 | `defect_record` | 病害记录 | 病害编号、对应桥梁、病害类型 |
| 维修方案 | `repair_plan` | 维修方案 | 方案编号、对应病害、维修工艺 |
| 荷载试验 | `load_test` | 试验记录 | 试验编号、对应桥梁、试验类型 |
| 腐蚀监测 | `corrosion_monitor` | 腐蚀记录 | 记录编号、对应桥梁、检测部位 |
| 索力监测 | `cable_force` | 索力记录 | 记录编号、对应桥梁、拉索编号 |
| 温度监测 | `temperature_monitor` | 温度记录 | 记录编号、对应桥梁、测点位置 |
| 预应力监测 | `tendon_monitor` | 预应力记录 | 记录编号、对应桥梁、钢束编号 |
| 损伤预测 | `damage_predict` | 预测结果 | 预测编号、对应桥梁、预测模型 |
| 支座监测 | `bearing_monitor` | 支座记录 | 记录编号、对应桥梁、支座编号 |
| 风振监测 | `wind_monitor` | 风振记录 | 记录编号、对应桥梁、风速值 |
| 伸缩缝监测 | `expansion_joint` | 伸缩缝记录 | 记录编号、对应桥梁、缝编号 |
| 裂缝监测 | `crack_monitor` | 裂缝记录 | 记录编号、对应桥梁、裂缝位置 |
| AI模型配置 | `ai_model_config` | 模型配置 | 模型编号、模型名称、预测目标 |
| 报告生成 | `report_generate` | 评估报告 | 报告编号、对应桥梁、报告类型 |
| 工点归并申请 | `merge_apply` | 归并申请 | 申请编号、对应桥梁、归并工点、目标方案 |
| 处置清单 | `disposal_list` | 处置清单 | 清单编号、对应申请、构件编号、承办人 |

## 工点归并与处置清单

腐蚀监测把多条维修工点（需维修的腐蚀记录）交给维修方案共同办理的链路：

1. 在 `merge_apply` 登记归并申请（`归并工点` 填腐蚀记录编号，逗号分隔；`目标方案` 填方案编号）。
2. `提交归并`：工点与申请建立关联，申请与目标方案建立关联。
3. `落入待办`：归并结果落到维修待办，按构件生成可核销的处置清单
   （同方位段的补报工点自动识别为重叠段）。生成幂等，中断重试不会新增第二份可执行安排。
4. 处置清单的签收、用料、核销、复核带承办人参数，走专属接口：

| 接口 | 说明 |
| --- | --- |
| `POST /api/merge/disposal_list/{id}/dispatch` | 调度员确认获准承办人（如 `甲,乙`） |
| `POST /api/merge/disposal_list/{id}/claim` | 承办人签领本桥实际选中的范围；重叠段不能同时发给双方 |
| `POST /api/merge/disposal_list/{id}/requisition` | 材料领用；用料事实只追加、不改写 |
| `POST /api/merge/disposal_list/{id}/expire` | 授权截止（不能再签收/开工/登记新用料） |
| `POST /api/merge/disposal_list/{id}/writeoff` | 用料核销；授权已截止仍允许完成已承诺的核销 |
| `POST /api/merge/disposal_list/{id}/start` | 独立开工 |
| `POST /api/merge/disposal_list/{id}/review` | 独立复核（各构件互不影响） |
| `POST /api/merge/disposal_list/{id}/evidence` | 补录跨段完工证据 |
| `GET /api/merge/apply/{id}/trace` | 追溯：用料由谁办完、可否直接从新单确认施工、桥缺件 |
| `POST /api/merge/repair_plan/{id}/submit_execution` | 维修端提交有权执行的一组工点，核对谁还要补录跨段完工证据 |

规则要点：承办人只领取本桥实际选中的范围；另一构件已签收的安排不计入本桥缺件；
已核销旧工点的用料事实不可擦除、仍可追查。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
