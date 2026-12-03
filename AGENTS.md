# quant4me 项目协作与 Agent 开发规范

本文件由所有协作者与 AI Coding Agent 共同遵守，确保项目架构洁净、测试可靠、版本同步一致。

---

## 1. 架构与编码边界

1. **严格单向分层依赖**：
   `core -> storage / providers -> universe / factors -> strategies -> evaluator / pipelines -> api / cli -> web`
   禁止下层模块反向导入上层模块；所有第三方行情字段必须在 `providers/` 内归一化为 `BARS_SCHEMA`（成交量统一单位为**手**）。
2. **零冲突策略扩展**：
   新增选股策略直接在 `src/quant4me/strategies/` 下新建 `.py` 文件并继承 `BaseStrategy` + `@register_strategy`（框架自动扫描发现，无需修改 `registry.py`）；默认参数由策略的 `ParamModel` 自动定义，用户调参预设持久化在 `quant4me.duckdb` 的 `strategy_presets` 表中并在 WebUI 参数面板渲染。
3. **严禁未来函数**：
   策略 `scan_signals_df` 中绝对禁止出现负偏移（如 `shift(-k)`）；未来收益统计统一由 `SignalEvaluator` 计算。
4. **A股视觉规范**：
   所有前端展示与 K 线图表严格遵循 **红涨（`#ef4444`）绿跌（`#22c55e`）**。
5. **前端单源构建规范**：
   前端源码统一在 `web/src/`（React + TypeScript + ECharts）维护，不再手工修改静态 HTML；修改前端后执行 `./scripts/build_web.sh`，将编译产物输出至受控目录 `src/quant4me/api/static/` 并随版本提交，以保持零 Node 环境开箱即用。
6. **中英双语代码注释规范**：
   所有新增或修改的代码文件，其模块/类/函数 Docstring 及关键行内注释统一采用 **中英双语（中文 / English）** 编写，便于双语阅读与维护。

---

## 2. 运行环境与测试门禁

1. **统一使用项目虚拟环境**：
   Python 依赖与运行入口均位于 `.venv/`（`.venv/bin/python3`、`.venv/bin/uv`、`.venv/bin/quant4me`）。
2. **测试门禁**：
   任何代码改动或策略新增后，必须执行以下命令并确保 **全部通过**（0 失败）：
   ```bash
   .venv/bin/pytest -v
   ```
3. **双栈服务启动**：
   启动 Web 看板默认使用 `./scripts/start.sh`（同时监听 IPv4 `0.0.0.0:8000` 与 IPv6 `[::]:8000`）。

---

## 3. 文档与变更记录同步规范

每次完成功能新增、Bug 修复、重构或配置调整后（随同一次提交一起）：
1. **自动追加变更日志**：在 [`docs/CHANGELOG.md`](docs/CHANGELOG.md) 顶部按当天日期**倒序（最新在前）简洁追加** 1~3 条改动要点（说明改了什么能力、接口或行为，不贴大段代码）。
2. **同步受影响文档**：若改动涉及 CLI 命令、REST 接口、目录结构或架构约定，同步更新 `README.md` 与 `docs/ARCHITECTURE.md` / `docs/STRATEGY_GUIDE.md`。

---

## 4. Git 自动提交与推送规范（方案 B）

每当一个独立的开发、修复或文档任务完成，且已更新 `docs/CHANGELOG.md` 与 `.venv/bin/pytest -v` 全部通过后，自动执行以下提交流程：

1. **检查工作区状态**：
   运行 `git status` 与 `git diff`，确认只暂存受控源码、配置、文档与测试文件；**严禁提交** `data/`、`.venv/`、`node_modules/`、`web/dist/`、`uv.lock`、密钥或临时调试文件（`src/quant4me/api/static/` 为受控前端构建产物除外）。
2. **规范化中英双语提交（Bilingual Conventional Commits）**：
   使用清晰的前缀提交：`feat:`、`fix:`、`docs:`、`refactor:`、`test:`、`chore:`，提交信息（标题或正文）需包含 **中英双语说明**（例如 `feat: add FactorEngine / 新增五大类 OHLCV 因子引擎`）。
3. **自动推送远程**：
   在当前所在分支执行 `git push`（**严禁使用 `--force` 强推**）。
4. **例外处理**：
   - 若测试未通过，或用户当次明确指示“先不提交 / 仅本地测试”，则不执行提交与推送。
   - 若 `git push` 因网络或 SSH 连接超时失败，保留本地 commit 并在回复中附上 commit hash 与推送提示，方便用户在本地终端推送。
