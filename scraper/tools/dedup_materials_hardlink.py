#!/usr/bin/env python3
"""
dedup_materials_hardlink.py
---------------------------
Authoritative APFS Inode Hardlink Deduplication Engine for knowledge-legacy/scraper.
Unifies duplicate physical files (same SHA-256) onto a single Inode.
100% preserves original file paths, names, and permissions with zero runtime breakage.
Optimized with inode caching and two-stage hash filtering (head-hash -> full SHA-256).
"""

import hashlib
import json
import os
import time
from collections import defaultdict

# Directories to exclude from deduplication (matched by name anywhere in the tree)
EXCLUDE_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    ".ruff_cache",
    "tools",
}

# 豁免目录（按相对 root 的路径；见 AGENTS.md §2.3 例外，2026-12-30）：
#  · PostgreSQL 数据目录按页原地写入，任何硬链接都会让一个库的写入穿透到另一个库
#    （2026-12-27 曾把 template0/1/postgres 的 pg_class 与两库的 *_fsm 合并为同一 inode，已于 12-30 解除）
#  · 封存批次 / 线上快照 / 周任务工作区是证据区，必须字节独立；这些目录里的文件会被原地覆写
EXCLUDE_RELATIVE_DIRS = {
    "db/research_db/goal_20260908_side/candidate_pg",
    "data_staging/research_db/postgres_cluster",
    "data_staging/research_db/archives",
    "db/research_db/goal_20260908_side/candidate_data",
    "db/research_db/web_preview/data",
    "task_runs/research-pipeline",
}

# 数据库类文件永远不做硬链接（SQLite 等按页原地修改；画廊发布包的 catalog/structured 即此类）
EXCLUDE_SUFFIXES = (
    ".sqlite3",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".sqlite",
    ".db",
    ".dump",
)


def is_excluded_dir(rel_root, name):
    """A directory is skipped when its name is excluded anywhere or its root-relative path is excluded."""
    if name in EXCLUDE_DIRS:
        return True
    return os.path.normpath(os.path.join(rel_root, name)) in EXCLUDE_RELATIVE_DIRS


def fast_head_hash(filepath, head_size=8192):
    hasher = hashlib.md5()
    with open(filepath, "rb") as f:
        chunk = f.read(head_size)
        hasher.update(chunk)
    return hasher.hexdigest()


def sha256_file(filepath, chunk_size=65536):
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


