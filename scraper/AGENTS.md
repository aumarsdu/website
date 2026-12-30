# AGENTS.md — 供应商海报素材库与采集工程规范

本文件是 `~/Workspace/knowledge-legacy/scraper` 目录的唯一权威行动指南。进入本目录后，所有 AI 代理与工程人员均须严格遵守本规范。

---

## 1. 业务版图与工作区定位

### 1.1 核心定义
本目录是**河狸陪（Helipei）的核心供应商海报素材库与科研课题数据仓库**，沉淀了集思未来、HIREP、中科浩博、电炉、盐趣、阿思丹等主要科研与背景提升供应商的全量课题、大纲、海报及附件资产。

### 1.2 下游消费者与关联系统
本目录的数据与资产直接为以下系统提供核心输入，任何改动不得破坏其消费契约：
1. **统一课题海报索引 (`tools/poster_index`)**：跨供应商课题与海报索引引擎，提供方向标签检索与开课状态过滤；
2. **小红书配图工作台 (`xhs-cover-gen`)**：位于 `~/Projects/河狸陪/07_产品与研发/03_研发工程/98_工具与自动化/xhs-cover-gen`，直接依赖本地课题海报与视觉切片；
3. **科研内容 AI 产线 (`hlp-supplier-marketing` / `research-note-qa`)**：基于母版事实（F 编号）生产合规营销图文、小红书笔记与公众号文章；
4. **行业知识库官方核验 (`kb-verify`)**：对课题名称、师资、开课时间进行真实性核验与交叉比对。

### 1.3 存储与 Git 边界（热 / 温 / 冷三区治理）
- **纯本地工作区，严禁 Git 同步大文件**：本目录属于本地专用工作区，已在父级 Git 仓库配置忽略。严禁将爬虫生成的素材（PDF、图片、视频、大 JSONL）纳入 Git 暂存或提交。
- **历史 Git 归档已外置**：历史超大 Git 历史已移至外接存储：`/Volumes/外置存储/git-archives/`。
- **热 / 温 / 冷三区红线**（外置归档清单见 `../ARCHIVE_INDEX.md`）：
  1. **热区（本地常驻，目标 ≤ 60 GB）**：主力供应商最新交付与事实源（`HIREP/`、`中科/`、`集思未来/{output,poster}`、`tools/`、`research_facts/`、`db/`、近 14 天 `task_runs/`）；根目录固化 `.metadata_never_index` 阻断 Spotlight 索引。
  2. **温区（本地压缩态）**：单次抓取超过 10,000 个原始 HTML/JSON 文件的 `raw/` 目录（如 `xdf/raw`），在解析入 `data/` 后必须通过 `tar + zstd` 压缩为 `.tar.zst` 归档，严禁十万级碎文件裸露堆积 Inode。
  3. **冷区（`/Volumes/外置存储/scraper-archive/`）**：超过 14 天的已完成 `task_runs`、一次性历史重制批次、60 天未活跃的长尾供应商导出，均经 `rsync` + 文件数校验后归档外接盘并释放本地（每周由 `com.liujunliang.weekly-maintenance` 自动巡检滚动）。

---

## 2. 核心铁律：“所有的资料只保留唯一版本”

这是本素材库的最高存储管理原则。

### 2.1 铁律背景与量化底线
历史爬虫脚本常将全局附件（如《产业导师阵容.pdf》、《学员案例.pdf》、《论文录用展示.pdf》等）分别克隆下载至每个具体课题的子目录，造成多达 **32,235 个重复内容集群**，表观逻辑体积膨胀至 454.4 GB。通过 APFS 单 Inode 硬链接归一化后，**实际物理占用仅 95.3 GB，物理去重节约 359 GB 空间**。

