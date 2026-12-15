import json
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

from build_dashboard import break_pool_for
from get_data import (
    get_stock_detail,
    get_zt_list,
    normalize_sectors,
    normalize_zt_row,
    print_error_report,
)

# 北京时间（UTC+8），不要用运行机的 UTC 日期
BJ_TZ = timezone(timedelta(hours=8))
NOW_BJ = datetime.now(BJ_TZ)
TODAY = str(NOW_BJ.date())
MAX_WORKERS = 10
# 补抓窗口：最近多少个自然日内缺失的工作日都尝试补回。
# GitHub 定时任务经常延迟数小时甚至一整天，只抓"当天"会永久丢数据
# （2026-12-01 的任务延迟到 12-02 下午才跑，接口 Date 还停在 12-01，
# 旧逻辑判定休市把整天丢弃，12-01、12-02 两天都没了）。
BACKFILL_DAYS = 30
# 当天数据只在北京时间 17 点后抓（复盘更新后）；17 点前接口 Date
# 可能还没滚到当天，抓早了也可能是不完整的列表。错过当天没关系，
# 后续运行会把当天作为过去日期从历史接口补回。
TODAY_FETCH_HOUR = 17


def fetch_day(query_date):
    """抓某一天的涨停列表+收盘价。休市/接口未更新/无数据返回 None。"""
    zt_data = get_zt_list(query_date)

    if not zt_data or not isinstance(zt_data, dict):
        print(f"⚠️ {query_date} 接口无返回，跳过")
        return None
    # 接口返回日期必须与查询日期一致：
    # 当日接口复盘更新前 Date 还是上一交易日，此时不能把那天的数据
    # 记到今天头上，也不能丢弃——等它成为过去日期再走历史接口补。
    if zt_data.get("Date", "") != query_date:
        print(f"⚠️ {query_date} 接口返回日期{zt_data.get('Date')}，尚未更新，跳过（后续自动补抓）")
        return None
    stock_list = zt_data.get("StockList") or []
    if not stock_list:
        print(f"⚠️ {query_date} 涨停列表为空（休市），跳过")
        return None

    print(f"✅ {query_date} 涨停数：{len(stock_list)}")

    rows = [normalize_zt_row(s) for s in stock_list]
    # 多线程获取个股详细盘口（过去日期自动走历史接口）。
    # 以前这里只取收盘价，换手/成交额/封单/市值等字段全被丢弃。
    detail_map = {}
    with ThreadPoolExecutor(MAX_WORKERS) as exe:
        task_map = {
            exe.submit(get_stock_detail, r["code"], query_date): r["code"]
            for r in rows
        }
        for fut in as_completed(task_map):
            detail_map[task_map[fut]] = fut.result()

    stocks = []
    missing = 0
    for row in rows:
        detail = detail_map.get(row["code"])
        stock = dict(row)
        if detail:
            stock.update(detail)
        else:
            missing += 1
            stock["close"] = None
            stock["detail_missing"] = True
        stocks.append(stock)

    # 详情大面积缺失说明接口异常，整天不入库，等后续补抓；
    # 个别缺失则保留名单并标记，页面上显示为缺失而不是假数据。
    if rows and missing / len(rows) > 0.05:
        print(f"⚠️ {query_date} 详情缺失 {missing}/{len(rows)}，整天暂不入库")
        return None

    return {
        "date": query_date,
        "schema_version": 2,
        "fetched_at": datetime.now(BJ_TZ).isoformat(timespec="seconds"),
        "sectors": normalize_sectors(zt_data.get("ZhuShuList")),
        "stocks": stocks,
    }


def fill_break_quotes(history, dates):
    """给指定日期补断板池个股的当日实际行情（收盘/涨跌幅/换手/成交额）。"""
    days = sorted(history["days"], key=lambda d: d["date"])
    by_date = {d["date"]: (i, d) for i, d in enumerate(days)}
    tasks = {}
    for date in dates:
        if date not in by_date:
            continue
        idx, day = by_date[date]
        quotes = day.setdefault("break_quotes", {})
        for item in break_pool_for(days, idx):
            if item["code"] not in quotes:
                tasks[(date, item["code"])] = None
    if not tasks:
        return 0
    with ThreadPoolExecutor(MAX_WORKERS) as exe:
        fut_map = {exe.submit(get_stock_detail, code, date): (date, code)
                   for date, code in tasks}
        for fut in as_completed(fut_map):
            date, code = fut_map[fut]
            detail = fut.result()
            if detail and detail.get("close"):
                by_date[date][1]["break_quotes"][code] = {
                    k: detail.get(k)
                    for k in ("close", "change_pct", "turnover_rate", "amount",
                              "volume_lots")}
    filled = sum(1 for date, code in tasks
                 if code in by_date[date][1]["break_quotes"])
    print(f"💙 断板行情补齐 {filled}/{len(tasks)}")
    return filled


