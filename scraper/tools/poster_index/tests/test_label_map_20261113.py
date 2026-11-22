"""2026-11-13 军亮确认的 21 条标签映射（20261113_24标签方向映射_确认表_v1.md）。"""

import unittest
from unittest.mock import patch

from poster_index import direction, release

CONFIRMED = {
    "传感和交互技术": "计算机科学与软件",
    "慢性病": "生物医学与健康",
    "传播与媒介研究": "传媒与数字媒体",
    "体育科学": "数据科学与统计",
    "国际经济与贸易": "经济学",
    "食品科学与工程": "生物医学与健康",
    "地理学": "能源环境与地球科学",
    "学习科学": "教育与语言学",
    "运动生理学": "生物医学与健康",
    "短片拍摄": "艺术与设计",
    "中国古文化": "文学历史与哲学",
    "中企资本出海": "金融与投资",
    "动物学": "生命科学与神经科学",
    "水域生态系统研究": "能源环境与地球科学",
    "全球失衡": "经济学",
    "运动生理学理论与实践": "生物医学与健康",
    "运动人体科学研究": "生物医学与健康",
    "资本市场定价": "金融与投资",
    "智慧城市与交通": "计算机科学与软件",
    "政治科学方向---（亚裔美国人）种族视角下的政治研究": "社会学与公共政策",
    "牛津大学英文系博士": "文学历史与哲学",
}
STILL_PENDING = ("国际会议论文指导-理工", "国际会议论文指导-文商")


def row(rid, label, value="待确认", source="corpus"):
    return {"supplier": "HIREP", "recordId": rid, "title": f"{label}专题：研究",
            "direction": value, "directionBasis": {"source": source, "rawLabel": label},
            "subject": "其他", "subjectSource": source, "instructors": [],
            "posterPath": "/accepted/poster.png", "posterSha256": "accepted-sha"}


class LabelMap20261113Test(unittest.TestCase):
    def test_map_is_exactly_esg_plus_confirmed(self):
        self.assertEqual(direction.APPROVED_LABEL_MAP, {"ESG": "管理与商业分析", **CONFIRMED})
        direction.validate_label_map()

    def test_all_confirmed_labels_apply_with_approved_source(self):
        for label, expected in CONFIRMED.items():
            with self.subTest(label=label):
                result = direction.classify(f"{label}专题：研究", overrides={})
                self.assertEqual(result["direction"], expected)
                self.assertEqual(result["directionBasis"]["source"], "approved_label_map")
                self.assertEqual(result["directionBasis"]["rawLabel"], label)
                self.assertEqual(result["subject"], direction.direction_subject(expected))

    def test_real_titles_parse_to_confirmed_keys(self):
        real = {
            "学习科学:学习技术重塑学习过程—行为、认知与生态的整合分析": "教育与语言学",
            "【研助起航计划】智慧城市与交通专题：基于云计算技术打造智慧城市“超级大脑”——以阿里云城市大脑为例探析海量数据的规模化处理与实时分析方法": "计算机科学与软件",
            "全球在研：政治科学方向---（亚裔美国人）种族视角下的政治研究": "社会学与公共政策",
            "【Astra 1v1】牛津大学英文系博士": "文学历史与哲学",
        }
        for title, expected in real.items():
            with self.subTest(title=title):
                result = direction.classify(title, overrides={})
                self.assertIn(result["directionBasis"]["rawLabel"], CONFIRMED)
                self.assertEqual(result["direction"], expected)
                self.assertEqual(result["directionBasis"]["source"], "approved_label_map")

    def test_invalid_live_map_breaks_classify_and_merge(self):
        bad = {**direction.APPROVED_LABEL_MAP, "慢性病": "政治学"}
        with patch.object(direction, "APPROVED_LABEL_MAP", bad):
            with self.assertRaises(ValueError):
                direction.classify("慢性病专题：研究", overrides={})
            with self.assertRaises(ValueError):
                release.merge_items("HIREP", [row("1", "慢性病")], [],
                                    allowed=set(direction.allowed_directions()), overrides={})

    def test_pending_labels_stay_pending_and_quarantined(self):
        allowed = set(direction.allowed_directions()) - {"待确认"}
        for i, label in enumerate(STILL_PENDING):
            with self.subTest(label=label):
                self.assertNotIn(label, direction.APPROVED_LABEL_MAP)
                self.assertEqual(direction.classify(f"{label}专题：研究", overrides={})["direction"], "待确认")
                rows, review, report = release.merge_items(
                    "HIREP", [row(str(i), label)], [], allowed=allowed, overrides={})
                self.assertEqual(rows, [])
                self.assertEqual(report["unmapped_labels"], {label: 1})

    def test_invalid_map_values_raise(self):
        for bad in ({"X": "待确认"}, {"X": "政治学"}, {"": "经济学"}, {"X": None}):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    direction.validate_label_map(bad)

    def test_pending_old_rows_resolve_but_judged_rows_keep_provenance(self):
        allowed = set(direction.allowed_directions()) - {"待确认"}
        pending = row("1", "慢性病")
        judged = row("2", "慢性病", value="心理学", source="label")
        rows, review, report = release.merge_items(
            "HIREP", [pending, judged], [], allowed=allowed, overrides={})
        by_id = {r["recordId"]: r for r in rows}
        self.assertEqual(review, [])
        self.assertEqual(by_id["1"]["direction"], "生物医学与健康")
        self.assertEqual(by_id["1"]["subjectSource"], "approved_label_map")
        self.assertEqual(by_id["1"]["posterPath"], pending["posterPath"])
        self.assertEqual(by_id["2"], judged)
        self.assertEqual(report["changed_count"], 1)


if __name__ == "__main__":
    unittest.main()
