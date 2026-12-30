# 科研项目数据库全面体检与优化方案（2026-12-29）

- 性质：**只读体检 + 方案**。除本文件与同名 `.json` 外未写入任何文件；未启动采集、换装、去重、launchctl 写操作；候选集群仅在受控探测时短暂启停（净效果为零，主库 digest 探测前后一致）。
- 实测数字的机器可读版：`research_db_health_check_20261229.json`（同目录）。
- 口径对齐：12-27 统一资料库评审决定（Q1 B / Q2 A / Q5–Q7 / Q9 / Q10），见 `task_runs/20261227-db-unified-decisions/统一资料库评审决定.md`。

## 1. 结论

**数据本体健康，运行面有 3 个 P0 风险、功能面未达 Q2 口径。**

| 层 | 判定 | 一句话依据 |
| --- | --- | --- |
| 数据本体 | ✅ 健康 | `candidate_full_1` 6,418 身份 / digest `1f0f497b…` 与 12-22 换装回执一致；`_2` 双放一致；190/190 测试通过；账本 163/163 零偏差；9/9 输入与 17 封存批次哈希零偏差；8790 预览在线 6,418 卡 / 7 源 |
| 运行面 | ⚠️ 3 个 P0 | ①周日全库硬链接去重 + 周一原地覆写可静默改写封存证据；②当前 6418 口径无任何备份、五源唯一源输入单机单副本且清理准入工具对其"无引用"；③launchd 用户域全局注入 GitHub PAT |
| 功能面 | ❌ 未达标 | 周管线不采集、门禁未接、发布必抛异常（每次必红）；六字段 DB 口径 63.67%，且**海报 SHA 未接入 → 上限 83.3%**；A5 合并物化被 12-22 重建清空（账称 224/256/32，库内 0/0/0） |

## 2. 健康面（实测通过项，2026-12-29）

| 项 | 结果 |
| --- | --- |
| 候选集群 55441 交互启动 | OK（PG 16.16）；migrations 0001–0003 |
| `candidate_full_1` | source_records 6,418 / observations 6,418 / content_payloads 3,885 / ingest_batches 17 / sources 7 / providers 7；current ok 6,160 + unresolved 258 |
| `candidate_full_2` | 与 `_1` 计数与 digest 完全一致 |
| 测试 | goal 目录 unittest **190/190 OK**（94.7s，Python 3.15.3 + PG 16.16）；`research_pipeline` pytest 48/48 |
| 输入与封存 | 9/9 登记输入在位且 sha256 一致；`full_migration_1/_2` 共 17 批 staging 哈希 0 偏差 |
| 账本 | `candidate_hashes.json` 163/163 零偏差 |
| 线上预览 8790 | HTTP 200；6,418 卡 / 7 源（hirep 1790 / jisi_dom 883 / jisi_sou 565 / tabs 2 / yanqu 192 / yinzhi 64 / zhongke 2922）；重复 id 0 |
| 线上画廊 8766 | 运行中 |
| 文档化质量门 | ruff 0.16.8 format 38 文件通过；pyright（include 33）0 errors |

## 3. 缺陷清单（按严重度）

### P0 —— 会静默损坏数据/证据，或安全边界

**F1 全库硬链接去重 × 原地覆写 → 封存证据可被静默改写**
- 现象：`full_migration_1` ↔ `_2` 的封存 staging 文件已是同一 inode（links=2）；线上 `web_preview/data/projects.jsonl` ↔ `_candidate_build_a6/projects.jsonl` 同一 inode；周任务工作区 `task_runs/research-pipeline/a6_work` 目前 links=1（12-28 新建，尚未经历周日去重）。
- 机制：`tools/dedup_materials_hardlink.py` root = scraper 全库，仅排除 `.git/.venv/__pycache__/node_modules/.pytest_cache/.ruff_cache/tools`，每周日 04:00 运行；`full_migration.py:168` 用 `open(..., "w")` 原地截断覆写 `records.jsonl`。
- 触发路径：周日去重把 `a6_work` 与封存批次并为同一 inode → 周一 `crawl` 覆写 → 登记输入已变时 `candidate_data/full_migration_1/2` 的封存输入被静默改写，seal 记录的哈希不再匹配，而双重放目录也不再字节独立。
- 与铁律的关系：AGENTS.md §2 针对**素材**；证据区/工作区是否豁免需 Owner 裁决（D2）。

