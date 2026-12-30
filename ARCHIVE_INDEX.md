# knowledge-legacy 外置冷归档索引（ARCHIVE_INDEX）

> 更新日期：2026-12-29
> 外置存储根路径：`/Volumes/外置存储/scraper-archive/`

为保障本机 SSD 空间充裕并消除百万级碎片 Inode，`knowledge-legacy` 实行 **热 / 温 / 冷** 三区治理。以下历史目录已通过 `rsync` + 全量文件数 100% 校验归档至外接存储，随时可按需回迁。

| 原本地路径 | 外置归档路径 | 归档日期 | 说明 |
|---|---|---|---|
| `scraper/task_runs/`（>14 天旧批次） | `/Volumes/外置存储/scraper-archive/task_runs/` | 2026-11-28 | 历史审计/补跑现场（含 10 月脱敏审计、11 月上旬审计等） |
| `scraper/集思未来/海报全量重制-20261022` | `/Volumes/外置存储/scraper-archive/集思未来/海报全量重制-20261022/` | 2026-11-28 | 10 月一次性重制目录（正式海报与原始源保留于本地 `poster/` 与 `output/`） |
| `scraper/xdf/raw` | `scraper/xdf/xdf_raw_20261125.tar.zst` + `/Volumes/外置存储/scraper-archive/xdf/` | 2026-11-28 | 原始网页 zstd 无损压缩归档（本地保留压缩包 + `data/`） |
| `scraper/asidan` | `/Volumes/外置存储/scraper-archive/suppliers-cold/asidan/` | 2026-11-28 | 60 天未改动静态供应商导出 |
| `scraper/盐趣` | `/Volumes/外置存储/scraper-archive/suppliers-cold/盐趣/` | 2026-11-28 | 60 天未改动静态供应商导出 |
| `scraper/liuxue` | `/Volumes/外置存储/scraper-archive/suppliers-cold/liuxue/` | 2026-11-28 | 静态历史导出 |
| `scraper/MP` | `/Volumes/外置存储/scraper-archive/suppliers-cold/MP/` | 2026-11-28 | 7 月静态历史导出 |
| `OCR` | `/Volumes/外置存储/scraper-archive/suppliers-cold/OCR/` | 2026-11-28 | 历史 OCR 离线产物 |
| 历史大批次（11-07 归档） | `/Volumes/外置存储/scraper-archive/{HIREP与中科-...,dianlu-20261014-assets}/` | 2026-11-07 | 首轮冷归档批次 |

| `scraper/HOST科研公开页面采集_20261104` | `/Volumes/外置存储/scraper-archive/HOST科研公开页面采集_20261104/` | 待归档 | 16K / 3 文件，页面存档 |
| `scraper/TABS创新实验室_页面存档_20261104` | `/Volumes/外置存储/scraper-archive/TABS创新实验室_页面存档_20261104/` | 待归档 | 96K / 9 文件，页面存档 |
| `scraper/clewm_archive_qQb3DQq` | `/Volumes/外置存储/scraper-archive/clewm_archive_qQb3DQq/` | 待归档 | 84K / 16 文件，页面存档 |
| `scraper/mxky_full_export` | `/Volumes/外置存储/scraper-archive/mxky_full_export/` | 待归档 | 4.0G / 4,981 文件（3,037 图/PDF），名校之旅全量导出 |
| `scraper/xdf` | `/Volumes/外置存储/scraper-archive/xdf/` | 待归档 | 5.1G / 102,407 文件，新东方导出（raw/ 已压缩） |
| `scraper/飞书美本规划局` | `/Volumes/外置存储/scraper-archive/飞书美本规划局/` | 待归档 | 438M / 2,784 文件，飞书页面存档 |