### 2.2 APFS 单 Inode 硬链接去重架构
1. **零路径破坏原则**：所有课题子目录下的相对路径、文件名必须 100% 保持可用，严禁物理删除文件导致下游代码抛出 `FileNotFoundError`；
2. **物理单实体原则**：所有内容哈希（SHA-256）完全相同的文件，底层必须通过 APFS 硬链接指向同一个 Inode（`st_ino` 相同），物理磁盘仅占用一份块存储；
3. **权威维护工具**：
   - **去重引擎**：[`tools/dedup_materials_hardlink.py`](file:///Users/liujunliang/Workspace/knowledge-legacy/scraper/tools/dedup_materials_hardlink.py)
   - **指纹与清单**：[`tools/material_manifest.json`](file:///Users/liujunliang/Workspace/knowledge-legacy/scraper/tools/material_manifest.json)
   - 包含快速 8KB Head-Hash 预筛、SHA-256 强校验、Inode 缓存加速与 `os.link` + `os.replace` 原子替换。

### 2.3 采集脚本与流水线强制规范
任何新编写或维护的抓取脚本、数据同步工具，必须严格遵守：
- **禁止无脑重复下载**：全局性/通用性文件（导师库、案例集、FAQ、课程安排通用说明）必须优先缓存至共享目录（如 `assets/_download_cache/` 或 `shared/`）；
- **链接引用而非拷贝**：课题需要引用共享素材时，**必须使用硬链接 (`os.link`)** 或相对软链接，严禁使用 `shutil.copy` 产生物理重复副本；
- **批次完成后巡检**：任何抓取或解压任务结束后，必须运行 `python3 tools/dedup_materials_hardlink.py` 执行单版本归一化闭环。

### 2.3.1 硬链接去重豁免区（2026-12-30 Owner 裁决 D2）

铁律针对**素材**。以下对象**永远不参与**硬链接归一化——权威清单是 `tools/dedup_materials_hardlink.py` 的 `EXCLUDE_RELATIVE_DIRS` / `EXCLUDE_SUFFIXES`，本节与该清单须同步维护：

1. **数据库数据目录与数据库类文件**：PostgreSQL 数据目录（候选集群 `db/research_db/goal_20260908_side/candidate_pg/`、旧集群 `data_staging/research_db/postgres_cluster/`、dump 归档 `data_staging/research_db/archives/`），以及任何 `*.sqlite3 / *.sqlite / *.db / *.dump` 文件。它们按页原地写入，共享 inode 会让一个库的写入穿透到另一个库（2026-12-27 周巡检曾把 template0/1/postgres 的 `pg_class` 与两库的 `*_fsm` 合并为同一 inode，12-30 解除并验证）。
2. **证据封存区**：`db/research_db/goal_20260908_side/candidate_data/`（封存批次与备份；双重放目录必须字节独立）。
3. **线上快照与回滚目录**：`db/research_db/web_preview/data/`。
4. **周任务工作区**：`task_runs/research-pipeline/`（按路径原地覆写的目录）。

豁免区合计 < 100 MB，空间代价可忽略。往这些目录写文件一律用「临时文件 + `os.replace`」原子写；发现 `st_nlink > 1` 先解除链接再写。

### 2.4 唯一源的删除禁令（2026-12-10 新增）

清理冗余时，**唯一源**不得进入任何可删除清单。判定唯一性不看文件名，看**代码有没有硬编码引用它**：

1. **任何目录进入清理清单前，必须先跑引用检查**：

   ```bash
   cd /Users/liujunliang/Workspace/knowledge-legacy/scraper
   python3 tools/check_cleanup_references.py            # 检查清单全部条目
   python3 tools/check_cleanup_references.py --path <目录>   # 新增条目前先查这个路径
   ```

   退出码 `2` = 存在硬编码引用，该目录**不得**进入可删除清单，须先解除代码引用。
   规则与判定标准见 [`docs/cleanup-dry-run-2026-09-26.md`](file:///Users/liujunliang/Workspace/knowledge-legacy/scraper/docs/cleanup-dry-run-2026-09-26.md) 的「Tier B 前置检查」。

2. **备份必须覆盖输入，不只覆盖产物。** 冻结/灾备备份若只存索引产物（`index.json`、
   `report.json`），源文件丢了就等于全丢。唯一源目录必须纳入备份范围。

3. **重建源文件必须保留 `raw`。** 从索引反推源数据会丢 `raw`，导致依赖 `raw` 的字段
   （如中方的开课日期取自 `raw.startTime`）**静默**丢失——不报错，只是变空。
   重建后必须逐条确认 `raw` 及其关键子字段 100% 非空。

> 现实教训：`中科/output_check_20260703/` 被当作「7 月核对副本」列入 Tier B 后整目录删除，
> 中方课题 1141 条唯一源消失，只能重新采集；随后 11-23 的「重建」又从冻结索引反推，
> 丢了 `raw`，使 1141 条开课日期静默变空、候选索引始终不予发布。复盘见
> `~/Workspace/_private-tasks/xhs-cover-gen/posters/backups/20261210-zhongke-source-recollect/结论文档-中科源文件丢失与重采.md`。

---

## 3. 目录结构与供应商分类体系

### 3.1 供应商目录规范
遵循“顶层 = 供应商网站顶层分类”规范（参照集思未来标准）：
`<供应商目录>/<交付目录>/<顶层分类>/<细分方向>/<课题名称>/<海报与附件>`

| 供应商目录 | 顶层组织维度 | 结构说明与规范 |
|---|---|---|
| `集思未来/` | 产品线（PBL小组科研标准版等） | 产品线 → 学科 → 课题。交付目录 `poster/集思未来-海报-YYYYMMDD/` |
| `HIREP/` | 学科（人文/商科/工科/理科） | 学科 → 方向 → 课题。严禁在交付目录下残留 `output_pbl_*` 批次层 |
| `中科/` | 课题类型（双教授/中方等） | 双教授按 `<分类>/<方向>/<课题标题>/` 归入站点体系；中方忠实站点结构 |
| `dianlu/` | 任务批次 / 数据源 | 历史运行产物归入 `task_runs/`，旧大素材定时外置归档 |
| `盐趣/` | 学科四分类 | 保持 `盐趣7-9月项目合集/<学科>/` 组织结构 |
| `asidan/` / `mxky_full_export/` | 专项供应商数据 | 保持原始抓取导出清单，定期清理临时解压目录 |

### 3.2 严禁滥用中间层与临时文件
- 严禁在正式海报或交付目录中长期保留 `_intermediate/` 或临时中间态切片；
- 临时切片在完成验证与交付合并后，必须主动执行清理；
- 临时文件或实验性脚本一律存放于 `/tmp` 或指定 `scratch/` 路径，不得散落在供应商根目录下。

---

## 4. 核心工具链与运维操作

### 4.1 课题与海报统一索引 (`tools/poster_index`)
- **定位**：对各供应商课题、导师、开课时间、海报进行标准化映射与标签化。
- **常用命令**：
  ```bash
  # 进入任务目录并运行索引（推荐使用 task_runs 独立副本生成候选）
  cd /Users/liujunliang/Workspace/knowledge-legacy/scraper/tools
  PYTHONPATH=. python3 -m poster_index index --supplier all
  
  # 按照细分方向、学科或开课状态检索课题
  PYTHONPATH=. python3 -m poster_index find --supplier all \
    --direction 人工智能与机器学习 --open-only --limit 10
  ```
- **配置与规则**：修改方向词表见 `direction_taxonomy.json`；类型反推映射见 `typeid_map.json` 与 `format_map.json`；人工修正见 `direction_overrides.json`。

### 4.2 素材库单版本去重维护 (`tools/dedup_materials_hardlink.py`)- **使用时机**：爬虫新采集入库后、批量解压后、或磁盘巡检时。
- **运行命令**：
  ```bash
  python3 /Users/liujunliang/Workspace/knowledge-legacy/scraper/tools/dedup_materials_hardlink.py
  ```
- **产出**：自动更新 `tools/material_manifest.json`，控制台输出去重总数与节约空间。
- **豁免区**：数据库数据目录 / 数据库类文件 / 证据封存区 / 线上快照 / 周任务工作区不参与去重，清单见 §2.3.1。

### 4.3 事实库提取与索引更新
- `tools/update_indexes.py`：增量同步与更新总索引；
- `tools/research_db_admin_server.py`：科研课题数据库本地管理后台与预览；
- `research_facts/`：提炼科研事实库，供前端与营销脚本调用。

### 4.4 海报质检
- 科研项目海报的制作、返修、验收和复用统一引用[现行海报质检标准](docs/poster-quality-standard.md)。新标准下的通过状态必须有对应版本和图片哈希的逐张验收记录。

### 4.5 清理清单准入检查 (`tools/check_cleanup_references.py`)
- **用途**：任何目录进入[冗余数据清理清单](file:///Users/liujunliang/Workspace/knowledge-legacy/scraper/docs/cleanup-dry-run-2026-09-26.md)的可删除区之前，先确认代码没有硬编码引用它。
- **运行命令**：
  ```bash
  cd /Users/liujunliang/Workspace/knowledge-legacy/scraper
  python3 tools/check_cleanup_references.py              # 检查清单全部条目
  python3 tools/check_cleanup_references.py --path <目录> # 新增条目前先查这个路径
  python3 tools/check_cleanup_references.py --json        # 机器可读输出
  ```
- **退出码**：`0` = 未发现硬编码引用；`2` = 存在硬编码引用（禁止进入可删除清单）或唯一源缺失；`1` = 用法错误。
- **判定**：把代码里的路径字面量按「该文件所属供应商作用域」解析成素材库内路径，再与候选路径比较；解析后落在候选目录内且真实存在 → BLOCK；落在候选目录内但文件已不存在 → WARN。
- 同时兼作**唯一源在位巡检**：清单 Tier B-0 里的唯一源目录若缺失，退出码为 2。

---

## 5. 爬虫开发与工程架构标准

编写新的爬虫模块或重构旧爬虫时，必须遵循生产级工程标准，严禁编写脆弱的一次性脚本：

### 5.1 合规与道德爬虫底线
1. **透明身份**：HTTP 请求头必须携带标准 User-Agent；
2. **频率控制**：必须实现保守的默认延迟（`--rate-limit`），禁止高并发冲击目标站点；
3. **严禁越界对抗**：
   - 严禁绕过验证码（CAPTCHA）；
   - 严禁绕过登录授权、付费墙或越权访问私有数据；
   - 严禁爬取个人敏感隐私数据；
   - 目标站点若改版或受限，首先考虑公开 API、RSS 或联系站点获取授权，不得使用黑客绕过手段。

### 5.2 技术栈选型
- **静态页面 / 结构化接口（首选）**：`httpx` / `requests` + `selectolax` / `lxml` + `pydantic`；
- **动态渲染（次选，仅当无 API 且数据纯前端渲染时）**：Playwright；
- **大规模复杂拓扑爬取**：Scrapy。

### 5.3 生产爬虫必备能力
所有上线爬虫 CLI 必须支持：
- `--dry-run`：仅打印请求目标、解析字段及范围校验，不执行实际大批量写入；
- `--max-pages`：严格限制单次运行抓取最大页数；
- `--rate-limit`：受控请求延时；
- `--timeout` & `--retries`：网络抖动重试，仅对超时、429、部分 5xx 重试，严禁将 401/403 当作临时错误重试；
- **结构化输出**：默认输出 JSONL，字段必须包含 `source_url`, `crawled_at`, `canonical_url`，并经由 Pydantic 模型严格校验。

---

## 6. 执行分级与安全边界 (对齐 GEMINI L0~L4)

在执行本目录内的操作时，严格按风险等级推进：

- **L0（只读/查询/扫描）**：
  - 运行 `poster_index find`、文件哈希比对、查看 manifest、统计目录体积。无需确认，自主连续执行。
- **L1（生成临时产物/候选）**：
  - 生成 `candidates/` 索引、输出 `material_manifest.json`、生成测试 CSV/JSON 报告。自主执行。
- **L2（去重与非核心配置更新）**：
  - 运行 `dedup_materials_hardlink.py`（基于 Inode 原子替换）；
  - 修改 `poster_index` 配置文件或修正抓取脚本；
  - 清理已验证无用的 `_intermediate` 或过期 `.sock`。
  - **前置说明**：说明修改文件、原因、验证方法与回滚机制。
- **L3 / L4（破坏性与跨存储动作 - 必须人工确认）**：
  - 批量删除正式课题海报或供应商根目录；
  - 永久清理尚未归档至外接盘的历史任务数据；
  - 针对供应商的超大并发或敏感凭证配置。

---

## 7. 汇报规范

完成任何素材库或爬虫相关的治理与开发任务后，输出必须遵循标准格式：

1. **结论**（直接陈述完成状态与核心量化指标）；
2. **已执行命令**（列出实际运行命令）；
3. **产出文件**（列出脚本、配置文件、报告路径及点击链接）；
4. **验证结果**（给出 `stat`、`df -h`、测试用例或查询输出）；
5. **风险与未完成项**（明确指出边界或需人工操作事项）；
6. **下一步建议**（长效维护与防反弹策略）。