**F2 当前口径无备份 + 唯一源单机单副本 + 清理准入盲区**
- 备份：本地 dump 最新为 12-21 preA6（7,998/9,479 口径）；**6418 口径无 dump**；外置包 `research_db_offsite_20261027.tar.gz` 为 09-28 口径（7,972 卡 / 6 源），已被 12-22 换装取代。
- 唯一源：集思 `a6-20261221`、HIREP `a6-20261221`、中科 `output/processed/projects.jsonl`、引知 `archive_a6-20261221`、泰博斯 `archive_a6-20261221` 在外置盘均**无副本**（盐趣有 11-28 冷归档副本）。
- 准入盲区：`tools/check_cleanup_references.py` 只扫 `.py/.sh`，对 `source_registry.json` 的路径引用不可见——上述五个唯一源目录 `--path` 检查全部返回 `[0] 未发现硬编码引用`（中科/output、盐趣合集因代码引用返回 BLOCK）。这与 12-10 中科源丢失事故**同构**（唯一源被当"副本"进清单）。

**F3 launchd 用户域全局注入 GitHub PAT**
- 位置：launchd 用户域 inherited environment（`launchctl print` 可见）含 `GITHUB_PAT_TOKEN` 明文；所有用户代理继承——含 8790 `http.server`、8766 gallery server、周任务。
- 风险：本机 127.0.0.1 服务进程与定时脚本不需要该凭据；任何被拉起的子进程（含未来接入的采集 adapter）都会携带。值不记录于任何文件。

### P1 —— 功能不达标 / 账实不符

**F4 周管线空转且必红**（`tools/research_pipeline/runner.py`）
- `crawl`：只读 `source_registry.json` 登记输入；`SupplierAdapter.fetch` 为 `NotImplementedError`，`suppliers.yaml` 的 adapter 字符串未被任何代码加载——**不产生新数据**。
- `poster_gate`：`poster_gate_cli.main` 恒返回 0（仅生成人工抽检清单，不拦截）。
- `export`：写到 `task_runs/research-pipeline/export`，无消费者，不进线上预览。
- `publish_snapshot`：显式 `raise NotImplementedError` → 周任务每次必以异常结束（设计上等 D01 授权，但结果是 KPI3 永远失败）。
- KPI 门禁未接：`check_field_completeness` / `reconcile_coverage` 仅被单测调用；`KEY_FIELDS` 字段名与导出卡片字段名不一致；分母为空时 coverage 返回 100%。
- `migrate` 只写 `candidate_full_1`，周任务路径破坏双放对照。

**F5 字段映射缺陷（零重采即可修）**
- 集思：导师映射到 `raw.dTeacherNickName`（非空率 sou 1.1% / dom 0%），而 `raw.teacherName` 100%；院校 `raw.dTeacherSchool` → `raw.teacherSchool` 100%；`raw.suggestGrade` 100% 未映射。
- 中科：`raw.startTime` 100% 可用但未映射（2,922 张卡无开课日）；`courseStatus / courseSlotStatus / courseJoinStatus / courseStageStatus` 100% 未映射（在招/名额状态全缺）。
- HIREP：`lecture_course_begin_time`、`raw.list.fullTime/fullTime2`、`raw.detail.enrollmentStatus` 100% 未映射——**日期语义需 Owner 裁决**（讲座开始 / 首课 / 科研阶段三选一或并存）。
- 上游缺口：集思 `raw.schoolBegins` 仅 sou 45.7% / dom 59.6%——映射修完仍有 664 条无日期，需上游补采。

**F6 A5 合并物化被重建清空（账实不符）**
- 库内 `provider_projects=0 / project_source_links=0 / identity_links=0`；`task_state.closed_decisions` 与 `a5_merge_execution_20261219.json` 记录 224 / 256 / 32。
- 根因：`full_migration.main()` 对两个重放库 drop + create，且无 A5 重放步骤；12-22 全量重建后合并层未再生成。

**F7 周任务 locale 修复只存在于已安装 plist**
- 12-28 06:30 首跑：`crawl`、`validate` 成功，`migrate` 失败于 `init_cluster`——`postgres.log: FATAL postmaster became multithreaded during startup`（进程环境无 locale 变量）。
- 12-28 10:54 已给已安装 plist 补 `LANG/LC_ALL` 并重载（launchctl runs=0）；**仓库模板未同步**（installed ≠ template），`pg_candidate` 自身不设 locale；`task_state` / evidence / 记忆均无登记。
- 复现实验：`LANG=LC_ALL=en_US.UTF-8` 启动 OK；`LC_ALL=C` 启动 OK；无 locale 变量 FATAL 复现。
- 可见性：`launchctl list` 显示退出码 0，stdout 日志 0 字节，失败只在 `err.log`——**下次再失败同样无人知道**。

