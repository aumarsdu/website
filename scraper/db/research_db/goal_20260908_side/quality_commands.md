# T01 质量基线与执行命令

工作目录：本文件所在目录。版本锁定值见 `environment.json`（2026-12-30 重测）；未安装新依赖。
补全收官战役（2026-09-28）新增模块与命令已并入本表；命令回执见 `evidence/r4_command_receipts.log` 与各任务证据文件。
2026-12-30 体检优化（Owner「全部按照推荐执行」）把出界模块纳入门禁，并新增备份 / 还原演练 / 换装 / 周任务四类命令。

| 检查 | 精确命令 | 范围 / 完成规则 |
| --- | --- | --- |
| 单元 / 反例 | `python3 -B -m unittest discover -s . -p 'test_*.py' -v` | 190 项用例（inventory 17 + target_guard 17 + contract 20 + migrations 10 + staging 15 + adapters 12 + assets 13 + ocr 11 + yinzhi 10 + importer 12 + projection 12 + search 9 + backup 5 + 全量检索 golden 9 + R3/R5 补全 14 + 全量账本 4）全部通过；含冻结 golden 对比、真实 PG 迁移/导入/投影、并发断连恢复、双语互链、20 查询 golden/p95、备份恢复切换演练、全量账本在位/哈希零偏差与键序断言 |
| lint | `uvx ruff@0.16.8 check *.py`（根目录 45 个模块，不含已归档的 `r6b_switch_driver.py`） | 零违规（uvx 钉版 ruff 0.16.8） |
| format | `uvx ruff@0.16.8 format --check *.py` | 45 个模块均通过（uvx 钉版 ruff 0.16.8） |
| typecheck | `pyright --project pyrightconfig.json` | 零 error（include = 根目录 45 模块 + `tools/research_db_export_preview_candidate.py` + `tools/check_cleanup_references.py`；extraPaths 指向 `tools/`） |
| 周任务编排测试 | `cd tools/research_pipeline && ~/.local/share/mise/shims/python3 -m pytest tests -q` | 72 项通过（runner 失败落盘、KPI 报告、覆盖率不可验、海报门禁退出码、采集器 / 登记册、守卫） |
| 周任务编排 lint | `cd tools && uvx ruff@0.16.8 check research_pipeline research_db_export_preview_candidate.py check_cleanup_references.py && uvx ruff@0.16.8 format --check research_pipeline research_db_export_preview_candidate.py check_cleanup_references.py` | 零违规、全部已格式化（2026-12-30 起纳入；此前 40 处违规从未被任何门检查） |
| 候选集群管理 | `python3 -B pg_candidate.py init` / `status` / `stop` / `destroy` | 仅 TCP 127.0.0.1:55441；数据目录 candidate_pg/（归属标记 T03）；旧端点 /tmp:55432 永不连接。`init` 在无 locale 环境（launchd）下自动补 `LANG/LC_ALL` |
| 候选库迁移 | `python3 -B run_migrations.py --database <db> --dry-run`（只读） / `--apply`（应用） | 默认迁移目录 migrations/；台账+checksum；重复执行 no-op；checksum 冲突 exit 2；失败整体回滚 |
| 候选目标预检（T01-R3，真实目标） | `python3 -B target_guard.py --policy target_policy.json --target candidate_data --dry-run` | `target_ok` 且 `empty: true`（或带有效归属标记）；试点建库前必须重跑 |
| 全量账本校验（A8-a） | `python3 -B -m unittest test_ledger_full -v` | 逐条断言 `candidate_hashes.json` 每键文件在位且 SHA-256 与磁盘一致、键 ASCII 有序、账本不自引用；任何偏差即失败（并入 discover 全量套件） |
| 清理清单准入 | `cd ../../.. && python3 -B tools/check_cleanup_references.py`（清单）/ `--path <目录>` | 退出码 0 可进清单；2 = 存在代码 / 登记输入 / 证据目录引用，或唯一源缺失。2026-12-30 起读取 `source_registry.json`（五源唯一源目录此前一律返回「无引用」） |

> **工具链钉版（2026-12-19 A8 / 2026-12-30 复核）**：lint/format 显式钉版 `uvx ruff@0.16.8`，与 `environment.json` 一致；PATH 上的 ruff 0.17.8 会对 `backup_restore.py:127` 报 UP017 假红，勿用于门禁。首次运行 `uvx ruff@0.16.8` 需联网下载，之后由 uv 缓存。原「出界模块」`e2e_replay.py`、`generate_t13_entries.py`、`tabs_segment.py`、`test_ledger_full.py` 与 A5 模块已于 2026-12-30 纳入；`r6b_switch_driver.py`（指向已退役的 55432）移入 `attic/`，不在门禁内。`tools/dedup_materials_hardlink.py` 仍保留作者原有的宽泛 `except` 风格（6 处 BLE001 / S110），仅做了安全修复，未纳入本门。

## 全量候选迁移与补全战役命令（2026-09-28）

