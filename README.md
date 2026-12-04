# ziho 涨停复盘

每日涨停数据抓取与看板。数据来自开盘红接口，GitHub Actions 每天
北京时间 17:38 自动更新（休市跳过、缺失自动补抓最近 30 天）。

**看板**：GitHub Pages `docs/`（涨停梯队 / 今日重点关注 / 5 天断板池），
serv00 镜像在 https://ziho.ccwu.cc/ban/ 。

## 数据

- `all_history.json` — 全历史主数据。每只股票除代码、名称、连板、
  板块、收盘价外，还含涨停时间、板块代码、是否主线、一字板标记，
  以及换手率、成交额、封单量、流通市值等个股详情（schema v2）。
  统计范围含北交所 920 股票；历史接口不返回北交所，回补时按代码
  合并、不会删掉已有记录。
- `docs/data/index.json` — 看板索引：每日汇总、板块、重点关注、
  断板池（预计算，口径与旧 5.html 一致）。
- `docs/data/day/YYYY-MM-DD.json` — 单日梯队明细，页面按需加载。
- `alldays_data.json` / `10days_data.json` — 旧版派生文件，已停更，
  保留仅作历史参考，不要再引用。

## 脚本

- `daily_update.py` — 每日抓取（名单 + 个股详情），北京时间日期，
  30 天内缺失工作日自动补抓，详情大面积缺失时整天不入库。
- `backfill_details.py` — 给历史记录回补详细字段，可断点续跑；
  不覆盖原有名称/连板/板块/收盘价口径。
- `validate_data.py` — 数据校验，硬错误退出码 1（Actions 会失败告警）。
- `build_dashboard.py` — 生成 `docs/data/` 看板数据。
- `get_data.py` — 接口层：涨停名单、板块列表、个股盘口详情。
- `test.py` / `update_5d.py` — 旧版价池脚本，已停用（生成文件过大）。

## 本地运行

```bash
pip install requests
python -m unittest discover -s tests
python daily_update.py
python validate_data.py
python build_dashboard.py
```