**F8 Q2 六字段在 DB 口径结构性不可达（需 Owner 知悉）**
- 当前 DB 快照口径：供应商 100% / 稳定 ID 100% / 题名 97.0%（yanqu 192 条全空）/ 导师 72.8% / 开课日 12.2% / 海报 SHA **0%（字段不存在于候选库与导出契约）** → 63.67%。
- 修完 F5 的预估（需重导后实测）：导师 95.3%、开课日 57.7%（仅补中科）～85.6%（HIREP 日期也可用时）。
- 硬上限：开课日全库最多 (784+2,922+1,790)/6,418 = 85.6%（集思 664 + 派生源 258 条上游无日期）；不接海报六字段上限 83.3%；全接且题名补齐也仅约 96.8%–97.6%。
- 结论：**全库口径 ≥98% 在现有数据可得性下不可达**。Q2 的 98% 需按 Q6 的"应收清单"分批口径计分（派生源/上游缺日期者不入分母），或先补上游数据；海报 SHA-256 必须从现网海报池按"供应商 + 原生键 + 期次"接入，否则该字段永远 0。

### P2 —— 工程卫生

**F9 质量门覆盖缺口与红灯**
- 文档化门：DTZ011 `full_migration.py:359`（1 error）。
- pyright include 仅 33 文件：`tabs_segment.py / a5_identity_merge.py / r6b_switch_driver.py / test_ledger_full.py / generate_t13_entries.py / e2e_replay.py / full_migration.py / generate_t11_golden_full.py / test_search_full_golden.py` 在外；其中 `a5_identity_merge.py` ISC004×2，`a5_identity_merge.py / r6b_switch_driver.py` 需重排格式。
- `tools/research_pipeline` 不在任何门清单：ruff 40 errors（I001×20 / RUF100×7 / ISC004×4 / C408×4 / UP035×3 / SIM103×1 / SIM102×1），29/32 文件未格式化。
- 环境钉版漂移：`environment.json` 记 python 3.14.7 / PG 16.15；实际 PATH python 3.15.3（无 pytest）/ PG 16.16 / ruff 0.17.8；launchd 用 mise python 3.12.12。

**F10 文档/状态漂移**
- `READ_GUIDE.md` 自称现行，但 §1–2 仍是 7,972 卡 / 6 源 / "预览站比主库落后 26 条"，附录为 6,418 / 7 源。
- `task_state.json`：`checked_at` 12-22；A5/A6/P5 无任务条目（仅 closed_decisions）；`next_executable_action` 仍称 8790 disabled、launchd 待装载（实测均已实施）；12-28 周任务失败与修复无登记；A5 计数与库现状不符。
- `docs/superpowers/plans/2026-12-21-research-db-pipeline.md` 全部步骤未勾选；goal README / `quality_commands.md` 未覆盖 A6 后的模块与周管线。
- `evidence/full_migration_report.json` 内容为 12-22 运行（6418），但 `executed_at=2026-09-27`、authorization 为 9 月申请草案；09-28 原始报告本地已被覆盖（仅存于外置包）。
- evidence 111 个文件中 18 个未登记账本；记忆无 12 月 research_db 演进。

**F11 预览展示**
- `provider_name == source_code`（`hirep` / `zhongke`…），筛选器显示内部代码而非供应商名。
- `_pre_switch_20260928`（13M）/ `_pre_switch_20261222` / `_candidate_build` / `_candidate_build_a6` 四个回滚/构建目录位于 8790 服务目录内。
- yanqu 192 条卡无题名（OCR 行未提取题名）。

**F12 遗留**
- 旧集群 55432 离线，数据目录 535MB 在本机（clean 库 23MB dump 已在外置包）；`r6b_switch_driver.py` 指向已退役端点；"candidate" 命名与"唯一事实源"身份不符。

## 4. 优化方案（分档；未获确认前不执行）

