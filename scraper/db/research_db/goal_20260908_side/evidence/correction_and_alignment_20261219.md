# 纠错与状态对齐（2026-12-19，只读核对 + 文档收敛）

- 生成者：goal_20260908_side 维护会话；性质：事实核对（只读）+ 文档纠错；不改数据库对象
- 背景：对 A1–A7 行动清单做事实对齐，撤回上一轮（丢失上下文前）给出的 3 条错误建议，并修正 A5「强消失嫌疑」口径
- 全部"事实状态"列均以 2026-12-19 实测为准（命令见文末）

## 1. A1–A7 状态对齐表（2026-12-19 实测）

| # | 行动 | 上一轮记录 | **2026-12-19 事实状态** | 性质 / 证据 |
| --- | --- | --- | --- | --- |
| A1 | 备份异地化（dump+快照+封存批次 → 外置介质） | 就绪待拷出 | **DONE**：`research_db_offsite_20261027.tar.gz`（29,970,078 B）已在 `/Volumes/外置存储/scraper-archive/`，双端 sha256 `e0cdf8c5…` 一致；本地暂存副本同在 | P1 闭环；实测 |
| A2 | 旧库 pg_dump 归档 | 待退役意向 | **DONE**：`archives/research_projects_clean-20261027.dump`（23M）、`research_projects_candidate-20261027.dump`（912K），哈希入账本 | 证据：candidate_hashes.json |
| A3-1a | 旧路径正式退役 | 待回执 | **DONE**：`research_db_admin_server.py` / `research_db_export_preview.py` 去默认 DSN、文件头退役注释、`--database-url` 必填 | 实测源码 |
| A3-1b | 回滚资产清理（验收残留库） | 待回执 | **DONE**：55441 现存库=`candidate_corpus / candidate_full_1 / postgres`；`t13_replay_*` 等测试残留库已删 | 实测 pg_database |
| A3-1c | 55432 集群处置 | 待回执（曾记离线） | **DONE**：55432 **保留运行**；`research_projects_clean` 已置 **DB 级只读**（`default_transaction_read_only=on`） | 实测 SHOW |
| A4 | 新库复活验证 | — | **DONE**：10-27 维护窗口四项复测全过 | evidence/maintenance_window_20261027.json |
| A5 | candidate 身份复核 + 消失嫌疑处理 | 待定优先级 | **本轮产出只读清单**：`evidence/a5_identity_review_20261219.json`（身份入口 256 + triage 341）；**证实/解除依赖 A6** | 本节第 3 节口径修正 |
| A6 | 新一轮采集（新鲜度） | 业务决策 | **立项建议草案**：`evidence/a6_a7_proposal_20261219.md`（待 Owner 立项） | 五源最新输入 09-02/09-04，距今约 11 周 |
| A7 | D01 公开发布立项 | 业务决策 | **立项建议草案**：同文件；对外消费确认为"没有，仅内部只读"，按**可延后** | Owner 本轮答复 |

### 状态演进说明（非矛盾）
`evidence/situation_reanalysis_20261027.md` 与 `_20261110.md` 记录 55432 自 10-04 起长期离线；2026-12-19 实测 **55432 正在运行且 clean 为只读**。属状态演进（A3-1c 处置后恢复运行并冻结 clean），以实测为准，不构成文档矛盾。

## 2. 撤回上一轮 3 条错误建议

1. **撤回「改 admin server 的 DSN 指向候选库」。**
   正确做法 = **A3-1a（去默认 DSN + 退役注释 + `--database-url` 必填）**。
   理由：`research_db_admin_server.py` 是**旧读路径**的只读运维工具，应随旧路径一并退役；把它重定向到候选库会制造"新读路径"的第二真相，而候选库的唯一主消费是 web_preview 静态快照。已执行，无需重定向。

2. **撤回「补 T10 投影落库」。**
   事实：T10 `projection` 已 **DONE**（task_state T10；`projection.py` + `migrations/0003_content_payload_bodies.sql`），T09 importer 已把封存批次导入并生成投影。不存在"投影未落库"的缺陷。正确做法 = **无需动作**。

3. **撤回「重做备份 + DR」。**
   事实：R1 已对 `candidate_full_1` 完成 `create_backup → 恢复演练 → 逐表对账零偏差 → RTO 1.999s`（`evidence/t12_full_drill.json`），T12 已 **DONE**；备份/恢复能力不缺。真实缺口是**备份未离机（异地化）**，即 A1，本轮已闭环。正确做法 = **不重做，只外置**。

## 3. A5「强消失嫌疑」口径修正

- **原表述**（`evidence/situation_reanalysis_20261027.md` P4）："jisi 两源 89+252 条'强消失嫌疑'无处理记录……可在库离线状态下基于封存批次+报告先行复核（纯文件层）"。
- **修正**：341 条（89+252）是"**基准全量刷新（20260703）缺席** ∩ **基准之后仅有局部增量运行仍未再见**"的结果。基准之后的运行**全部是局部增量**（sou_tools 4 次 / domestic 2 次 `missing-topics`、`new-check` 等，仅覆盖少量新增或缺失候选）。
  - **局部增量未再见 ≠ 下架**：增量运行本就不覆盖全站点，缺席不能推断身份消失。
  - 因此文件层能做的是 **triage 列表化 + 复核入口整理**（本轮已完成：`evidence/a5_identity_review_20261219.json`），**不能**证实或解除"消失"。
  - **证实/解除该 341 条，须一次覆盖全站点的全量刷新（=A6）。**
- **口径降级**：A5 从"状态复核（可闭环）"降级为"**待 A6 全量刷新证实的 triage 列表**"。原"纯文件层可复核"属 overclaim，特此更正。
- 附：`hirep` strong=0 属复核 NOTE2 修正后的正确结果（其 `0703-new` 运行作为基准之后的 sighting 观测到了全部 747 条），不在 341 之列；对照 `yanqu_ocr`(192)/`yinzhi_public`(64) 与 `zhongke`(2806) 的 not_seen 均为 0。

## 4. README 退役标注（已执行）

`db/research_db/README.md` 顶部已加退役标注：旧读路径（55432 / `research_projects_clean`）已于 A3-1a/1c 退役（DB 级只读）；**正文命令不改**，保留历史可追溯。

## 5. 本轮实测命令（只读）

```bash
# A1 外置包与哈希
ls -la "/Volumes/外置存储/scraper-archive/research_db_offsite_20261027.tar.gz"
shasum -a 256 "/Volumes/外置存储/scraper-archive/research_db_offsite_20261027.tar.gz"

# A3-1b 残留库清理后库清单
/opt/homebrew/opt/postgresql@16/bin/psql -h 127.0.0.1 -p 55441 -U candidate_t03 -d postgres -tAc "select datname from pg_database order by 1;"

# A3-1c 55432 运行状态与 clean 只读
/opt/homebrew/opt/postgresql@16/bin/psql "postgresql://research_ops@/research_projects_clean?host=/tmp&port=55432" -tAc "show default_transaction_read_only;"

# A3-1a 默认 DSN 移除（源码核对）
rg -n "database-url|DEFAULT_DATABASE_URL" tools/research_db_admin_server.py
```
