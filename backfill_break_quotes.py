#!/usr/bin/env python3
"""一次性回补：给历史每一天的断板池个股补当日实际行情到 break_quotes。

可断点续跑：已有 quote 的 (日期,代码) 跳过，每补完一天落盘。
"""
import json
from concurrent.futures import ThreadPoolExecutor, as_completed

from build_dashboard import break_pool_for
from get_data import get_stock_detail


def main():
    with open("all_history.json", encoding="utf-8") as f:
        history = json.load(f)
    days = sorted(history["days"], key=lambda d: d["date"])
    history["days"] = days
    tasks = []
    for idx, day in enumerate(days):
        quotes = day.setdefault("break_quotes", {})
        for item in break_pool_for(days, idx):
            if item["code"] not in quotes:
                tasks.append((day, item["code"]))
    print(f"todo {len(tasks)}", flush=True)
    done = 0
    with ThreadPoolExecutor(20) as exe:
        fut_map = {exe.submit(get_stock_detail, code, day["date"]): (day, code)
                   for day, code in tasks}
        for fut in as_completed(fut_map):
            day, code = fut_map[fut]
            detail = fut.result()
            if detail and detail.get("close"):
                day["break_quotes"][code] = {
                    k: detail.get(k) for k in
                    ("close", "change_pct", "turnover_rate", "amount")}
                done += 1
            if done and done % 100 == 0:
                with open("all_history.json", "w", encoding="utf-8") as f:
                    json.dump(history, f, ensure_ascii=False,
                              separators=(",", ":"))
                print(f"{done}/{len(tasks)}", flush=True)
    with open("all_history.json", "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, separators=(",", ":"))
    print(f"done: filled {done}, attempted {len(tasks)}")


if __name__ == "__main__":
    main()
