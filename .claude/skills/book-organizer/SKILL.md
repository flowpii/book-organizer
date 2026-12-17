---
name: book-organizer
description: 根据豆瓣网标签将本地目录的图书文件分类到根目录下的类别子目录（单类别移动，多类别复制到每个类别目录）。当用户要求“整理/分类本地图书目录”“按豆瓣给电子书分类”时使用。
---

# 本地图书豆瓣分类整理

工具位于本项目：`book_organizer`（`python -m book_organizer`）。它会扫描目录**顶层**的图书文件，解析文件名中的书名/作者/ISBN，到豆瓣查询条目与用户标签，选出分类名，在根目录创建分类目录并把图书移入；如果有多个分类标签，则复制到每个分类目录并删除源文件。

## 标准流程（必须遵守）

1. **先预览**（不会修改任何文件）：

   ```bash
   python -m book_organizer "<图书目录>" --dry-run
   ```

2. 将计划用中文简要展示给用户：每个文件匹配到的书名、分类列表、将移动/复制到哪些目录；指出“未匹配/无标签”的文件。如果用户没有指定 `--unmatched-dir`，未匹配文件会留在根目录。

3. 用户确认后再执行：

   ```bash
   python -m book_organizer "<图书目录>" --yes
   ```

   不要在用户未确认时自行执行 `--yes`。如果用户已经明确说“直接整理/执行”，可跳过确认。

4. 报告结果：汇总移动/复制/跳过数量与失败文件；有失败时退出码为 1，需说明原因。

## 常用参数

| 参数 | 说明 |
| --- | --- |
| `-n, --dry-run` | 只预览计划，不修改文件 |
| `-y, --yes` | 跳过交互确认直接执行（非交互环境必需） |
| `--max-tags N` | 每个图书最多取几个分类目录，默认 3；`0` 表示不限 |
| `--strategy smart\|top` | `smart`（默认）优先选像分类的标签；`top` 按豆瓣标签顺序直接取前 N 个 |
| `--unmatched-dir NAME` | 把未匹配/无标签的图书移动到该目录（如 `未分类`） |
| `--keep-source` | 只复制不删除源文件 |
| `--on-conflict rename\|skip\|overwrite` | 目标已存在时：默认 `rename`（改名 `name (1).ext`），内容相同则自动去重；`skip` 跳过整本；`overwrite` 覆盖 |
| `--extensions LIST` | 指定处理的扩展名，如 `epub,pdf,mobi` |
| `--min-score 0.72` | 书名/作者匹配阈值（0~1），匹配不准时可适当调低/调高 |
| `--delay 1.5` | 每次请求豆瓣的间隔秒数，避免被限流 |
| `--refresh` / `--no-cache` / `--cache-file PATH` | 缓存控制（默认缓存在 `%LOCALAPPDATA%\book-organizer\cache.json`） |
| `--report PATH` | 将 JSON 报告写入文件 |
| `--json` | 输出纯 JSON（需同时提供 `--dry-run` 或 `--yes`） |

## 注意

- 只处理指定目录的顶层文件，不会递归已有子目录；隐藏文件不处理。
- 处理大量文件较慢属正常现象（默认每次请求间隔 1.5 秒）；可先小批量试跑。
- 如果豆瓣返回 403/418 或非 JSON（触发反爬），会中止对应文件并提示，稍后重试或调大 `--delay`。
- 目标目录与书名会做 Windows 合法化处理（非法字符替换为 `_`）。
- 示例：`python -m book_organizer "D:\Books" --dry-run --max-tags 2 --unmatched-dir 未分类`，确认后把 `--dry-run` 换成 `--yes`。
