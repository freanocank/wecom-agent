# WeCom Agent

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-Codex-blue.svg)](SKILL.md)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![CI](https://github.com/freanocank/wecom-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/freanocank/wecom-agent/actions/workflows/ci.yml)

[Documentation](https://wecom-agent.readthedocs.io/en/latest/) | [English](README.md) | 中文

WeCom Agent 支持在企业授权范围内检索和导出聊天记录及缓存媒体，也能通过企业微信官方 CLI 处理在线文档和表格。本地工具包含数据库解密功能。

本项目由第三方独立维护。处理企业数据前请确认[授权范围和数据用途](SECURITY.md)。

[在线文档和表格](#在线文档和表格) · [MCP](#mcp) · [隐私与安全](#隐私与安全) · [常见问题（英文）](docs/troubleshooting.md)

## 能力

| 任务 | 能力 | 状态 |
|---|---|---|
| **本地记录** | 解密导出聊天记录、增量监控、通讯录/会话/全文搜索/统计画像、语音转写、媒体导出 | 已可用 |
| **在线协作** | 通过 WecomTeam `wecom-cli` 操作文档、在线表格、智能表格、待办等在线 API | 分模块可用，受企业权限限制 |
| **实时互动** | WecomTeam Bot SDK WebSocket 收消息、回复、推送 | 后续接入 |

旧自建应用 HTTP API 不再是主线。历史聊天读取默认走本地解密；在线写操作默认复用 WecomTeam `wecom-cli`。

## 快速开始：本地读取

以下示例在 macOS 上查询和导出本地快照。多账号时用 `WECOM_PROFILE` 选定账号。Windows 需要用 `WECOM_DATA_DIR` 指定目标账号目录。

```bash
PY=/opt/homebrew/bin/python3
$PY decrypt/macos/wecom_local.py stats
$PY decrypt/macos/wecom_local.py contacts 张
$PY decrypt/macos/wecom_local.py search 报价
$PY decrypt/macos/wecom_local.py conversations --limit 100 --offset 0 --json
$PY decrypt/macos/wecom_local.py chat <会话ID> --days 7 --limit 50 --json
$PY decrypt/macos/wecom_local.py export <会话ID> --out decrypt/macos/export/chat.html --with-media
$PY decrypt/macos/wecom_local.py export <会话ID> --out chat.html --media all --single-file --media-max-mb 20
$PY decrypt/macos/wecom_local.py members <会话ID>
$PY decrypt/macos/monitor.py --poll 30
$PY decrypt/macos/voice_transcribe.py
```

查询保留完整正文和换行。MCP 会话与消息查询支持分页。会话重名时需选择会话 ID。导出支持 TXT、Markdown、HTML、JSON、CSV。

用 `--media images`、`videos` 或 `all` 选择图片、视频或两者。HTML 加 `--single-file` 可将媒体嵌入同一文件，视频点击播放。可按发送人、日期、消息 ID 和单个文件大小筛选，聊天文字保持完整。自动关联本地可确认的图片和视频文件消息，其他原件可用 `--media-map` 按会话内的 `local_id` 指定。原有 `--with-media` 单独使用，包含普通文件、语音和表情。详见[本地读取与导出](docs/local-reading.md#choose-pictures-and-videos)。

Windows 导出支持合并转发里的图片，最多展开 8 层。用 `--media images`、`--media all` 或 `--with-media` 即可。若只找到部分原图，HTML 会显示实际导出的张数，并在缺图处标出原因。详见[转发图片说明](docs/local-reading.md#forwarded-pictures-on-windows)。

移动后的解密库与缓存可分别通过 `WECOM_DECRYPTED_DIR`、`WECOM_CACHE_DIR` 指定。

## 在线文档和表格

```bash
npm install -g @wecom/cli
wecom-cli auth init
wecom-cli auth show --status

$PY -m online.selfcheck
```

已实现封装：

- `online.docs` 支持[按关键词和条件搜索文档](docs/在线文档表格能力.md)，创建、读取和覆写普通文档，以及创建、导入智能主页、查看目录和读取单页。
- `online.local_docs`：读取本地已缓存/已下载的文档，作为 `get_doc_content` 缺失时的 fallback。
- `online.sheets` 支持创建和编辑在线表格，按范围读取值、公式和样式，查看各子表已用范围与工作簿版本历史。
- `online.smartsheets` 支持管理智能表格，按视图、列和条件分页读取记录，排序并下载选定记录的文件列附件。详见 [MCP 工具](docs/mcp-tools.md)。

`wecom-cli 1.1+` 引入了破坏性的多级命令模型，并补齐在线文档、在线表格、智能主页和智能表格服务。封装会自动识别版本并转换新版 payload；无法无损映射的旧版结构化智能主页 `pages` 仍会安全拒绝，应改用 Markdown 导入。详见 [CLI 迁移说明](docs/wecom-cli-migration.md)。

## MCP

用 [wecom_history](docs/history.md) 按会话、日期和发言人查历史，追溯原文、同步增量、核对附件版本、识别图片及语音或做语义检索。[在线办公工具](docs/mcp-tools.md#history-and-office-tools) 支持微盘、只读邮箱、在线 PPT、表格差异预览、纪要转待办和项目跟踪。

```bash
bash setup.sh
```

MCP 保留本地读取工具：`wecom_contacts/conversations/members/search/stats/todo/calendar/media/openfile`，新增 `wecom_read_chat`、`wecom_export_chat`，并提供 `wecom_local_doc_read_path`、`wecom_local_doc_search` 读取本地缓存/下载文档。

在线读取工具包括 `wecom_doc_search`、`wecom_doc_read`、`wecom_smartpage_read`、`wecom_sheet_get_range` 与 `wecom_smartsheet_records`。创建、导入、覆写、追加、更新等线上写操作仍必须传 `confirmed=True`。

`setup.sh` 会根据锁定的 [requirements.txt](requirements.txt) 创建隔离 `.venv`；本地文档解析的可选依赖见 [requirements-documents.txt](requirements-documents.txt)。

## 开发验证

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m unittest discover -s tests -v
python3 -m compileall -q server.py online decrypt tests
ruff check online server.py tests
pip-audit -r requirements.txt
npm ci && npm run docs:build -- --output /tmp/wecom-agent-docs --quiet
```

## 结构

```text
decrypt/                          B 线本地解密读取核心
online/                           A 线 WecomTeam CLI 薄封装
server.py                         MCP 薄门面
legacy/self-built-app/            旧自建应用实验代码
docs/                             设计、状态和开发文档
tests/                            单元测试
```

## 隐私与安全

- MCP 的返回值可能进入宿主日志和云端模型。默认保留全套工具。在服务环境中设置 `WECOM_MCP_MODE=documents-readonly` 或 `off` 后重新连接可缩小暴露范围。
- 密钥、数据库和聊天导出必须留在版本库外。忽略规则和提交钩子不能代替人工核对。
- 任何线上写操作必须先确认对象、内容和影响范围。

## 贡献与致谢

感谢所有[代码贡献者](https://github.com/freanocank/wecom-agent/graphs/contributors)，也感谢报告问题、提出建议和参与测试的朋友。每当我们合并或部分采纳外部 PR，都会在这里注明作者、具体贡献和原始 PR 链接。

- [@wdfk-prog](https://github.com/wdfk-prog) 让 Windows 用户可以导出多层合并转发记录中的图片。作者用真实聊天记录测试，确认导出的图片与缓存原图一致（[PR #4](https://github.com/freanocank/wecom-agent/pull/4)）。

## 许可范围

MITNC-1.0 适用于项目维护者的原创部分。上游代码和原以 MIT 许可提交的第三方贡献保留[原许可](THIRD-PARTY-NOTICES.txt)。
