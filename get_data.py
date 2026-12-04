import json
import requests
import threading
import time
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

# 北京时间（UTC+8）。GitHub 运行机是 UTC，用 date.today() 会在
# 北京时间上午把"今日"算成昨天、任务延迟跨过 UTC 午夜又会跳成
# 北京时间今天而接口还没更新，导致整天数据被判定休市丢弃。
BJ_TZ = timezone(timedelta(hours=8))
TODAY = str(datetime.now(BJ_TZ).date())
# 重试配置
RETRY_TIMES = 3       # 最大重试次数
RETRY_DELAY = 0.3     # 重试间隔秒

# ========= 完全原样保留你的请求头，一字不改 =========
BASE_HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
    "Connection": "keep-alive",
    "Accept": "*/*",
    "User-Agent": "%E5%BC%80%E7%9B%98%E7%BA%A2/9 CFNetwork/1399 Darwin/22.1.0",
    "Accept-Language": "zh-CN,zh-Hans;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
}

# 接口配置
URL_TODAY = "https://apphwhq.kaipanhong.com/w1/api/index.php"
HOST_TODAY = "apphwhq.kaipanhong.com"

URL_HIST  = "https://apphis.kaipanhong.com/w1/api/index.php"
HOST_HIST  = "apphis.kaipanhong.com"

# 错误股票记录
error_stock_list = []

# 每线程复用一个 Session（keep-alive），回补上万条详情时明显更快
_thread_local = threading.local()


def _session():
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        sess = requests.Session()
        _thread_local.session = sess
    return sess

# ==============================
# 获取涨停列表：传日期自动判断（今日走当日接口，过去日期走历史接口）
# 接口返回的 Date 与查询日期是否一致由调用方校验，这里不丢弃数据：
# 当日接口在复盘更新前 Date 仍是上一交易日，丢弃会连那天一起丢。
# 历史接口对休市日返回 Date=查询日、StockList 为空。
# ==============================
def get_zt_list(query_date):
    if query_date == TODAY:
        url = URL_TODAY
        host = HOST_TODAY
        data = {
            "DeviceID": "",
            "PhoneOSNew": "2",
            "Red": "1",
            "Token": "",
            "UserID": "",
            "VerSion": "1.0.4",
            "a": "GetZhangTingTianTi",
            "apiv": "w45",
            "c": "FuPanLa"
        }
    else:
        url = URL_HIST
        host = HOST_HIST
        data = {
            "Date": query_date,
            "DeviceID": "",
            "PhoneOSNew": "2",
            "Red": "1",
            "Token": "",
            "UserID": "",
            "VerSion": "1.0.4",
            "a": "GetZhangTingTianTi",
            "apiv": "w45",
            "c": "FuPanLa"
        }

    headers = BASE_HEADERS.copy()
    headers["Host"] = host

    for retry in range(RETRY_TIMES):
        try:
            res = _session().post(url, headers=headers, data=data, timeout=15)
            return res.json()
        except Exception as e:
            print(f"【重试{retry+1}/{RETRY_TIMES}】获取涨停列表异常: {query_date}, 错误: {str(e)[:80]}")
            if retry < RETRY_TIMES - 1:
                time.sleep(RETRY_DELAY)
    return None

# ==============================
# 获取个股价格：带重试 + 价格0判定 + 错误记录
# ==============================
def get_price(code, query_date):
    url = ""
    host = ""
    data = {}

    if query_date == TODAY:
        url = URL_TODAY
        host = HOST_TODAY
        data = {
            "StockID": code,
            "DeviceID": "",
            "PhoneOSNew": "2",
            "Red": "1",
            "Token": "",
            "UserID": "",
            "VerSion": "1.0.4",
            "a": "GetStockPanKou_Narrow",
            "apiv": "w45",
            "c": "StockL2Data"
        }
    else:
        url = URL_HIST
        host = HOST_HIST
        data = {
            "StockID": code,
            "Day": query_date,
            "DeviceID": "",
            "PhoneOSNew": "2",
            "Red": "1",
            "Token": "",
            "UserID": "",
            "VerSion": "1.0.4",
            "a": "GetStockPanKou",
            "apiv": "w45",
            "c": "StockL2History"
        }

    headers = BASE_HEADERS.copy()
    headers["Host"] = host

    price = 0.0
    for retry in range(RETRY_TIMES):
        try:
            resp = _session().post(url, headers=headers, data=data, timeout=10)
            j = resp.json()
            px = float(j["real"]["last_px"])
            price = round(px, 2)
            # 价格正常直接返回
            if price > 0:
                return price
        except Exception as e:
            print(f"【重试{retry+1}/{RETRY_TIMES}】{code} {query_date} 请求异常: {str(e)[:60]}")
        
        # 价格为0且不是最后一次，等待后重试
        if retry < RETRY_TIMES - 1:
            time.sleep(RETRY_DELAY)

    # 重试完还是0，记入错误列表
    err_msg = f"股票{code} 日期{query_date} 重试{RETRY_TIMES}次仍获取价格为0"
    print(err_msg)
    error_stock_list.append({"code": code, "date": query_date, "price": 0.0})
    return 0.0

# ==============================
# 打印错误报告
# ==============================
def print_error_report():
    if not error_stock_list:
        print("\n✅ 所有股票价格获取正常，无错误记录")
        return
    print("\n==================== 错误报告 ====================")
    for item in error_stock_list:
        print(f"❌ 代码:{item['code']} 日期:{item['date']} 价格异常:0.0")
    print("==================================================\n")


