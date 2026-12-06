# 古籍数字化修复管理平台

图书馆登记古籍、管理修复工序与扫描批次，追踪每册从入库到数字化的全流程。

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
| 古籍登记 | `book` | 古籍 | 书名、著者、版本年代 |
| 修复工序 | `restore` | 修复单 | 古籍编号、损坏描述、修复方案 |
| 纸页检测 | `paper_test` | 检测记录 | 古籍编号、页号、纤维成分 |
| 扫描批次 | `scan_batch` | 扫描批 | 古籍编号、扫描页数、分辨率 |
| 版本比对 | `version_diff` | 比对记录 | 古籍编号、对照版本、异文条数 |
| 库房管理 | `storage` | 库房位置 | 库房编号、架号、层号 |
| 调阅记录 | `lend` | 调阅单 | 古籍编号、调阅人、调阅目的 |
| 专家鉴定 | `expert` | 鉴定单 | 古籍编号、鉴定领域、指派专家 |
| 损坏报告 | `damage` | 损坏记录 | 古籍编号、损坏类型、发现日期 |
| 数字发布 | `publish` | 数字版本 | 古籍编号、文件大小、开放范围 |
| 编目扩展 | `catalog` | 编目条目 | 古籍编号、分类号、主题词 |
| 读者反馈 | `feedback` | 反馈记录 | 古籍编号、反馈内容、反馈人 |
| 经费项目 | `grant` | 项目档案 | 项目名称、经费来源、金额 |
| 展览策划 | `exhibit` | 展览活动 | 展览主题、展品数量、开展日期 |
| 保险登记 | `insurance` | 保险单 | 古籍编号、保险公司、保额 |
| 释读记录 | `transcript` | 释读稿 | 古籍编号、原文段落、释读结果 |
| 温湿度监控 | `temp_monitor` | 环境数据 | 库房编号、记录时间、温度 |
| 缩微拍摄 | `microfilm` | 缩微胶卷 | 古籍编号、胶卷编号、拍摄帧数 |
| 装帧修复 | `bind_repair` | 装帧记录 | 古籍编号、装帧类型、修复材料 |
| 应急方案 | `emergency` | 应急记录 | 方案名称、适用场景、演练日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 展品调换（批量调换核对单）

展览活动在通用「展品数量」之外，新增**逐件展品清单**与**批量展品调换**能力，
实现位于 `backend/app/services/exhibit_swap.py` 与 `backend/app/routers/exhibit_swap.py`，
前端入口为展览策划页内嵌的 `frontend/src/views/exhibit/ExhibitSwapPanel.vue`
（独立路由 `/exhibit-swap`）与保险登记页内嵌的
`frontend/src/views/insurance/InsuranceSwapPanel.vue`。

核心业务规则：

- 策展人多选被换出展品、为每件指定替补实物，**一次提交整组**，生成一张
  「展品调换核对单」（单号 `THD-YYYYMMDD-####`），单内按册保留明细与办理记录。
- 每条明细逐条核对：被换出/替补各自的保单、实际展位、原入展事实、实物去向与暂存保管人。
- **已实际布展的实物保留原入展事实**；只有完成「撤展交接」（登记接收人与去向）后，
  替补才能占用同一展位。
- 替补必须使用**其本人古籍编号名下、已确认且覆盖余下展期**（调换日 → 展览结束日）的保单；
  原展品保单随原册，**不能直接挪给替补册**。保险工作台按核对单为替补册登记
  「余下展期覆盖」（写入 `insurance` 模块并关联调换单号/明细，幂等不重复）。
- 批量单**分册办理**：乙→丁因展位冲突受阻不影响丙→戊独立办结；
  重复提交同一整组或调用恢复接口幂等返回原单，**不重复产生调换单**；
  取消整单只终止本单未办结明细，已办结果保留，未选展品（如甲本）不受影响。
- 替补实物状态机：`候选在册 / 已送达领取处 → 已接收暂存（登记保管人）→ 已布展`；
  **暂存签收不等于布展**。

种子场景（展览 id=1，2026-10-01 ~ 2027-01-31）：清单含甲（BK-0001，已布展 A-01）、
乙（BK-0002，已布展 A-02 未撤展，保单 POL-2026-YI-02）、丙（BK-0003，已选待布展 A-03）、
丁（BK-0005，已送达领取处，自有保单 POL-2026-DING-05 已生效并覆盖至 2027-02-28）、
戊（BK-0006，已送达领取处，保单 POL-2026-WU-06 覆盖至 2027-01-31）。

主要接口（均返回 JSON，业务失败为 HTTP 200 + `{ok:false,message}`）：

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/exhibit/{id}/items` | 逐件展品清单、计数与当前实物口径 |
| `POST /api/exhibit/{id}/items` | 补录在展展品/替补实物 |
| `POST /api/exhibit/{id}/swap-orders` | 整组提交生成核对单；body `{selections:[{被换出,替补}|{outgoing_item_id,replacement_item_id}]}`，同组重复提交幂等返回原单 |
| `GET /api/exhibit/swap-orders[?exhibition_id=]` / `GET /api/exhibit/swap-orders/{ref}` | 核对单列表/完整逐条核对视图 |
| `POST /api/exhibit/swap-orders/{id}/resume` | 恢复原请求（不重复建单） |
| `POST /api/exhibit/swap-orders/{id}/cancel` | 取消整单（仅本单未办结明细） |
| `POST /api/exhibit/swap-orders/{id}/lines/{no}/actions` | 明细动作：`接收暂存`、`撤展交接`、`替补布展`、`核对保单`、`办理保险覆盖`、`取消明细` |
| `.../lines/{no}/receive`、`/withdraw`、`/install`、`/cover` | 上述动作的语义化快捷路径 |
| `GET /api/insurance/swap-checklist` | 保险工作台视角的替补册保单与余下展期核对 |
| `POST /api/insurance/swap-cover` | 按核对单为一条替补明细登记余下展期覆盖（幂等） |
| `POST /api/insurance/swap-cover-all` | 批量办理所有保单通过且未覆盖的明细 |
| `/api/exhibit-swap/orders...`、`/api/exhibit_swap/orders...`、`POST /api/exhibit/{id}/swap` | 兼容性别名路径 |

回归测试：`cd backend && .venv/bin/python -m pytest tests -q`
（含 `tests/test_exhibit_swap.py` 的题目全场景与 28 项全量测试）；
前端类型检查与构建：`cd frontend && npm run build`。
