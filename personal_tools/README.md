# 个人 ERP 工具

纯 Python 标准库实现（Python ≥ 3.10），数据保存在 SQLite（默认 `data/erp.db`，可用 `--db` 或环境变量 `ERP_DB` 指定）。

## 模块

| 模块 | 命令 | 功能 |
|---|---|---|
| 项目 | `project add/list/delete` | 项目分组与完成进度 |
| 任务 | `task add/list/show/update/start/done/reopen/delete` | 优先级、截止日期、状态、逾期筛选，`--parent` 建立子任务 |
| 计时 | `timer start/stop/status/report` | 任务工时统计 |
| 甘特图 | `gantt`、Web「任务 → 甘特图」视图 | 按项目分组、子任务树形/汇总，逾期高亮，Web 端可拖动调整；Web 端甘特图与任务列表、看板同属「任务」页的三个视图，共用项目、状态、关键字筛选；点击任务名或任务条进入任务详情，可计时/完成/设父任务/加子任务/删除；可用「功能开关 / 布局」按需显示连线绘图、关系列表、未排期等部分，并可调 日宽、行高、名称栏宽（浏览器本地保存），旧链接 `#gantt` 仍可用 |
| 先后连线 | `link add/update/list/delete`、Web 甘特图「绘图」面板 | 绘制任务（含跨项目）先后关系，可调颜色/线宽/线型/走线/箭头/标注 |
| 笔记 | `note add/list/show/delete` | 标签与关键字搜索 |
| 联系人 | `contact add/list/delete/birthdays` | 通讯录与生日提醒 |
| 收支 | `fin add/list/delete/summary` | 收入/支出、月度汇总、分类占比 |
| 习惯 | `habit add/check/list/delete` | 打卡与连续天数 |
| 总览 | `dashboard` | 逾期/今日任务、本月收支、习惯、生日 |

## 使用示例

```bash
python -m erp project add 工作 --desc "日常工作"
python -m erp task add "写周报" -p 工作 -P 1 -d +2d
python -m erp task list --overdue
python -m erp task add "评审" --start today -d +5d      # 设置甘特图起止
python -m erp gantt [-p 项目] [-a] [--from 日期 --to 日期]
python -m erp task add "画原理图" -p 硬件 --parent 1      # 子任务（缺省继承父任务项目）
python -m erp link add 2 3 --color "#d6403f" --dash dashed --label 切换   # 任务 2 先于 3
python -m erp link update 1 --shape curve --arrow both --width 3
python -m erp timer start 1 && python -m erp timer stop
python -m erp timer report --days 7

python -m erp note add "读书笔记" -c "内容" -t 阅读,科幻
python -m erp contact add 张三 --phone 138xxxx --birthday 05-20
python -m erp fin add expense 35.5 -c 餐饮 -n 午饭
python -m erp fin summary -m 2025-01
python -m erp habit add 跑步 && python -m erp habit check 跑步
python -m erp dashboard
```

## 上位机界面（Web）

```bash
python -m erp web --open          # 默认 http://127.0.0.1:8765/，--port 可改端口
```

浏览器单页界面，布局与交互参照 GitHub 个人主页；仅监听本机 127.0.0.1，并校验 Host/Origin，无需额外依赖：

- **一级菜单（全局顶栏）**：左侧抽屉菜单、全局搜索（任务/项目/笔记/联系人，按 `/` 聚焦）、「+」新建菜单、通知（逾期/今日截止/近期生日）、账户菜单（外观：自动/浅色/深色，编辑个人资料，甘特图功能开关，导出 Excel，快捷键帮助）、计时条。
- **二级菜单（个人主页标签）**：仅显示概览、任务、Git 同步。项目、笔记、联系人、收支、习惯、星标可从左上角抽屉菜单进入。左侧为个人资料卡（头像/名称/简介保存在浏览器本地，头像可在「编辑个人资料」中上传或移除）与统计。
- **概览**：置顶项目卡片、今日关注、近一年活动图（按天统计创建/完成任务、笔记、习惯打卡、记账、工时）、近期动态。
- **项目**：仓库式列表（搜索、排序、进度、加星），进入项目即按该项目筛选任务；星标项目汇总在「星标」页并优先置顶到概览（星标保存在浏览器本地）。
- **任务（三级视图标签）**：列表（Issues 风格，未完成/已完成页签与筛选排序，任务详情含子任务与属性侧栏）、看板（拖动卡片改状态）、甘特图（拖动排期、连线绘图、导出 Excel）。
- **笔记 / 联系人 / 收支 / 习惯**：顶部搜索与筛选栏，新建表单点按钮展开。笔记按标签筛选；联系人分「全部 / 30 天内生日」；收支含月度汇总、分类占比条（点击分类筛选）和收入/支出页签，每月明细最多显示 1000 条；习惯按今日是否打卡筛选。
- **快捷键**：`/` 搜索，`c` 新建任务，`g` 后接 `o p t n c f h s` 跳转，`?` 帮助，`Esc` 关闭/返回。

