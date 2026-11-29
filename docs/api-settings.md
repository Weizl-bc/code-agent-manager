# 系统设置 API — Claude 模型配置

## 概述

系统设置模块管理「Claude 可用模型清单」与「默认模型」，供实例创建等场景
读取，实现模型配置的**单一事实来源**（single source of truth）。

- 存储：扁平 JSON 文件，默认落在项目 `config/models.json`，无外部依赖、无需迁移。
- 进程内单例：通过 `get_instance()` 获取，应用启动时在 `app/main.py` 注入装配。
- 首次启动（配置不存在）时回落内置默认清单，不落盘；有写操作后立即持久化。
- 语义校验失败返回 HTTP 422（中文错误信息）。

相关代码：

| 文件 | 职责 |
|------|------|
| `backend/app/config/model_settings.py` | `ModelSettings` 单例、JSON 持久化、语义校验 |
| `backend/app/api/settings.py` | `/api/settings/models` 路由 |
| `backend/app/api/schemas.py` | 请求/响应模型 (Pydantic) |

## 默认配置

内置默认清单（短别名，与 Claude Code 的 `--model` 取值一致；可在设置页改为完整
模型 ID 如 `claude-opus-5`）：

```json
{
  "available_models": ["fable", "sonnet", "opus", "haiku"],
  "default_model": "fable"
}
```

## 接口

### 1. 读取模型配置

```
GET /api/settings/models
```

读取当前可用模型清单与默认模型。

**响应 200**

```json
{
  "available_models": ["fable", "sonnet", "opus", "haiku"],
  "default_model": "fable",
  "updated_at": ""
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `available_models` | string[] | 可用模型标识列表（≥1，≤20 项） |
| `default_model` | string | 默认模型，必须在 `available_models` 内 |
| `updated_at` | string | 最近一次更新时的 ISO 时间；从未更新过为空字符串 |

### 2. 更新模型配置

```
PUT /api/settings/models
```

整单更新可用模型清单与默认模型，成功即持久化落盘（原子写入：先写临时文件再 `rename`）。

**请求体**

```json
{
  "available_models": ["claude-sonnet-5", "claude-haiku-4-5"],
  "default_model": "claude-sonnet-5"
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `available_models` | string[] | 是 | 可用模型标识列表 |
| `default_model` | string | 是 | 默认模型，必须出现在 `available_models` 中 |

**响应 200** — 更新后的完整配置（结构同 GET）。

**错误响应**

| 状态码 | 错误场景 | detail |
|--------|---------|--------|
| 422 | 可用模型为空 / 非字符串 | `可用模型不能为空` / `模型标识必须为字符串` |
| 422 | 模型标识存在空白项 / 过长 | `可用模型存在空白项` / `模型标识过长: ...` |
| 422 | 清单存在重复 | `可用模型存在重复项` |
| 422 | 默认模型为空 / 过长 | `默认模型不能为空` / `模型标识过长: ...` |
| 422 | 默认模型不在清单内 | `默认模型不在可用模型中` |
| 422 | 清单超过 20 项 | `可用模型过多 (最多 20 个)` |

## 请求侧模型解析

`ModelSettings.resolve_request_model(raw)` 供实例创建等场景使用：

- `raw` 为 `null`（调用方未指定）→ 返回当前默认模型；
- `raw` 非空 → 必须在可用清单内，否则抛中文 `ValueError`。

## 实例创建接入

`POST /api/instances` 的 `model` 字段为可选：

| 调用方行为 | 实例实际使用的模型 |
|-----------|-------------------|
| 不传 `model` | 系统设置的 `default_model` |
| 传 `model` 且在清单内 | 传入值 |
| 传 `model` 但不在清单内 | 422（由 resolve 校验抛出） |

## 持久化说明

- 配置文件路径：`CAM_CONFIG_DIR/models.json`（`CAM_CONFIG_DIR` 未设置时为
  `backend/config/`）。该目录连同 `backend/data/`、`backend/logs/` 已由 `.gitignore`
  忽略，不会提交到仓库。
- 本地环境变量（含 PG 口令）不入库：`backend/.env` 已被忽略，模板见 `backend/.env.example`。
- 首次启动配置不存在 → 回落内置默认清单（只读场景无副作用）；执行一次写操作后落盘。
- 落盘失败（如目录只读）仅记录日志，不阻断运行；页面此时返回内存中的最新状态。
- 测试隔离：`ModelSettings(file_path=tmp_path)` + `reset()` 可重建单例。

## 相关文档

- [实现路径](implementation-path.md)
- [接口架构](architecture.md)