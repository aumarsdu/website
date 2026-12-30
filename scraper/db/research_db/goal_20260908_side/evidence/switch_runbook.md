# A6 换装执行 Runbook（静态快照原子换装）

- 起草：2026-12-22；依据：A6 全量重采+换装（Owner 确认）+ P4 侦察结论（唯一在线入口=静态站）
- 本文件**取代** 2026-09-28 的 R6-B 版 Runbook（旧内容见 `evidence/switch_execution.json` 与 `evidence/switch_application_draft.md`）。
- **2026-12-30 修订（Owner「全部按照推荐执行」）**：换装步骤已固化为 `swap_preview.py --label <标签>`——构建目录与回滚目录改到服务树之外的 `candidate_data/rollbacks/`（`build-<标签>/`、`pre_switch-<标签>/`），HTTP 复验失败自动回滚并退出 2；证据写 `evidence/switch_execution_<标签>.json`。此前落在 `web_preview/data/` 下的四个回滚/构建目录已移入 `candidate_data/rollbacks/`（`pre_switch-20260928`、`build-20260928`、`pre_switch-20261222`、`build-a6-20261222`），下文旧路径仅作历史记录。
- 口径：A6 `a6-20261221` **单快照替换**（非历史并集）；7 源 / **6418 身份**；digest `1f0f497b6ee6ff50868cce79caba1333c443d58b06732ca2dab9981d042748f2`（映射 v1，已被 2026-12-30 映射 v2 重建取代，见 `full_migration_report.json`）。
- 纪律：验证失败即回滚并停止；重试需 Owner 新授权。

## 0. 标的与现状（2026-12-22 侦察实测）

| 项 | 值 |
| --- | --- |
| 源 | 候选库 `candidate_full_1`（隔离集群 `127.0.0.1:55441`，当前 running） |
| **目标** | `db/research_db/web_preview/data/` 静态快照（`summary.json` + `projects.jsonl`）——**唯一在线入口** |
| 旧 PG 端点 | `/tmp:55432` 库 `research_projects_clean` **已退役**（A3-1a/A3-1c），**本换装不连接** |
| 8790 静态站 | 当前 **disabled**（plist 在 `~/Library/LaunchAgents/disabled/`）；**本换装不自动启用** |
| 现行快照口径 | `project_count = 7972` / `provider_count = 6`（R6-B，2026-09-29 产物） |

结论：A6 的"生产标的"不是运行中的 PG 库，而是 `web_preview/data/` 的静态快照文件；故换装 = **原子替换这两个文件**。旧 R6-B 驱动 `r6b_switch_driver.py`（面向 55432 建 `research_projects_candidate`）对 A6 **不可用**。

## 1. 前置条件（换装授权前必须全部成立）

1. 候选集群运行：`python3 -B pg_candidate.py status` → `running / 55441`；
2. A6 主库口径：`candidate_full_1` = 6418 身份 / 6418 观察；digest `1f0f497b…`（replay_1/2 `identical=true`，见 `evidence/full_migration_report.json`）；
3. 账本零偏差：`python3 -B -m unittest test_ledger_full -v` → 4/4 OK；
4. A6 候选快照在场且可复现：`web_preview/data/_candidate_build_a6/{projects.jsonl,summary.json}`，`wc -l projects.jsonl` == 6418，重导出与之一致（2026-12-22 已实测：逐字节 identical）；
5. 换装前 pg_dump 备份在场：`candidate_data/backups/full-20261221-preA6/`（含 `database.dump`）。

## 2. 换装步骤（Owner 确认后执行）

1. **备份现行快照**：将 `web_preview/data/{summary.json,projects.jsonl}` 复制到 `web_preview/data/_pre_switch_20261222/`（回滚点）。
2. **校验 A6 快照**：`wc -l` == 6418；`summary.json` 的 `project_count == 6418` 且 `provider_count == 7`。
3. **原子换装**：以 `os.replace` 将 `_candidate_build_a6/{summary.json,projects.jsonl}` 原子替换 `web_preview/data/{summary.json,projects.jsonl}`；`_candidate_build_a6/` 原样留证。
4. **验证**（全过才算成功）：
   - `wc -l web_preview/data/projects.jsonl` == 6418；
   - `web_preview/data/summary.json`：`project_count == 6418`、`source_counts` 覆盖 7 源（hirep 1790 / zhongke 2922 / jisi_future_domestic 883 / jisi_future_sou_tools 565 / yanqu_ocr 192 / yinzhi_public 64 / tabs 2）；
   - 卡片字段契约完整（20 字段，见 `db/research_db/READ_GUIDE.md` §10）；
   - （可选）重导出对比一致。

## 3. 回滚（任一验证失败即执行）

1. 从 `_pre_switch_20261222/` 原子替换回 `web_preview/data/`；
2. 复验 `project_count == 7972`（旧口径）；
3. 失败现场保留，**重试需 Owner 新授权，不盲重试**。

## 4. 证据协议

`evidence/switch_execution_a6.json` 记录：换装时刻、备份 sha、A6 快照 sha、四项验证结果、回滚（如触发）；完成后更新 `task_state.json` 与 `candidate_hashes.json` 并报告 Owner。

## 5. 后续（不在本换装范围）

- **8790 站重新启用**：把 `disabled/com.liujunliang.research-webpreview.plist.disabled` 移回 `~/Library/LaunchAgents/` 并 `launchctl load` —— 属 launcher 变更，**单独授权**。
- **A6 → 常驻周更接线（P5）**：`suppliers.yaml` / `runner.py` CLI / `default_pipeline` / 周更 launchd。
