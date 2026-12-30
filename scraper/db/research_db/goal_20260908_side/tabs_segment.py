"""A6 TABS (泰博斯) public-page segmentation (product-level, best effort).

Each registered page (the entry brand page or one collection sub-page) is a
single unit: the title comes from the page front matter and the body is the
text after '## 正文内容' with navigation blocks and image-only lines excluded.
Known bold labels map to structured fields:

  课程周期 / 课题周期 -> duration
  课程师资 / 课题师资 -> instructor

Pages whose upstream markdown is empty (no front matter, no body) yield
nothing and are reported as skipped.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

LABELS = {
    "课程周期": "duration",
    "课题周期": "duration",
    "课程师资": "instructor",
    "课题师资": "instructor",
}
BOLD_LABEL = re.compile(r"^\*\*(.+?)\*\*\s*$")
IMAGE_ONLY = re.compile(r"^!\[\]")


def parse_front_matter(lines: list[str]) -> dict[str, str]:
    context: dict[str, str] = {}
    if not lines or lines[0].strip() != "---":
        return context
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line:
            key, _, value = line.partition(":")
            context[key.strip()] = value.strip().strip("'")
    return context


def is_navigation(text: str) -> bool:
    stripped = text.strip()
    return (
        IMAGE_ONLY.match(stripped) is not None
        or stripped in {"[", "]"}
        or stripped.startswith("](")
        or "navLink:" in stripped
    )


def segment(lines: list[str]) -> dict[str, Any]:
    front_matter = parse_front_matter(lines)
    heading = ""
    body_start: int | None = None
    for i, text in enumerate(lines, start=1):
        if text.startswith("# ") and not heading:
            heading = text[2:].strip()
        if text.strip() == "## 正文内容":
            body_start = i

    fields: dict[str, str] = {}
    body_lines: list[str] = []
    excluded: list[dict[str, Any]] = []
    pending: str | None = None
    if body_start is not None:
        for i in range(body_start + 1, len(lines) + 1):
            text = lines[i - 1]
            stripped = text.strip()
            if not stripped:
                continue
            if is_navigation(text):
                excluded.append({"line": i, "text": stripped[:40]})
                continue
            match = BOLD_LABEL.match(stripped)
            if match:
                target = LABELS.get(match.group(1).strip())
                if target is not None:
                    pending = target
                    continue
                body_lines.append(stripped)
                continue
            if pending is not None:
                fields.setdefault(pending, stripped)
                pending = None
                continue
            body_lines.append(stripped)

    title = front_matter.get("标题") or heading
    body_text = "\n".join(body_lines).strip()
    code = front_matter.get("编码", "")
    return {
        "front_matter": front_matter,
        "code": code,
        "title": title,
        "fields": fields,
        "body_text": body_text,
        "excluded": excluded,
        "has_content": bool(title or body_text),
    }


def segment_file(path: Path) -> dict[str, Any]:
    return segment(path.read_text(encoding="utf-8").splitlines())
