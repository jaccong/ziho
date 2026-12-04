import json
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

# 导入你刚才的get_data.py
from get_data import get_zt_list, get_price, print_error_report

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

    # 多线程调用get_data.py的get_price（过去日期自动走历史接口）
    price_map = {}
    with ThreadPoolExecutor(MAX_WORKERS) as exe:
        task_map = {exe.submit(get_price, s[0], query_date): s[0] for s in stock_list}
        for fut in as_completed(task_map):
            price_map[task_map[fut]] = fut.result()

    return {
        "date": query_date,
        "stocks": [
            {
                "code": s[0],
                "name": s[1],
                "lianban": s[2],
                "sector": s[5] if len(s) >= 6 else "未知",
                "close": price_map.get(s[0], 0.0)
            } for s in stock_list
        ]
    }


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

    if not candidates:
        print("✅ 最近数据完整，无需抓取")
        exit()

    print(f"🔍 待抓取日期：{candidates}")
    added = []
    for query_date in candidates:
        result = fetch_day(query_date)
        if result:
            history["days"].append(result)
            added.append(query_date)

    if not added:
        # 不写文件，避免无意义的提交；缺失日期下次运行继续补
        print("⚠️ 本次没有新增数据（休市或接口未更新），历史库不改动")
        exit()

    history["days"].sort(key=lambda x: x["date"])
    with open("all_history.json", "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)

    print(f"✅ 已入库日期：{added}，历史总库共 {len(history['days'])} 个交易日")

    # 打印价格获取失败的错误报告
    print_error_report()
