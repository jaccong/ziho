#!/usr/bin/env python3
"""从 all_history.json 生成 GitHub Pages 看板数据。

输出拆成两部分，避免页面首屏拉全量历史：
- docs/data/index.json：每日汇总、板块、重点关注、断板池（预计算）
- docs/data/day/YYYY-MM-DD.json：单日涨停梯队明细，切换日期时按需加载

重点关注 / 断板池口径与旧 5.html 完全一致：
- 重点关注（两档）：短档从所选日往回累计 4 个未涨停交易日停止，
  X 天 Y 板且 X != Y；长强档近 15 个交易日涨停 >= 6 板且密度 >= 50%
  （如 13 天 8 板、12 天 6 板），命中长强档时按长档口径显示。
- 断板池：含所选日在内最近 5 个交易日，最高连板 >= 3 且所选日未涨停。
"""
import json
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

SRC = "all_history.json"
OUT_DIR = os.path.join("docs", "data")
BJ_TZ = timezone(timedelta(hours=8))

STOCK_FIELDS = [
    "code", "name", "lianban", "sector", "sector_code", "close",
    "limit_time", "in_main_sector", "is_one_word",
    "pre_close", "open", "high", "low", "change_pct", "turnover_rate",
    "amount", "volume_ratio", "amplitude", "float_value",
    "actual_float_value", "market_value", "seal_amount_est",
    "bid1_volume_lots", "vol_vs_yday", "sector_count",
]


def slim(stock):
    return {k: stock[k] for k in STOCK_FIELDS if stock.get(k) is not None}


def focus_for(days, idx, present=None):
    if present is None:
        present = defaultdict(set)
        for i, day in enumerate(days):
            for s in day["stocks"]:
                present[s["code"]].add(i)
    result = []
    for stock in days[idx]["stocks"]:
        seen = present[stock["code"]]
        misses = offset = 0
        up_offsets = []
        while idx - offset >= 0:
            if (idx - offset) in seen:
                up_offsets.append(offset + 1)
            else:
                misses += 1
                if misses >= 4:
                    break
            offset += 1
        if not up_offsets:
            continue
        span, boards = max(up_offsets), len(up_offsets)
        # 长强档：近 15 日 >=6 板且密度 >=50%，优先按长档显示
        long_ups = [o + 1 for o in range(15) if idx - o in seen]
        long_span, long_boards = max(long_ups), len(long_ups)
        if (long_boards >= 6 and long_span != long_boards
                and long_boards / long_span >= 0.5):
            span, boards = long_span, long_boards
        elif span == boards:  # 连续涨停，旧口径排除
            continue
        result.append({
            "code": stock["code"],
            "span_days": span,
            "board_count": boards,
            # 从旧到新，1=涨停 0=未涨停，长度 = span_days
            "timeline": "".join(
                "1" if (idx - o) in seen else "0"
                for o in range(span - 1, -1, -1)),
            "_sort": (-boards, -(boards / span), -stock["lianban"], stock["code"]),
        })
    result.sort(key=lambda s: s["_sort"])
    for item in result:
        del item["_sort"]
    return result