| 档 | 编号 | 动作 | 解决 | 级别 / 授权 |
| --- | --- | --- | --- | --- |
| **0 止血** | S1 | `write_and_seal` 改为临时文件 + `os.replace` 原子写；`dedup_materials_hardlink.py` 增加排除 `db/research_db/goal_20260908_side/candidate_data`、`web_preview/data`、`task_runs/research-pipeline`（或按 D2 裁决扩大） | F1 | L2 |
| | S2 | 周任务模板回写 locale；`pg_candidate.init_cluster` 显式注入 `LC_ALL`；runner 结束写 `runner-state.json` 的 `last_result/last_error` 并在失败时非零退出 | F7 | L2 |
| | S3 | `publish_snapshot` 改为显式 `SKIPPED(waiting D01)` 不抛异常；`poster_gate` 非零真实拦截 | F4（最小） | L2 |
| | S4 | `check_cleanup_references.py` 增读 `source_registry.json` 的 `inputs[].relative_path` 与 `suppliers.yaml`，命中即 BLOCK | F2 准入盲区 | L2 |
| **1 账实对齐** | S5 | A5 合并：重放落库 **或** 改为查询期物化/视图；`full_migration.main()` 重建后增加 A5 重放步骤，防再清空 | F6 | L2（D3） |
| | S6 | 六字段计算器接入 runner（按 Q6 应收清单分批口径），输出 `kpi_report.json`；海报 SHA 接入列为独立任务 | F4 / F8 | L2 |
| | S7 | pyright include 补 9 模块、lint 清单补 5 模块、修 DTZ011/ISC004/格式；`research_pipeline` 纳入门并清 40 errors；`environment.json` 更新 | F9 | L2 |
| | S8 | READ_GUIDE 统一为 6418 口径；task_state 补 A5/A6/P5 条目与 12-28 事件、修正 `next_executable_action`；plan 勾选；quality_commands / README 补周管线；18 个未登记 evidence 补登记或标"历史不登记" | F10 | L1/L2 |
| **2 数据质量** | S9 | 修 F5 映射（集思导师/院校/年级；中科开课日/状态；HIREP 日期按裁决）→ 重导 `candidate_full_1/_2` → 双库 digest 一致 → 导出 → 8790 原子换装（保留 `_pre_fix` 回滚目录） | F5 | **L3（D4）** |
| | S10 | 海报 SHA-256 接入：从现网海报池按"供应商 + 原生键 + 期次"绑定到导出契约 `poster_sha256` 字段 | F8 | L2（契约变更需 Owner 知悉） |
| | S11 | 上游补采集思开课日 664 条、派生源日期/题名（yanqu OCR 题名） | F5 / F8 | 需 D7 |
| **3 可恢复性** | S12 | 当前口径 dump（`candidate_full_1/_2` + `candidate_corpus`）+ 五源 `a6-20261221` 输入 + 17 封存批次 + 线上快照 → 外置盘，sha256 两端核对；此后每次换装后自动触发 | F2 备份 | **L3 跨存储（D5）** |
| | S13 | 定期还原演练（12-27 目标：RPO ≤24h、≤4 工作小时、独立加密还原） | F2 | L3（D5） |
| **安全** | S14 | 移除 launchd 用户域 `GITHUB_PAT_TOKEN` 全局注入；需要该凭据的作业改为各自 plist 的 `EnvironmentVariables` 或 Keychain | F3 | **安全策略（D6）** |
| **采集** | S15 | 实现各源采集 adapter（复用 `HIREP/sou_crawler`、集思 full_refresh 脚本等现有能力），`suppliers.yaml` 真正被加载；周任务设计定稿（周中双库对照是否保留） | F4 / KPI1 | 需 D7 |
| **收尾** | S16 | 8790 服务目录移出四个回滚/构建目录（移至 `candidate_data/rollbacks/`）；provider 显示名映射；`r6b_switch_driver.py` 归档；55432 数据目录去留 | F11 / F12 | L3（含移动/删除） |

**顺序建议**：S1–S4（一次 L2 窗口，约半天）→ S12（L3，越早越好）→ S5–S8 → S9+S10（合并一次 L3 换装窗口）→ S14 → S11/S15/S13/S16。

## 5. 需 Owner 拍板的决策点

| # | 决策 | 推荐 | 主要代价 |
| --- | --- | --- | --- |
| D1 | 周一 06:30 周任务：先 `launchctl disable` 暂停，还是 S1–S3 修完再跑 | **先暂停**，S1–S3 完成（本周内）后恢复 | 暂停期间无周跑（当前也只产出失败日志，无实际损失） |
| D2 | AGENTS.md §2 硬链接铁律对证据区/工作区的边界 | **证据封存区 + 周任务工作区豁免去重**（字节独立优先于节约空间；这部分总量 <100MB） | 与"唯一版本"字面不一致，需在 AGENTS.md §2 写明例外 |
| D3 | A5 合并：重放落库 vs 查询期物化 | **查询期物化**（重建不再清空；合并规则变更无需重导） | 查询略慢（当前规模无感）；需改 A5 模块 |
| D4 | F5 映射修复后重导 + 8790 换装（L3） | **授权**，并裁决 HIREP 日期语义：讲座开始 / 首课 / 科研阶段（建议并存三字段，展示取"首课"） | 一次换装窗口（~30 分钟）；HIREP 日期语义需你一句话定 |
| D5 | 当前口径 + 五源输入备份到外置盘（L3 跨存储） | **授权**，外置盘挂载时执行 | 约 1–2GB 写入外置盘；需外置盘在场 |
| D6 | 移除 launchd 全局 `GITHUB_PAT_TOKEN`（安全策略） | **授权移除**；按需改为按作业注入 | 依赖该变量的其他作业需逐个排查（我可先只读列出继承者清单） |
| D7 | 是否建设真实采集 adapter（S15）与上游补采（S11） | **先做 HIREP/集思两源**（已有 `sou_crawler` 与 full_refresh 脚本可复用），其余后置 | 开发量约 2–3 天；中科/盐趣站点改版风险 |

