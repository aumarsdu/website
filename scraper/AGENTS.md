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

### 1.3 存储与 Git 边界
- **纯本地工作区，严禁 Git 同步大文件**：本目录属于本地专用工作区，已在父级 Git 仓库配置忽略。严禁将爬虫生成的素材（PDF、图片、视频、大 JSONL）纳入 Git 暂存或提交。
- **历史 Git 归档已外置**：历史超大 Git 历史已移至外接存储：`/Volumes/外置存储/knowledge-legacy.git-archive-20261030`。
- **冷数据归档规范**：过期批次、大型历史 task_runs（如 `task_runs/*/data/assets`）及全站快照必须通过校验归档至 `/Volumes/外置存储/scraper-archive/`，禁止在内置 SSD 长期堆积。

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

### 4.2 素材库单版本去重维护 (`tools/dedup_materials_hardlink.py`)
- **使用时机**：爬虫新采集入库后、批量解压后、或磁盘巡检时。
- **运行命令**：
  ```bash
  python3 /Users/liujunliang/Workspace/knowledge-legacy/scraper/tools/dedup_materials_hardlink.py
  ```
- **产出**：自动更新 `tools/material_manifest.json`，控制台输出去重总数与节约空间。

### 4.3 事实库提取与索引更新
- `tools/update_indexes.py`：增量同步与更新总索引；
- `tools/research_db_admin_server.py`：科研课题数据库本地管理后台与预览；
- `research_facts/`：提炼科研事实库，供前端与营销脚本调用。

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
