import unittest

from build_dashboard import break_pool_for, focus_for
from get_data import normalize_stock_detail, normalize_zt_row


def stock(code, lianban=1, sector="芯片"):
    return {"code": code, "name": code, "lianban": lianban,
            "sector": sector, "close": 10.0}


def days(spec):
    return [{"date": f"2026-01-{i + 1:02d}",
             "stocks": [stock(c, lb) for c, lb in rows]}
            for i, rows in enumerate(spec)]


class FocusTest(unittest.TestCase):
    def test_broken_then_back_is_focus_continuous_is_not(self):
        # A: 涨停-断-涨停（3天2板，重点关注）；B: 连续3板（排除）
        data = days([
            [("A", 1), ("B", 1)],
            [("B", 2)],
            [("A", 1), ("B", 3)],
        ])
        focus = focus_for(data, 2)
        self.assertEqual([s["code"] for s in focus], ["A"])
        self.assertEqual((focus[0]["span_days"], focus[0]["board_count"]), (3, 2))
        self.assertEqual(focus[0]["timeline"], "101")


class FocusLongTest(unittest.TestCase):
    def test_long_strong_13_days_8_boards_and_12_days_6_boards(self):
        # A: 13 天 8 板；B: 12 天 6 板；C: 15 天 6 板密度不足且短档不命中
        spec = [[] for _ in range(15)]
        for i in (2, 4, 6, 8, 10, 12, 13, 14):
            spec[i].append(("A", 1))
        for i in (3, 5, 7, 9, 11, 14):
            spec[i].append(("B", 1))
        for i in (0, 2, 4, 6, 8, 14):
            spec[i].append(("C", 1))
        focus = {f["code"]: f for f in focus_for(days(spec), 14)}
        self.assertEqual((focus["A"]["span_days"], focus["A"]["board_count"]),
                         (13, 8))
        self.assertEqual((focus["B"]["span_days"], focus["B"]["board_count"]),
                         (12, 6))
        self.assertNotIn("C", focus)


class BreakPoolTest(unittest.TestCase):
    def test_three_board_broken_within_five_days(self):
        data = days([
            [("A", 3)],
            [("B", 1)],
            [("B", 2)],
        ])
        data[2]["break_quotes"] = {"A": {"close": 9.5, "change_pct": -5.0,
                                         "vol_vs_yday": 0.62}}
        pool = break_pool_for(data, 2)
        self.assertEqual(pool[0]["today_close"], 9.5)
        self.assertEqual(pool[0]["today_change_pct"], -5.0)
        self.assertEqual(pool[0]["today_vol_vs_yday"], 0.62)
        self.assertEqual([s["code"] for s in pool], ["A"])
        self.assertEqual(pool[0]["max_lianban"], 3)
        self.assertEqual(pool[0]["broken_days"], 1)


class NormalizeTest(unittest.TestCase):
    def test_zt_row(self):
        row = normalize_zt_row(
            ["000158", "常山北明", 6, 1796261100, "801218", "华为概念",
             0, 1, 12, 23363825600, 15172774983])
        self.assertEqual(row["limit_time"], "09:25:00")
        self.assertEqual(row["sector_code"], "801218")
        self.assertTrue(row["in_main_sector"])

    def test_detail_one_word_and_seal(self):
        detail = normalize_stock_detail({
            "preclose_px": 10.0,
            "real": {"last_px": 11.0, "open_px": 11.0, "high_px": 11.0,
                     "low_px": 11.0, "total_turnover": 1000000},
            "weituo": {"b1": [11.0, 1000], "totalb": 1200},
        })
        self.assertTrue(detail["is_one_word"])
        self.assertEqual(detail["seal_amount_est"], 1000 * 100 * 11.0)


if __name__ == "__main__":
    unittest.main()
