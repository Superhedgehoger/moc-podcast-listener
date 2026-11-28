---
name: moc-podcast-library
description: Use for managing a local podcast library, including searching archived episodes, scanning subscriptions, exporting knowledge, rebuilding indexes and backfilling archival metadata.
metadata: {"openclaw":{"requires":{"bins":["moc-podcast"]}}}
---

# 播客资料库

| 用户意图 | 命令 |
| --- | --- |
| 查询集数、人物、主题或证据 | `moc-podcast library search "<关键词>"`，可加 `--person` 或 `--tag` |
| 初始化订阅配置 | `moc-podcast library init-subscriptions` |
| 查看订阅更新 | `moc-podcast library scan-subscriptions` |
| 导出资料 | `moc-podcast library export "<格式>"` |
| 生成本地复盘页和说话人阅读稿 | `moc-podcast review "RESULT_JSON"`，必要时用 `--audio` 指定同版本的本地音频 |
| 重新生成索引 | `moc-podcast library rebuild-knowledge-index` |
| 检查缺失归档日期或链接 | `moc-podcast library backfill dates` 或 `moc-podcast library backfill shownotes-links` |

如用户指定了资料库，使用 `--output-dir`。补录先看预览，用户要求实际更新时加 `--apply`。返回集数、来源或导出文件路径。单集转录与总结由播客转录和总结入口处理。
