# 阶段1 — 钉钉 Gateway 接入

## 目标
Hermes Agent 通过钉钉 Stream Mode 收发消息，验证双向通信。

## 前置条件
- Hermes Agent 已安装
- 钉钉开发者后台已创建企业内部应用
- 已获取 AppKey 和 AppSecret

## 任务清单 (4项)

| ID | 任务 | 状态 |
|----|------|------|
| p1-1 | 钉钉 Gateway 接入 — 安装依赖、配置凭证、验证双向通信 | pending |
| p1-2 | 编写 dingtalk-setup.md 配置文档 | pending |
| p1-3 | 编写 backend/app/config/dingtalk_config.py | pending |
| p1-4 | 验证钉钉消息到达 Hermes、回复推送到钉钉、延迟<3秒 | pending |

## 产出文件

- `docs/dingtalk-setup.md` — 钉钉配置详细步骤
- `backend/app/config/dingtalk_config.py` — 钉钉配置读取

## 验证标准
- [ ] 钉钉 DM 消息能到达 Hermes
- [ ] Hermes 回复能推送到钉钉
- [ ] 消息延迟 < 3 秒
