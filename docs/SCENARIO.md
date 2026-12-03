# 本地新闻稿操作演示

在新数据库中运行 `python3 -m service --db state/demo.sqlite3 demo`。输出包含逐步的动作名和结构化结果。下表按顺序列出动作与每步预期响应。

| 步骤 | 动作 | 预期响应字段 |
| --- | --- | --- |
| 1 | `publish-edition-rule` | revision |
| 2 | `publish-story` | status |
| 3 | `publish-story` | status |
| 4 | `publish-story` | status |
| 5 | `preview-slate` | eligible_count, unselected |
| 6 | `publish-slate` | version |
| 7 | `correct-story` | status |
| 8 | `live-feed` | version, removed |
| 9 | `publish-slate` | version |
| 10 | `published-slot-diff` | added_ids, removed_ids |