## 6. 已拍板 / 待拍板

**已拍板（本方案不重提）**：Q1 B 统一资料库优先、Q2 A 六字段 ≥98%（完整性与可推荐率分开报）、Q5 用途未知资产限制、Q6 按应收清单计分、Q7 亚门槛批次仅供查询、Q9 Owner 复核、Q10 12 个脱敏场景（12-27）；A5 身份合并落库、A8 账本加固（12-19）；A6 重采 + 换装 6418 口径、P5 六项裁决（12-22）；R6 切换与收尾（09-28/10-05）；D01 暂不立项、与 R6 解耦（Owner 两次明确）。
**事实已实施、登记待补**：8790 启用与 launchd 装载（实测在线，task_state 仍写"待装载"）。
**曾探讨 / 已被取代**：我 10-27 的 P2 旧库 dump 与 A3 收尾清单（已由 12-19 alignment 取代）；"89+252 强消失嫌疑"口径（A6 复核为 335/341 站点侧下架）；11-10/11-21 "三项待决"（已被 12-19/22 决策取代）。
**待拍板**：12-27 Q11、Q12；D01 Spec §8 D-2～D-5；本文件 D1–D7。

## 7. 本次执行边界与复算命令

- 写入：仅本文件、同名 `.json`、`candidate_hashes.json` 登记 2 条、`task_state.json` 追加 `last_health_check` 指针（不改 `status`）。
- 测试自建的夹具库 `t12_test_post_backup_rows_not_counted_as_snapshot_loss_restored` 已清理；集群已停回；主库 digest 不变。
- 复算：

```bash
cd /Users/liujunliang/Workspace/knowledge-legacy/scraper
python3 tools/check_cleanup_references.py --path 集思未来/output/full_refresh/a6-20261221   # 期望目前仍为 [0]——这就是盲区
stat -f '%i %l %N' db/research_db/goal_20260908_side/candidate_data/full_migration_1/*/staging/records.jsonl | head   # links=2
diff <(sed -n '/EnvironmentVariables/,/<\/dict>/p' ~/Library/LaunchAgents/com.liujunliang.research-weekly-pipeline.plist) \
     <(sed -n '/EnvironmentVariables/,/<\/dict>/p' tools/research_pipeline/launchd/com.liujunliang.research-weekly-pipeline.plist)  # installed ≠ template
curl -s 127.0.0.1:8790/data/summary.json | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["project_count"],d["source_counts"])'
```

## 8. 下钻路径

- 12-27 评审：`task_runs/20261227-db-unified-decisions/统一资料库评审决定.md`、`task_runs/20261227-db-gap-audit/数据库差距评估.md`
- 管线设计：`docs/superpowers/specs/2026-12-21-research-project-database-pipeline-design.md`；代码 `tools/research_pipeline/{runner.py,pipeline.py,adapter.py,contracts/gates.py}`
- 映射：`goal_20260908_side/full_migration.py`（`FIELDS`）；封存 `goal_20260908_side/candidate_data/full_migration_1/`
- 周任务日志：`task_runs/research-pipeline/`（`runner-state.json`、`err.log`）、`data_staging/research_db/postgres_cluster_candidate/log/postgres.log`
- 去重引擎：`tools/dedup_materials_hardlink.py`；调度 `~/.workbuddy/scripts/weekly_light_maintenance.py`（周日 04:00）
- 清理准入：`tools/check_cleanup_references.py`；规范 `docs/cleanup-dry-run-2026-09-26.md`
- 备份：`goal_20260908_side/candidate_data/backups/`、`/Volumes/外置存储/scraper-archive/research_db_offsite_20261027.tar.gz`
- 事故先例：`~/Workspace/_private-tasks/xhs-cover-gen/posters/backups/20261210-zhongke-source-recollect/结论文档-中科源文件丢失与重采.md`
