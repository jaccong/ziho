#!/usr/bin/env python3
"""校验 all_history.json：硬错误退出码 1，软异常只警告。

硬错误：日期重复/乱序、股票代码重复或格式不对、连板 < 1、
        板块为空、收盘价缺失或 <= 0（标记 detail_missing 的除外）。
软警告：连板与上一交易日衔接不上（停牌复牌等情形会出现）、
        详情字段缺失、单日家数异常放大。
"""
import json
import re
import sys
from collections import Counter

SRC = sys.argv[1] if len(sys.argv) > 1 else "all_history.json"


def main():
    with open(SRC, encoding="utf-8") as f:
        history = json.load(f)
    days = history.get("days") or []
    errors, warnings = [], []

    dates = [d.get("date") for d in days]
    if dates != sorted(dates):
        errors.append("交易日未按日期升序")
    if len(dates) != len(set(dates)):
        errors.append("存在重复交易日")

    prev = {}
    for day in days:
        stocks = day.get("stocks") or []
        if not stocks:
            errors.append(f"{day.get('date')} 股票列表为空")
            continue
        codes = [s.get("code") for s in stocks]
        if len(codes) != len(set(codes)):
            errors.append(f"{day['date']} 存在重复股票代码")
        for s in stocks:
            if not re.fullmatch(r"\d{6}", str(s.get("code", ""))):
                errors.append(f"{day['date']} 代码格式异常: {s.get('code')}")
            if not isinstance(s.get("lianban"), int) or s["lianban"] < 1:
                errors.append(f"{day['date']} {s.get('code')} 连板异常: {s.get('lianban')}")
            if not str(s.get("sector") or "").strip():
                errors.append(f"{day['date']} {s.get('code')} 板块为空")
            close = s.get("close")
            if not s.get("detail_missing") and (not close or close <= 0):
                errors.append(f"{day['date']} {s.get('code')} 收盘价异常: {close}")
            # 连板衔接：上一交易日在名单里应为 +1，不在应为 1。
            # 停牌后复牌继续连板等情形会触发警告，属已知软异常。
            if prev:
                expected = prev[s["code"]]["lianban"] + 1 if s["code"] in prev else 1
                if s["lianban"] != expected:
                    warnings.append(
                        f"{day['date']} {s['code']} {s.get('name')} 连板 {s['lianban']}，"
                        f"按上一交易日推算应为 {expected}")
        if len(stocks) > 200:
            warnings.append(f"{day['date']} 涨停 {len(stocks)} 家，异常放大，请人工确认")
        prev = {s["code"]: s for s in stocks}

    detail_missing = sum(
        1 for d in days for s in d["stocks"] if s.get("detail_version") != 2)
    if detail_missing:
        warnings.append(f"{detail_missing} 条记录尚无详细字段（detail_version != 2）")

    print(f"交易日 {len(days)}，记录 {sum(len(d['stocks']) for d in days)}，"
          f"范围 {dates[0] if dates else '-'} ~ {dates[-1] if dates else '-'}")
    for w in warnings[:30]:
        print("⚠️", w)
    if len(warnings) > 30:
        print(f"⚠️ …另有 {len(warnings) - 30} 条警告")
    if errors:
        for e in errors[:30]:
            print("❌", e)
        print(f"❌ 校验失败：{len(errors)} 个硬错误")
        sys.exit(1)
    print("✅ 校验通过（硬错误 0）")


if __name__ == "__main__":
    main()
