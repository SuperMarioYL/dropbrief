[简体中文](./README.md) · [Website](https://dropbrief.lei6393.com) · [GitHub](https://github.com/SuperMarioYL/dropbrief)

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/presentation/hero-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="./assets/presentation/hero-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/presentation/hero-dark.svg">
  <img src="./assets/presentation/hero-light.svg" width="960" alt="Hero diagram">
</picture>

# dropbrief

**One command per Chinese model drop: is it live, did the architecture change, which quant is usable, is it worth switching?**

dropbrief combines registered repository status, quantization listings and selected configuration-field differences into a cached release brief. Air-gapped environments read the snapshot shipped inside the package with `--offline`, getting the same result with zero network egress.

## Why use it

Before downloading a model update, operators check available artifacts and configuration differences across reddit, HuggingFace and ModelScope. dropbrief gathers those inputs into one dated brief, and a saved brief gives an offline environment a snapshot to inspect.

- **Consolidate inputs** — Release metadata and prior configuration share one brief.
- **Inspect field changes** — Differences retain old and new values.
- **Read saved snapshots** — Offline mode can consume a previously saved brief.

## The four questions it answers

| Question | Subcommand | Data source |
| --- | --- | --- |
| Is it live? | `dropbrief status` / `brief` | HF + ModelScope HTTP probes and file listing |
| Did the architecture change? | `dropbrief diff` / `brief` | `config.json` field diff against the prior drop, excluding bookkeeping fields |
| Which quant is usable? | `dropbrief status` / `brief` | Live probes of registered FP8 / GGUF repos |
| Is it worth switching? | `dropbrief brief` | Heuristic over architecture change × quant availability × reconfig cost |

## Architecture

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/presentation/architecture-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="./assets/presentation/architecture-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/presentation/architecture-dark.svg">
  <img src="./assets/presentation/architecture-light.svg" width="960" alt="Architecture diagram">
</picture>

The registry resolves model aliases and prior versions. Fetch collects configured HTTP metadata into a cache; archdiff compares flattened selected fields. Briefing combines those records with a rule-based switch hint, while snapshot loads saved briefs without a live fetch.

| Component | Responsibility |
| --- | --- |
| `Model registry` | registry.py |
| `Fetch / snapshot` | fetch.py; snapshot.py |
| `Config-field diff` | archdiff.py |
| `Cached brief` | briefing.py |

## Quickstart

Cold start works offline: run directly from the repository and read the Qwen3.8-27B snapshot shipped in the package, with zero egress.

```bash
uvx --from git+https://github.com/SuperMarioYL/dropbrief.git dropbrief brief --offline qwen3.8-27b
```

Or install from source (Python 3.12+, using uv) and run the example from the repository root:

```bash
git clone https://github.com/SuperMarioYL/dropbrief.git
cd dropbrief
uv venv .venv
uv pip install --python .venv/bin/python -e .
source .venv/bin/activate
```

Compare two complete synthetic configurations with a changed hidden_size and a renamed bookkeeping field.

```bash
.venv/bin/python examples/presentation-demo.py
```

## Recorded demo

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

The complete command and output are recorded in [docs/demo-results.json](./docs/demo-results.json). Inputs and reproduction code are included in the repository.

![Existing terminal recording](./assets/demo.gif)

The existing recording is retained for context; the text example above documents the reproducible scenario.

## Usage

The CLI exposes the following operations. Commands after the example use your own paths or identifiers.

```bash
dropbrief status qwen3.8-27b                # online: live status + quant inventory (15-min cache)
dropbrief diff qwen3.8-27b                  # online: config.json field diff
dropbrief brief qwen3.8-27b --out ./briefs  # online: one-screen brief, writes dated Markdown
dropbrief brief qwen3.8-27b --save-snapshot # also write the offline snapshot JSON
dropbrief brief --offline qwen3.8-27b       # air-gap: read a saved snapshot
dropbrief families                          # list registered families
```

An offline brief names its source as an offline snapshot (no network egress) in its header line. `dropbrief diff` exits 1 for a drop with no registered prior version, matching `brief` for the same condition.

When a configuration has no comparable fields (an empty or error-shaped config.json), diff and the brief report the architecture as indeterminate rather than identical; a config without a non-empty string model_type is treated as invalid. Transient probe failures (transport errors or HTTP 403/408/429/5xx) surface as a clean fetch error instead of being cached as not live, and they do not produce a hold verdict or overwrite an existing snapshot. Reordering a list-valued field is no longer reported as an architecture change, and snapshot and briefing writes are atomic so a failed write keeps the previous valid file.

## Air-gap offline mode

Air-gapped environments have no outbound access. `dropbrief brief --offline <alias>` reads `~/.dropbrief/snapshots/<alias>/brief.json` (override with `DROPBRIEF_SNAPSHOT_DIR`), falls back to the `snapshots/` directory shipped in the package, and makes no network request.

On a connected machine, `dropbrief brief <alias> --save-snapshot` writes the same DropBrief JSON to `~/.dropbrief/snapshots/<alias>/brief.json`; copy that directory to the air-gapped machine and read it with `--offline`.

## Supported model families

| Family | Vendor | Drops (alias) | Prior baseline |
| --- | --- | --- | --- |
| qwen3 | Alibaba | `qwen3.8-27b`, `qwen3.6-27b` | `qwen3.8-27b` → `qwen3.6-27b` |
| glm4 | Zhipu AI | `glm-4.5`, `glm-4` | `glm-4.5` → `glm-4` |
| deepseek | DeepSeek | `deepseek-v3`, `deepseek-v2.5` | `deepseek-v3` → `deepseek-v2.5` |
| kimi | Moonshot AI | `kimi-k2` | — |

Alias resolution is permissive: `qwen3.8-27b`, `Qwen3.8-27B` and `Qwen/Qwen3.8-27B` all resolve to the same record. Coverage is currently Qwen / GLM / DeepSeek / Kimi.

## Configuration

docs/model-families.yaml owns registered model aliases, sources and prior_alias. DROPBRIEF_CACHE_DIR selects the cache; DROPBRIEF_SNAPSHOT_DIR selects saved snapshots. Offline snapshots ship inside the package, so `dropbrief brief --offline` works from any install.

## Integrations and responsibilities

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="./assets/presentation/integrations-mobile-dark.svg">
  <source media="(max-width: 600px)" srcset="./assets/presentation/integrations-mobile-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="./assets/presentation/integrations-dark.svg">
  <img src="./assets/presentation/integrations-light.svg" width="960" alt="Integrations diagram">
</picture>

The following routes are implemented in the source. Choose the input that matches your task and keep the resulting artifact with your project.

| Route | Implemented role |
| --- | --- |
| Model YAML | Aliases and source repositories |
| HF / ModelScope HTTP | Configured metadata fetch |
| Config JSON | Selected field comparison |
| Offline snapshots | Saved DropBrief JSON |

## Non-goals

dropbrief is a pre-download decision brief only; it does not do post-download work:

- It does not download or pull model weights, and does not run or benchmark the model itself
- It does not diff coding-agent configuration or replay capability regressions
- It does not cover non-CN models such as Llama / Mistral, and does not track custom-trained or fine-tuned models
- It does not provide a web UI, multi-user auth/cloud sync, push notifications or a dashboard

## Limits and next steps

- An available file listing does not establish that its quantization runs on your hardware.
- Unchanged compared fields do not prove identical architecture or that capability gains came from training. The diff excludes several bookkeeping and token fields.
- The switch hint is a simple heuristic, not a deployment recommendation. Snapshots describe their recorded time, not current availability.

More reliable deployment guidance requires workload benchmarks and target-hardware evidence beyond metadata.

## License and contributions

See [LICENSE](./LICENSE). When reporting an issue, include a minimal input, the command, and the observed output.