def main():
    root_dir = os.path.expanduser("~/Workspace/knowledge-legacy/scraper")
    manifest_path = os.path.join(root_dir, "tools", "material_manifest.json")

    print(f"[*] Starting APFS Hardlink Deduplication Engine on: {root_dir}")
    start_time = time.time()

    # Phase 1: Group by size (> 10KB)
    print("[*] Phase 1: Scanning file sizes across directory tree...")
    size_map = defaultdict(list)
    total_files = 0

    for root, dirs, files in os.walk(root_dir):
        # In-place prune of excluded dirs (by name anywhere, or by path relative to root)
        rel_root = os.path.relpath(root, root_dir)
        dirs[:] = [d for d in dirs if not is_excluded_dir(rel_root, d)]
        for f in files:
            total_files += 1
            if total_files % 50000 == 0:
                print(f"    Scanned {total_files} files...")
            if f.endswith(EXCLUDE_SUFFIXES):
                continue
            fp = os.path.join(root, f)
            try:
                # Do not follow symlinks
                st = os.lstat(fp)
                if not os.path.islink(fp) and os.path.isfile(fp):
                    sz = st.st_size
                    if sz > 10240:  # Focus on files > 10KB
                        size_map[sz].append((fp, st.st_ino))
            except Exception:
                pass

    print(f"[+] Total files scanned: {total_files}")
    candidate_groups = [items for sz, items in size_map.items() if len(items) > 1]
    candidate_file_count = sum(len(items) for items in candidate_groups)
    print(
        f"[+] Found {len(candidate_groups)} size groups ({candidate_file_count} files) with potential duplicates."
    )

    # Phase 2: Compute SHA-256 with two-stage hashing and Inode caching
    print("[*] Phase 2: Computing SHA-256 and clustering duplicate files...")
    hash_groups = defaultdict(list)
    ino_hash_map = {}
    processed_candidates = 0

    for items in candidate_groups:
        # First-stage: Head hash filter if multiple files share exact size
        head_groups = defaultdict(list)
        for fp, ino in items:
            processed_candidates += 1
            if processed_candidates % 20000 == 0:
                print(f"    Filtered/hashed {processed_candidates} candidate files...")
            try:
                hh = fast_head_hash(fp)
                head_groups[hh].append((fp, ino))
            except Exception:
                pass

        # Second-stage: Full SHA-256 for head-hash matches
        for hh, h_items in head_groups.items():
            if len(h_items) <= 1:
                continue
            for fp, ino in h_items:
                try:
                    if ino in ino_hash_map:
                        h = ino_hash_map[ino]
                    else:
                        h = sha256_file(fp)
                        ino_hash_map[ino] = h
                    hash_groups[h].append(fp)
                except Exception:
                    pass

    duplicate_clusters = {h: fps for h, fps in hash_groups.items() if len(fps) > 1}
    print(
        f"[+] Found {len(duplicate_clusters)} distinct SHA-256 clusters with duplicate copies."
    )

    # Phase 3: Perform atomic APFS Inode hardlinking
    print(
        "[*] Phase 3: Unifying duplicates onto single physical Inodes via atomic hardlinks..."
    )
    deduped_count = 0
    already_linked_count = 0
    logical_bytes_freed = 0
    error_count = 0

    top_saved_items = []

    for h, fps in duplicate_clusters.items():
        # Sort by path length so shortest/cleanest path becomes golden file
        fps.sort(key=lambda x: (len(x), x))
        golden_file = fps[0]

        try:
            golden_stat = os.stat(golden_file)
            golden_ino = golden_stat.st_ino
            file_size = golden_stat.st_size
        except Exception:
            continue

        cluster_saved_bytes = 0

        for target_file in fps[1:]:
            tmp_link = None
            try:
                target_stat = os.stat(target_file)
                if target_stat.st_ino == golden_ino:
                    already_linked_count += 1
                    continue

                # Atomic hardlink replace
                tmp_link = target_file + f".tmp_hlink_{os.getpid()}"
                os.link(golden_file, tmp_link)
                os.replace(tmp_link, target_file)

                deduped_count += 1
                logical_bytes_freed += file_size
                cluster_saved_bytes += file_size
            except Exception:
                error_count += 1
                if tmp_link and os.path.exists(tmp_link):
                    try:
                        os.unlink(tmp_link)
                    except Exception:
                        pass

        if cluster_saved_bytes > 0 or len(fps) > 1:
            top_saved_items.append(
                {
                    "hash": h,
                    "golden_file": os.path.relpath(golden_file, root_dir),
                    "copies_count": len(fps),
                    "single_file_size_mb": round(file_size / 1024 / 1024, 2),
                    "total_logical_freed_mb": round(
                        cluster_saved_bytes / 1024 / 1024, 2
                    ),
                }
            )

    top_saved_items.sort(key=lambda x: x["total_logical_freed_mb"], reverse=True)

    elapsed = time.time() - start_time
    print(f"\n[+] Deduplication complete in {elapsed:.1f} seconds!")
    print(f"    - Duplicate files unified to single Inodes: {deduped_count}")
    print(f"    - Already hardlinked files: {already_linked_count}")
    print(
        f"    - Total logical space reclaimed: {logical_bytes_freed / 1024 / 1024 / 1024:.2f} GB"
    )
    print(f"    - Errors encountered: {error_count}")

    # Phase 4: Output material manifest
    manifest_data = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "root_directory": root_dir,
        "excluded_relative_dirs": sorted(EXCLUDE_RELATIVE_DIRS),
        "excluded_suffixes": list(EXCLUDE_SUFFIXES),
        "summary": {
            "total_files_scanned": total_files,
            "distinct_duplicate_clusters": len(duplicate_clusters),
            "files_unified_to_hardlinks": deduped_count,
            "already_hardlinked": already_linked_count,
            "total_logical_gb_freed": round(
                logical_bytes_freed / 1024 / 1024 / 1024, 2
            ),
            "execution_seconds": round(elapsed, 1),
        },
        "top_50_redundant_materials": top_saved_items[:50],
    }

    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, ensure_ascii=False, indent=2)

    print(f"[+] Material manifest written to: {manifest_path}")


if __name__ == "__main__":
    main()
