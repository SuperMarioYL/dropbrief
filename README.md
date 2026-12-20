[English](./README.en.md) · [Website](https://dropbrief.lei6393.com) · [GitHub](https://github.com/SuperMarioYL/dropbrief)

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/presentation/hero-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="./assets/presentation/hero-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/presentation/hero-dark.svg">
  <img src="./assets/presentation/hero-light.svg" width="960" alt="Hero diagram">
</picture>

# dropbrief

**每次国产模型 drop，一条命令看清上线没、架构改没、哪个量化能用、值不值得换。**

dropbrief 把登记仓库状态、量化列表与选定配置字段差异组合成一份缓存发布简报；信创气隙环境用 `--offline` 读取随包分发的快照，零网络出站得到同样的结果。

## 为什么需要它

下载模型更新前，运维要在 reddit、HuggingFace、ModelScope 之间来回核对可用产物与配置差异。dropbrief 把这些输入集中到一份带时间戳的简报里，保存的简报也能为离线环境提供可检查的快照。

- **集中输入** — 发布元数据与前版配置组合为简报。
- **检查字段变化** — 差异保留旧值与新值。
- **读取保存快照** — 离线模式可读取已有简报。

## 它回答的四问

| 问题 | 子命令 | 数据来源 |
| --- | --- | --- |
| 上线没 | `dropbrief status` / `brief` | HF + ModelScope HTTP 探测与文件清单 |
| 架构改没 | `dropbrief diff` / `brief` | `config.json` 字段差分 vs 上一版，排除记录性字段 |
| 哪个量化能用 | `dropbrief status` / `brief` | 注册表声明的 FP8 / GGUF 仓库在线探测 |
| 值不值得换 | `dropbrief brief` | 架构变化 × 量化可用 × reconfig 成本的启发式 |

## 架构

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/presentation/architecture-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="./assets/presentation/architecture-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/presentation/architecture-dark.svg">
  <img src="./assets/presentation/architecture-light.svg" width="960" alt="Architecture diagram">
</picture>

登记表解析模型别名和前一版本；fetch 将配置 HTTP 元数据存入缓存；archdiff 比较展开后的选定字段；briefing 组合记录与规则式切换提示，snapshot 可不联网读取保存简报。

| 组件 | 职责 |
| --- | --- |
| `Model registry` | registry.py |
| `Fetch / snapshot` | fetch.py; snapshot.py |
| `Config-field diff` | archdiff.py |
| `Cached brief` | briefing.py |

## 快速开始

冷启动即离线：从仓库直接运行，读取随包分发的 Qwen3.8-27B 快照，零出站。

```bash
uvx --from git+https://github.com/SuperMarioYL/dropbrief.git dropbrief brief --offline qwen3.8-27b
```

或者从源码安装（Python 3.12+，使用 uv），并在仓库根目录运行示例：

```bash
git clone https://github.com/SuperMarioYL/dropbrief.git
cd dropbrief
uv venv .venv
uv pip install --python .venv/bin/python -e .
source .venv/bin/activate
```

比较两份完整合成配置，其中 hidden_size 变化，记录性名称字段也被修改。

```bash
.venv/bin/python examples/presentation-demo.py
```

## 实际运行示例

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/presentation/process-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="./assets/presentation/process-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/presentation/process-dark.svg">
  <img src="./assets/presentation/process-light.svg" width="960" alt="Process diagram">
</picture>

The production diff reports hidden_size changing from 128 to 256 while excluding _name_or_path.

```text
{
  "identical_compared_fields": false,
  "unchanged_fields": 2,
  "changes": [
    {
      "field": "hidden_size",
      "old": 128,
      "new": 256,
      "change": "changed"
    }
  ]
}
```

完整命令与输出保存在 [docs/demo-results.json](./docs/demo-results.json). 输入和复现代码均随仓提供。

![已有终端录制](./assets/demo.gif)

保留已有录制供参考；上方文字示例给出当前可复现的操作。

## 用法

CLI 提供以下操作。示例之外的命令需要替换成你的文件路径或标识。

```bash
dropbrief status qwen3.8-27b              # 联网：上线状态 + 量化清单（15 分钟缓存）
dropbrief diff qwen3.8-27b                # 联网：config.json 字段差分
dropbrief brief qwen3.8-27b --out ./briefs  # 联网：一屏简报，写入带日期的 Markdown
dropbrief brief qwen3.8-27b --save-snapshot # 同时写入离线快照 JSON
dropbrief brief --offline qwen3.8-27b       # 气隙：读取已保存快照
dropbrief families                          # 列出注册表家族
```

离线简报在标题行把数据来源标注为“离线快照（无网络出站）”。`dropbrief diff` 在没有注册前一版本的 drop 上以退出码 1 结束，与 `brief` 的同类情形一致。

配置没有可比较字段（空或错误形状的 config.json）时，diff 与简报会判定为无法确定架构是否变更，不会宣称架构完全一致；缺少非空字符串 model_type 的配置会被视为无效。上游探测的瞬时失败（传输错误或 HTTP 403/408/429/5xx 等）会以清晰的抓取错误返回，不会被缓存为“未上线”，也不会生成持有判定或覆盖已有快照。列表字段重排不再被报告为架构变更，快照与简报写入是原子的，写入失败时保留上一份有效文件。

## 气隙离线模式

信创/政企气隙环境没有出站。`dropbrief brief --offline <alias>` 从 `~/.dropbrief/snapshots/<alias>/brief.json`（可用 `DROPBRIEF_SNAPSHOT_DIR` 覆盖）读取快照，找不到时回退到随包分发的 `snapshots/`，全程不发起网络请求。

在联网机器上，`dropbrief brief <alias> --save-snapshot` 会把同一份 DropBrief JSON 写入 `~/.dropbrief/snapshots/<alias>/brief.json`；把该目录拷进气隙机器即可用 `--offline` 读取。

## 支持的模型家族

| 家族 | 厂商 | drop（alias） | 前一版本（arch 基线） |
| --- | --- | --- | --- |
| qwen3 | 阿里巴巴 | `qwen3.8-27b`、`qwen3.6-27b` | `qwen3.8-27b` → `qwen3.6-27b` |
| glm4 | 智谱 AI | `glm-4.5`、`glm-4` | `glm-4.5` → `glm-4` |
| deepseek | DeepSeek | `deepseek-v3`、`deepseek-v2.5` | `deepseek-v3` → `deepseek-v2.5` |
| kimi | 月之暗面 | `kimi-k2` | — |

别名解析宽松：`qwen3.8-27b`、`Qwen3.8-27B`、`Qwen/Qwen3.8-27B` 都指向同一条记录。当前覆盖 Qwen / GLM / DeepSeek / Kimi。

## 配置

docs/model-families.yaml 定义模型别名、源和 prior_alias。DROPBRIEF_CACHE_DIR 指定缓存，DROPBRIEF_SNAPSHOT_DIR 指定保存快照。离线快照随包分发，任意安装方式均可运行离线简报。

## 集成与职责分工

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/presentation/integrations-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="./assets/presentation/integrations-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/presentation/integrations-dark.svg">
  <img src="./assets/presentation/integrations-light.svg" width="960" alt="Integrations diagram">
</picture>

以下路径已有源码实现。按任务选择输入，并把生成的结果与项目一起保存。

| 路径 | 已实现职责 |
| --- | --- |
| Model YAML | Aliases and source repositories |
| HF / ModelScope HTTP | Configured metadata fetch |
| Config JSON | Selected field comparison |
| Offline snapshots | Saved DropBrief JSON |

## 非目标

dropbrief 只做下载前的决策简报，不做下载之后的活：

- 不下载或拉取模型权重，不运行或 benchmark 模型本身
- 不做 coding-agent 配置 diff，不做能力回归回放
- 不覆盖 Llama / Mistral 等非 CN 模型，不追踪自训练或微调模型
- 不做 Web UI、多用户/鉴权/云同步、实时推送或看板

## 限制与后续方向

- 文件列表显示可用，不代表该量化能在你的硬件运行。
- 被比较字段不变，不证明架构完全相同，也不证明能力提升来自训练。diff 会排除部分记录与 token 字段。
- 切换提示是简单启发式，不是部署建议；快照反映记录时刻，不代表当前可用性。

更可靠的部署指导需要元数据之外的负载基准与目标硬件证据。

## 许可与贡献

许可见 [LICENSE](./LICENSE). 反馈问题时请提供最小输入、执行命令和实际输出。