## Git 自动上传 / 下拉

```bash
sudo apt install git                                   # 首次使用
git config --global user.name "名字"
git config --global user.email "邮箱"
python -m erp git status                               # 查看将提交的改动
python -m erp git sync -m "说明"                       # 提交 + 下拉 + 上传
python -m erp git pull                                 # 仅下拉
python -m erp git push                                 # 提交 + 上传
python -m erp git sync --every 30                      # 每 30 分钟自动同步，Ctrl+C 退出
```

Web 端入口：二级菜单「Git 同步」（`#git`），也可从右上角头像菜单进入。

- **代码**：选择项目和本地分支，按目录查看已提交的文件、最近提交和时间。点击路径返回上级目录。文本和 README 按原文预览，单文件上限 256 KiB。默认项目从 `ERP_GIT_PATH` 指定的目录开始浏览。切换浏览分支不会切换工作区或改变同步目标。
- **同步管理**：查看拉取方向（远端分支 → 本地分支）、上传方向（本地分支 → 远端分支）及未提交改动。「刷新状态」只读取本地 Git 状态。可手动拉取、上传，或设置每 5/15/30/60 分钟自动同步（仅页面打开时）。

- 拉取和上传分别显示提交数、最近 10 条提交摘要、从共同祖先到各分支的文件净变化（重命名显示为删除和新增）。未提交改动单独列出。远端信息以上次 `git fetch` 或拉取为准；没有远端跟踪记录时只显示本地快照。
- 认证沿用系统 git 的 SSH 密钥或凭据助手，工具不保存密码，也不会弹出输入提示。
- 只自动提交本项目目录（可用 `--path` 或环境变量 `ERP_GIT_PATH` 修改）；下拉会更新整个仓库，上传会带上当前分支已有的全部本地提交。
- 不强制推送；冲突时停止并提示手动处理；新文件中有密钥、数据库或超过 50MB 时拒绝提交。`data/`（个人数据）已在 `.gitignore` 中，不会上传。

### 多项目拉取

启动时用 `ERP_GIT_PROJECTS` 指定其他可信的本地 Git 工作区根目录（Linux 用冒号分隔，需已克隆）：

```bash
ERP_GIT_PROJECTS="$HOME/code/app:$HOME/code/docs" python -m erp web --open
```

在「Git 同步」查看各项目的跟踪分支、领先/落后、未提交数量，展开查看待拉取提交及文件。可单独拉取，或勾选多个项目后点「拉取所选」。按列表顺序执行 `fetch` 和必要的 `rebase --autostash`，每项单独显示结果，失败不影响后续项目。仅默认项目支持上传和自动同步。增删目录后重启服务并刷新页面；移除配置不会删除本地文件。

日期支持 `YYYY-MM-DD`、`today`、`tomorrow`、`+3d`、`-2d`。使用 `python -m erp <模块> -h` 查看参数。

## 结构

```
erp/db.py        数据库与表结构
erp/tasks.py     项目、任务、计时
erp/personal.py  笔记、联系人、收支、习惯
erp/gitsync.py   Git 自动上传/下拉
erp/cli.py       命令行
erp/web.py       Web 上位机后端（JSON API）
erp/static/      Web 上位机前端（index.html）
tests/           单元测试：python -m unittest discover -s tests -t .
```