| 命令 | 说明 | 回执 |
| --- | --- | --- |
| `python3 -B full_migration.py` | 六源全量 10,427 行 → T08 密封（≤500 行/批）→ T09 幂等导入 → 双库（candidate_full_1/2）重放 + digest 对比 + rebuild_consistency。Owner 确认申请草案后执行，耗时 8,018.5s；identical=true | `evidence/full_migration_report.json` |
| `python3 -B generate_t11_golden_full.py` | 对 candidate_full_1 以直接 SQL 独立标注 20 条查询期望并冻结 `fixtures/t11_golden_full.json`（sha256 06fe38ca…；重跑确定性输出，字节不变） | `evidence/t11_full_smoke.json`；回执日志 |
| `python3 -B -c "import projection; ..."`（R1 备份演练，见 evidence 内调用） | T12 `create_backup`（candidate_full_1，197 项资产清单）→ `restore_backup` 至演练库 → 逐表+扩展对账（digest e05ebc98… 一致）→ 删演练库；RTO 1.999s ≪ 3600s | `evidence/t12_full_drill.json` |
| `python3 -B -c "import projection; print(projection.not_seen_run_report('candidate_full_1', '<source>'))"` | 运行粒度 not_seen 报告（只读）：仅 full_refresh/单输入源可作基准，增量显式排除；嫌疑分桶只认基准后 sighting | `evidence/r3_not_seen_run.json` |
| `python3 -B -c "import projection; print(projection.quality_queue('candidate_full_1'))"` | 质量队列（只读）：conflicts + open quality_issues + identity_candidate（256 = yanqu 192 + yinzhi 64） | `evidence/r5_quality_queue.json` |
| `python3 -B -m unittest test_search_full_golden -v` / `python3 -B -m unittest test_projection_completion -v` | 补全战役专项测试（9 + 14 项） | `evidence/r4_command_receipts.log` |

## 2026-12-30 体检优化新增命令

| 命令 | 说明 | 级别 |
| --- | --- | --- |
| `python3 -B full_migration.py` | 映射 v2 的权威重建：清库重导双库 + 指针一致性 + A5 自动物化 + 双库 digest 对照；批次号带抓取日期（`full-<源>-<序号>-<YYYYMMDD>`），与周任务同一批输入时双库 digest 一致 | L3（换装前必须先备份） |
| `python3 -B offsite_backup.py --label <标签> --copy-to /Volumes/外置存储/scraper-archive` | 异地备份捆绑包：三库 dump + 登记输入（现行与被取代）+ 封存批次 + 线上快照 + goal 代码/证据；逐成员 MANIFEST，拷出后 sha256 核对 | L3 跨存储 |
| `python3 -B restore_drill.py --bundle <捆绑包>` | 还原演练：逐成员校验 → pg_restore 到临时库 → digest / A5 计数与回执比对 → 删临时库；写 `evidence/restore_drill_<日期>.json` | 只读 + 临时库 |
| `python3 -B swap_preview.py --label <标签>` | 8790 静态快照原子换装：导出到 `candidate_data/rollbacks/build-<标签>` → 校验 → 备份现行 → `os.replace` → HTTP 复验；失败自动回滚并退出 2 | L3 |
| `python3 -B a5_identity_merge.py [--database <库>]` | A5 候选身份层（重新）物化，幂等；重建与周任务导入后自动调用 | L2 |
| `cd tools/research_pipeline && ~/.local/share/mise/shims/python3 -B runner.py --fresh --collect` | 周任务全链路：采集器 → 登记快照 → 密封 → 校验/KPI → 双库整库重建（各库在 `<db>_rebuild` 临时库里从封存批次重建 → 双库 digest 对照 → 指针一致性 + A5 → 换名顶替现行库；单快照替换，不在旧库上追加观察）→ 海报门禁 → 导出 → 发布 SKIPPED；状态 `task_runs/research-pipeline/runner-state.json`，KPI `kpi_report.json` | 周任务（launchd 周一 06:30） |
| `cd tools && ~/.local/share/mise/shims/python3 -B -m research_pipeline.collect_cli register --run-id <run-id>` | 把一次手工跑完的采集登记为现行输入（不抓取；`run --dry-run` 只列计划） | L2 |
| `cd tools && uvx ruff@0.16.8 check --fix research_pipeline && uvx ruff@0.16.8 format research_pipeline` | 周任务编排的 lint 修复 / 格式化 | L2 |

现有验证器基线（历史记录）：旧验证器对空输入和缺供应商父表返回 0（FAIL_BASELINE），已由 T08 重写修复并冻结证据 `evidence/legacy_baseline.json`。

输入登记只说明文件在清单内、哈希稳定，不说明输入为业务全量、数据正确、归档仍最新或已独立确认。未知观察顺序保持 unknown。试点样本 manifest 已冻结（`pilot_manifest.json` status `frozen_candidate_pending_independent_review`，哈希记录于 `candidate_hashes.json`）；冻结后任何编辑都使样本冻结失效，须重走 T01-R1。全量 golden（`fixtures/t11_golden_full.json`）与迁移报告 `evidence/full_migration_report.json` 同为冻结物，哈希见 `candidate_hashes.json`。
