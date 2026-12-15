#!/usr/bin/env python3
"""一次性回补：给历史涨停股与断板池补「今日量/昨日量」vol_vs_yday。

昨日量优先取库内已有数据（昨日涨停名单/断板行情），缺的才抓接口；
全局去重后并发抓取，可断点续跑（已有比值的跳过）。
"""
import json
from concurrent.futures import ThreadPoolExecutor, as_completed

from build_dashboard import break_pool_for
from get_data import get_stock_detail


def known_volume(day, code):
    for s in day["stocks"]:
        if s["code"] == code:
            return s.get("volume_lots")
    quote = (day.get("break_quotes") or {}).get(code) or {}
    return quote.get("volume_lots")


def main():
    with open("all_history.json", encoding="utf-8") as f:
        history = json.load(f)
    days = sorted(history["days"], key=lambda d: d["date"])
    history["days"] = days

    # 先给断板行情补今日量（旧 quote 没存 volume_lots）
    targets = []   # (记录, 今日量或None, 今日日期, 代码, 昨日日期)
    need = {}      # (日期, 代码) -> None，需要抓成交量
    for idx, day in enumerate(days):
        if idx == 0:
            continue
        prev = days[idx - 1]
        for s in day["stocks"]:
            if s.get("vol_vs_yday") is None and s.get("volume_lots"):
                targets.append((s, s["volume_lots"], day["date"],
                                s["code"], prev["date"]))
        for item in break_pool_for(days, idx):
            quote = (day.get("break_quotes") or {}).get(item["code"])
            if quote is None or quote.get("vol_vs_yday") is not None:
                continue
            targets.append((quote, quote.get("volume_lots"), day["date"],
                            item["code"], prev["date"]))
    for _, today_vol, date, code, prev_date in targets:
        if today_vol is None and known_volume(days[[d["date"] for d in days].index(date)], code) is None:
            need[(date, code)] = None
        prev = next(d for d in days if d["date"] == prev_date)
        if known_volume(prev, code) is None:
            need[(prev_date, code)] = None
    print(f"targets {len(targets)}, fetch {len(need)}", flush=True)

    fetched = {}
    with ThreadPoolExecutor(20) as exe:
        fut_map = {exe.submit(get_stock_detail, code, date): (date, code)
                   for date, code in need}
        for n, fut in enumerate(as_completed(fut_map), 1):
            detail = fut.result()
            if detail and detail.get("volume_lots"):
                fetched[fut_map[fut]] = detail["volume_lots"]
            if n % 1000 == 0:
                print(f"{n}/{len(need)}", flush=True)

    by_date = {d["date"]: d for d in days}
    filled = 0
    for record, today_vol, date, code, prev_date in targets:
        if today_vol is None:
            today_vol = fetched.get((date, code))
            if today_vol:
                record["volume_lots"] = today_vol
        prev_vol = known_volume(by_date[prev_date], code) \
            or fetched.get((prev_date, code))
        if today_vol and prev_vol:
            record["vol_vs_yday"] = round(today_vol / prev_vol, 2)
            filled += 1
    with open("all_history.json", "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, separators=(",", ":"))
    print(f"done: filled {filled}/{len(targets)}")


if __name__ == "__main__":
    main()
