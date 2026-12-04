#!/usr/bin/env python3
"""给 all_history.json 的历史记录回补详细字段，可断点续跑。

原则：
- 不覆盖原有 code/name/lianban/sector/close（那是当时抓到的口径；
  板块分类后来被源站调整过，覆盖会改写历史）。
- 历史接口不返回北交所 920 股票，回补时只按代码合并字段，
  名单里有、接口里没有的股票原样保留，只补个股详情。
- 每完成一天就落盘，中断后重跑会自动跳过已补的记录。
"""
import argparse
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed

from get_data import (
    get_stock_detail,
    get_zt_list,
    normalize_sectors,
    normalize_zt_row,
    print_error_report,
)

SRC = "all_history.json"


def save(history, path=SRC):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def backfill_day(day, workers, force=False):
    date = day["date"]
    # 1) 名单级字段（涨停时间、板块代码、主线标记、板块成交额等）
    zt = get_zt_list(date)
    if isinstance(zt, dict) and zt.get("Date") == date:
        rows = {r["code"]: r for r in map(normalize_zt_row, zt.get("StockList") or [])}
        for stock in day["stocks"]:
            row = rows.get(stock["code"])
            if row:
                for key in ("limit_time", "limit_ts", "sector_code", "raw_flags",
                            "in_main_sector", "sector_count",
                            "source_float_value", "sector_amount"):
                    stock[key] = row[key]
        if zt.get("ZhuShuList"):
            day["sectors"] = normalize_sectors(zt["ZhuShuList"])
    # 2) 个股详情（换手、成交额、封单、市值等）
    todo = [s for s in day["stocks"]
            if force or s.get("detail_version") != 2]
    if not todo:
        return 0, 0
    done = failed = 0
    with ThreadPoolExecutor(workers) as exe:
        task_map = {exe.submit(get_stock_detail, s["code"], date): s for s in todo}
        for fut in as_completed(task_map):
            stock, detail = task_map[fut], fut.result()
            if detail:
                old_close = stock.get("close")
                stock.update(detail)
                if old_close and detail.get("close") != old_close:
                    # 保留原收盘价，差异另记，避免静默改写
                    stock["close"] = old_close
                    stock["close_detail"] = detail["close"]
                stock.pop("detail_missing", None)
                done += 1
            else:
                failed += 1
    day["schema_version"] = 2
    return done, failed


def main():
    parser = argparse.ArgumentParser(description="回补历史详细字段")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--from", dest="date_from", default=None)
    parser.add_argument("--to", dest="date_to", default=None)
    parser.add_argument("--force", action="store_true", help="已补过的也重抓")
    parser.add_argument("--input", default=SRC, help="输入文件（分片回补用）")
    parser.add_argument("--output", default=None, help="输出文件，默认同输入")
    args = parser.parse_args()

    output = args.output or args.input
    with open(args.input, encoding="utf-8") as f:
        history = json.load(f)
    days = [d for d in history["days"]
            if (not args.date_from or d["date"] >= args.date_from)
            and (not args.date_to or d["date"] <= args.date_to)]
    total_done = total_failed = 0
    for i, day in enumerate(days, 1):
        done, failed = backfill_day(day, args.workers, args.force)
        total_done += done
        total_failed += failed
        save(history, output)
        print(f"[{i}/{len(days)}] {day['date']} 补 {done} 失败 {failed}",
              flush=True)
    history["schema_version"] = 2
    save(history, output)
    print(f"✅ 回补完成：成功 {total_done}，失败 {total_failed}")
    print_error_report()


if __name__ == "__main__":
    main()