# ==============================
# 详细数据：涨停名单行 + 个股盘口
# StockList 每行 11 个字段（2026-12-04 用 166 天数据核对）：
# [代码, 名称, 连板, 涨停时间戳, 板块代码, 板块, 标记6, 是否主线板块,
#  板块涨停家数, 流通市值量级数值, 板块成交额]
# 标记6 与 09:25 涨停高度相关、疑似一字板标记，但未经源站文档证实，
# 因此只以 raw_flags 原样保存；页面上的一字板用开高低收相等来判定。
# ==============================
def normalize_zt_row(row):
    """把 StockList 的一行数组转成带字段名的 dict。"""
    def at(i, default=None):
        return row[i] if len(row) > i else default

    ts = at(3)
    limit_time = None
    if isinstance(ts, (int, float)) and ts > 0:
        limit_time = datetime.fromtimestamp(ts, BJ_TZ).strftime("%H:%M:%S")
    return {
        "code": str(at(0, "")),
        "name": at(1, ""),
        "lianban": at(2),
        "limit_time": limit_time,
        "limit_ts": ts,
        "sector_code": str(at(4, "") or ""),
        "sector": at(5) or "未知",
        "raw_flags": [at(6), at(7)],
        "in_main_sector": bool(at(7)),
        "sector_count": at(8),
        "source_float_value": at(9),
        "sector_amount": at(10),
    }


def normalize_sectors(zhushu_list):
    """ZhuShuList: [板块代码, 板块名, 家数, 板块成交额, 成分股代码串]。"""
    sectors = []
    for row in zhushu_list or []:
        if not isinstance(row, (list, tuple)) or len(row) < 4:
            continue
        codes = []
        if len(row) > 4 and isinstance(row[4], str) and row[4]:
            codes = [c for c in row[4].split(",") if c]
        sectors.append({
            "code": str(row[0] or ""),
            "name": row[1],
            "count": row[2],
            "amount": row[3],
            "codes": codes,
        })
    return sectors


def _num(value):
    try:
        if value is None or value == "":
            return None
        num = float(value)
        return int(num) if num.is_integer() and abs(num) >= 100 else num
    except (TypeError, ValueError):
        return None


def normalize_stock_detail(payload):
    """把 GetStockPanKou 返回转成稳定字段；取不到的字段为 None。"""
    if not isinstance(payload, dict):
        return None
    real = payload.get("real") or {}
    weituo = payload.get("weituo") or {}
    b1 = weituo.get("b1") or [None, None]
    close = _num(real.get("last_px"))
    bid1_volume = _num(b1[1]) if len(b1) > 1 else None
    detail = {
        "detail_version": 2,
        "pre_close": _num(payload.get("preclose_px")),
        "open": _num(real.get("open_px")),
        "high": _num(real.get("high_px")),
        "low": _num(real.get("low_px")),
        "close": round(close, 2) if close else None,
        "change_pct": _num(real.get("px_change_rate")),
        "avg_price": _num(real.get("avg_px")),
        "turnover_rate": _num(real.get("turnover_ratio")),
        # total_amount 的单位是手：成交额 / 均价 / 100 与它吻合（样本核对）
        "volume_lots": _num(real.get("total_amount")),
        "amount": _num(real.get("total_turnover")),
        "volume_ratio": _num(real.get("vol_ratio")),
        "limit_up_price": _num(real.get("up_px")),
        "limit_down_price": _num(real.get("down_px")),
        "amplitude": _num(real.get("amplitude")),
        "float_shares": _num(real.get("circulation_amount")),
        "float_value": _num(real.get("circulation_value")),
        "total_shares": _num(real.get("total_shares")),
        "market_value": _num(real.get("market_value")),
        "actual_float_value": _num(real.get("actualcirculation_value")),
        "pe": _num(real.get("pe_rate")),
        "pb": _num(real.get("dyn_pb_rate")),
        "bid1_volume_lots": bid1_volume,
        "bid_total_volume_lots": _num(weituo.get("totalb")),
    }
    # 封单额估算：买一量(手) × 100 × 涨停价
    if bid1_volume and close:
        detail["seal_amount_est"] = round(bid1_volume * 100 * close)
    else:
        detail["seal_amount_est"] = None
    # 一字板：开=高=低=收（用行情判定，不依赖未证实的源标记位）
    o, h, l = detail["open"], detail["high"], detail["low"]
    detail["is_one_word"] = bool(
        close and o and h and l and o == h == l == close
    )
    return detail


def get_stock_detail(code, query_date):
    """获取个股当日详细盘口；失败返回 None 并记入错误列表。"""
    if query_date == TODAY:
        url, host = URL_TODAY, HOST_TODAY
        data = {
            "StockID": code, "DeviceID": "", "PhoneOSNew": "2", "Red": "1",
            "Token": "", "UserID": "", "VerSion": "1.0.4",
            "a": "GetStockPanKou_Narrow", "apiv": "w45", "c": "StockL2Data",
        }
    else:
        url, host = URL_HIST, HOST_HIST
        data = {
            "StockID": code, "Day": query_date, "DeviceID": "",
            "PhoneOSNew": "2", "Red": "1", "Token": "", "UserID": "",
            "VerSion": "1.0.4", "a": "GetStockPanKou", "apiv": "w45",
            "c": "StockL2History",
        }
    headers = BASE_HEADERS.copy()
    headers["Host"] = host
    for retry in range(RETRY_TIMES):
        try:
            resp = _session().post(url, headers=headers, data=data, timeout=10)
            detail = normalize_stock_detail(resp.json())
            if detail and detail.get("close"):
                return detail
        except Exception as e:
            print(f"【重试{retry+1}/{RETRY_TIMES}】{code} {query_date} 详情异常: {str(e)[:60]}")
        if retry < RETRY_TIMES - 1:
            time.sleep(RETRY_DELAY)
    error_stock_list.append({"code": code, "date": query_date, "price": 0.0})
    return None