def _known_volume(day, code):
    for s in day["stocks"]:
        if s["code"] == code:
            return s.get("volume_lots")
    quote = (day.get("break_quotes") or {}).get(code) or {}
    return quote.get("volume_lots")


def fill_vol_vs_yday(history, dates):
    """给指定日期的涨停股与断板池补「今日量/昨日量」比值。"""
    days = sorted(history["days"], key=lambda d: d["date"])
    by_date = {d["date"]: i for i, d in enumerate(days)}
    # 需要抓的昨日成交量：(昨日日期, 代码)
    tasks = {}
    targets = []  # (记录dict, 今日量, 昨日日期, 代码)
    for date in dates:
        idx = by_date.get(date)
        if not idx:
            continue
        day, prev = days[idx], days[idx - 1]
        for s in day["stocks"]:
            if s.get("vol_vs_yday") is None and s.get("volume_lots"):
                targets.append((s, s["volume_lots"], prev["date"], s["code"]))
        for code, quote in (day.get("break_quotes") or {}).items():
            if quote.get("vol_vs_yday") is None and quote.get("volume_lots"):
                targets.append((quote, quote["volume_lots"], prev["date"], code))
    for _, _, prev_date, code in targets:
        prev = days[by_date[prev_date]]
        if _known_volume(prev, code) is None:
            tasks[(prev_date, code)] = None
    fetched = {}
    if tasks:
        with ThreadPoolExecutor(MAX_WORKERS) as exe:
            fut_map = {exe.submit(get_stock_detail, code, date): (date, code)
                       for date, code in tasks}
            for fut in as_completed(fut_map):
                detail = fut.result()
                if detail and detail.get("volume_lots"):
                    fetched[fut_map[fut]] = detail["volume_lots"]
    filled = 0
    for record, today_vol, prev_date, code in targets:
        prev_vol = _known_volume(days[by_date[prev_date]], code) \
            or fetched.get((prev_date, code))
        if prev_vol:
            record["vol_vs_yday"] = round(today_vol / prev_vol, 2)
            filled += 1
    if targets:
        print(f"📊 量比昨日补齐 {filled}/{len(targets)}")
    return filled


if __name__ == "__main__":
    print(f"📅 北京时间：{NOW_BJ.strftime('%Y-%m-%d %H:%M')}，今日日期：{TODAY}")

    # 读取历史库
    try:
        with open("all_history.json", "r", encoding="utf-8") as f:
            history = json.load(f)
    except Exception:
        history = {"days": []}
    existing = {d["date"] for d in history["days"]}

    # 候选日期：补抓窗口内缺失的工作日（含今天）
    candidates = []
    for offset in range(BACKFILL_DAYS, -1, -1):
        day = NOW_BJ.date() - timedelta(days=offset)
        if day.weekday() >= 5:  # 周六周日不抓
            continue
        day_str = str(day)
        if day_str in existing:
            continue
        if day_str == TODAY and NOW_BJ.hour < TODAY_FETCH_HOUR:
            print(f"⚠️ {TODAY} 未到{TODAY_FETCH_HOUR}点，当天数据暂不抓，后续自动补抓")
            continue
        candidates.append(day_str)

    # 最近 10 天里断板行情还没补齐的日期（自愈：某天抓取失败下次补）
    recent_missing = [d["date"] for d in
                      sorted(history["days"], key=lambda x: x["date"])[-10:]
                      if "break_quotes" not in d
                      or any(s.get("vol_vs_yday") is None for s in d["stocks"])]
    if not candidates and not recent_missing:
        print("✅ 最近数据完整，无需抓取")
        exit()

    print(f"🔍 待抓取日期：{candidates}")
    added = []
    for query_date in candidates:
        result = fetch_day(query_date)
        if result:
            history["days"].append(result)
            added.append(query_date)

    history["days"].sort(key=lambda x: x["date"])
    filled = fill_break_quotes(history, added + recent_missing)
    filled += fill_vol_vs_yday(history, added + recent_missing)
    if not added and not filled:
        # 不写文件，避免无意义的提交；缺失日期下次运行继续补
        print("⚠️ 本次没有新增数据（休市或接口未更新），历史库不改动")
        exit()

    history["schema_version"] = 2
    history["updated_at"] = datetime.now(BJ_TZ).isoformat(timespec="seconds")
    with open("all_history.json", "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, separators=(",", ":"))

    print(f"✅ 已入库日期：{added}，历史总库共 {len(history['days'])} 个交易日")

    # 打印价格获取失败的错误报告
    print_error_report()
