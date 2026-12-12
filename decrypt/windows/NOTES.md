# 企业微信 Windows 版移植 · 进展记录

## 2026-06-05 · 数据库与消息结构

当时的样本包含 77 个库，其中 63 个加密，14 个是明文辅助库。`message.db` 约 11.6 MB，包含 29 张表。Windows 与 macOS 样本使用相同的 wxSQLite3 数据库格式，消息内容也都是 protobuf。

| 项目 | macOS | Windows |
|---|---|---|
| 消息表 | `MESSAGE` | `message_table` |
| 会话字段 | `conv_id` | `conversation_id` |
| 消息内容 | `content` | `content` |

移植时保留了公共的文本解码和卡片解析逻辑。表名、列名和部分消息类型要分别处理。例如 Windows 的 `1018` 对应语音通话，通用事件标签会丢掉这一层含义。

## 文档与语音

- 当时在 Windows ARM64 虚拟机里安装 PDF 解析依赖遇到编译问题。换用 `pypdf` 后可以读取有文字层的 PDF。扫描件需要另做识别。
- 日程标题直接从二进制内容猜测会带出多余字符。先按 protobuf 字段拆分，再选择标题，能避免尾部乱码。
- 语音附件可以定位和导出。当时的 ARM64 环境缺少转写依赖，未验证本地转写。

早期验证对应当时的客户端版本。当前的账号选择和文件位置见[本地读取说明](../../docs/local-reading.md#relocated-data-and-multiple-accounts)。