def break_pool_for(days, idx):
    window = days[max(0, idx - 4): idx + 1]
    today_codes = {s["code"] for s in days[idx]["stocks"]}
    best = {}
    for day in window:
        for s in day["stocks"]:
            old = best.get(s["code"])
            if old is None:
                item = slim(s)
                item["max_lianban"] = s["lianban"]
                best[s["code"]] = item
            else:
                if s["lianban"] > old["max_lianban"]:
                    old["max_lianban"] = s["lianban"]
                # 名称/板块/价格取窗口内最近一次出现
                for k in ("name", "sector", "sector_code", "close"):
                    if s.get(k) is not None:
                        old[k] = s[k]
    last_idx = {}
    for i in range(idx + 1):
        for s in days[i]["stocks"]:
            last_idx[s["code"]] = i
    result = []
    for code, item in best.items():
        if item["max_lianban"] >= 3 and code not in today_codes:
            li = last_idx[code]
            item["last_limit_date"] = days[li]["date"]
            # 已断交易日数：上次涨停与所选日之间完整的交易日数，
            # 不含两端（昨日涨停、今日断板 = 0，页面显示"今日断板"）
            item["broken_days"] = idx - li - 1
            # 当日实际收盘（断板当天不在涨停名单里，行情单独抓存 break_quotes）
            quote = (days[idx].get("break_quotes") or {}).get(code) or {}
            item["today_close"] = quote.get("close")
            item["today_change_pct"] = quote.get("change_pct")
            item["today_turnover_rate"] = quote.get("turnover_rate")
            item["today_amount"] = quote.get("amount")
            item["today_vol_vs_yday"] = quote.get("vol_vs_yday")
            result.append(item)
    result.sort(key=lambda s: (-s["max_lianban"], s["broken_days"], s["code"]))
    return result


def sector_summary(day):
    counts = Counter(s["sector"] for s in day["stocks"])
    amount, max_lb, leaders = {}, defaultdict(int), defaultdict(list)
    for s in day["stocks"]:
        if s.get("sector_amount"):
            amount[s["sector"]] = s["sector_amount"]
        max_lb[s["sector"]] = max(max_lb[s["sector"]], s["lianban"])
        leaders[s["sector"]].append(s)
    out = []
    for name, count in counts.most_common():
        top = sorted(leaders[name], key=lambda s: (-s["lianban"], s["code"]))[:3]
        item = {"name": name, "count": count, "max_lianban": max_lb[name],
                "leaders": [s["name"] for s in top]}
        if amount.get(name):
            item["amount"] = amount[name]
        out.append(item)
    return out


def build(history):
    days = sorted(history["days"], key=lambda d: d["date"])
    present = defaultdict(set)
    for i, day in enumerate(days):
        for s in day["stocks"]:
            present[s["code"]].add(i)
    index_days, day_files = [], {}
    for idx, day in enumerate(days):
        stocks = day["stocks"]
        index_days.append({
            "date": day["date"],
            "total": len(stocks),
            "first_board": sum(1 for s in stocks if s["lianban"] <= 1),
            "lianban_count": sum(1 for s in stocks if s["lianban"] > 1),
            "max_lianban": max((s["lianban"] for s in stocks), default=0),
            "one_word": sum(1 for s in stocks if s.get("is_one_word")),
            "amount": sum(s.get("amount") or 0 for s in stocks) or None,
            "sectors": sector_summary(day),
            "focus": focus_for(days, idx, present),
            "break_pool": break_pool_for(days, idx),
        })
        day_files[day["date"]] = {
            "date": day["date"],
            "stocks": [slim(s) for s in stocks],
        }
    index = {
        "schema_version": 2,
        "generated_at": datetime.now(BJ_TZ).isoformat(timespec="seconds"),
        "source_updated_at": history.get("updated_at"),
        "total_days": len(days),
        "date_range": [days[0]["date"], days[-1]["date"]] if days else [],
        "days": index_days,
    }
    return index, day_files


def main():
    with open(SRC, encoding="utf-8") as f:
        history = json.load(f)
    index, day_files = build(history)
    day_dir = os.path.join(OUT_DIR, "day")
    os.makedirs(day_dir, exist_ok=True)
    for date, payload in day_files.items():
        with open(os.path.join(day_dir, f"{date}.json"), "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    index_path = os.path.join(OUT_DIR, "index.json")
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, separators=(",", ":"))
    # 旧版单文件输出已废弃，避免页面误用过期数据
    legacy = os.path.join(OUT_DIR, "dashboard.json")
    if os.path.exists(legacy):
        os.remove(legacy)
    print(f"✅ {index_path}: {index['total_days']} 天, "
          f"{os.path.getsize(index_path) / 1024:.0f} KB, "
          f"单日文件 {len(day_files)} 个, 最新 {index['date_range'][-1]}")


if __name__ == "__main__":
    main()
