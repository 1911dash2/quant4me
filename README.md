# quant4me — A股盘后选股与策略监控框架

基于 **Polars + DuckDB/Parquet + FastAPI + React/ECharts** 构建的轻量、零运维、前瞻性分层 A 股选股研究看板。

## 快速启动

```bash
# 一键启动 Web 看板（默认监听 http://localhost:8000）
./scripts/start.sh
```

或在命令行直接使用：

```bash
# 1. 初始化内置演示行情（36只典型A股 × 3年日线，含 T+1 放量2倍 / T+2 放量3倍 案例）
.venv/bin/quant4me seed

# 2. 同步指定真实A股近3年日线
.venv/bin/quant4me sync --symbols 000001,600519,300750,688981

# 3. 执行选股并导出通达信自选股列表
.venv/bin/quant4me screen --preset volume_surge --export-tdx hits.txt

# 4. 统计历史信号胜率与 T+1/3/5/10 收益分布
.venv/bin/quant4me evaluate --preset volume_surge

# 5. 启动 Web 服务
.venv/bin/quant4me serve --port 8000
```
