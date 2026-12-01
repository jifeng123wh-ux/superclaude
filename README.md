# SuperClaude

把一堆 Claude Code 会话管成一家公司：每个任务是一个部门，部门有一个 leader 会话和若干员工会话。你只跟 leader 说话，leader 自己在后台叫员工干活；谁在忙、谁在等你，左边一栏看得清。

![任务栏和「等你的事」（演示数据）](docs/img/taskbar.png)

上图是用演示数据真跑出来的画面：左边是任务栏，右边是点了「等你回话 3」之后的清单。

## 它解决什么问题

同时开着七八个 Claude Code 会话时，会遇到这几件事：

- 不知道哪个会话停下来在等你，只能一个个窗口翻。
- 一个会话聊久了，历史很长，每一轮都更贵，也更容易糊涂；换一个新会话又要把背景重讲一遍。
- 想让一个会话把活分给另一个会话，得你自己开窗口、粘贴任务、再把结果搬回来。
- 额度用完，后台的活全停了；额度恢复后没人叫它们接着干。
- 每个会话都有事要你定，问题散在各个窗口里，人不在电脑前就全卡住。

SuperClaude 是给这几件事写的一层薄壳：一个终端里的任务栏，加一条 `superclaude` 命令，加一张手机上能点的网页。

## 界面示意

**任务栏**（上图左侧）：每行一个人和他的状态。点一下，右边的对话位就换成他；按回车接进他的会话。

| 状态 | 意思 |
|---|---|
| 在忙 | 会话正在干活 |
| 等回话 / 等回答 / 等验收 | 停下来等你，右上角的「等你回话 N」会算上它 |
| 做完了 | 最新一份汇报写的是做完了 |
| 卡住了 / 没交汇报 / 出错 | 要你看一眼 |
| 空闲 / 没开 | 后台会话闲着，或还没起来 |

左下角是额度条：Claude 的 5 小时和周额度，以及 Grok、Kimi 的额度。

**拍板页**（手机上点选，演示数据）：

<img src="docs/img/paiban.png" width="320" alt="拍板页（演示数据）">

leader 把要你定的事报到这张网页上，写清背景、选项和它推荐哪个。你在手机上点一下、补一句话，回话会自动送回报这件事的 leader。

## 优点

- **一眼看清谁在等你。** 所有会话的状态在一栏里，等你的排在一张清单上，不用翻窗口。
- **leader 自己叫员工。** leader 在自己的会话里运行 `superclaude call 文案 "写三条标题"`，员工就在后台开工，做完写汇报、通知 leader。全程不用你开窗口。
- **会话都在后台。** 关掉任务栏、关掉终端，会话照样跑；重开之后接回去，聊到哪儿还在哪儿。
- **换会话不丢背景。** 每个岗位有一份岗位文件（负责什么、现状、下一步、踩过的坑）和按时间排的汇报。会话启动时会收到一张「开工卡」，告诉它自己是谁、先读哪个文件。历史超过 20 万 token，任务栏提示换班；`superclaude 换班` 新开一个会话，读完岗位文件接着干。
- **额度恢复后自动接着干。** 后台会话撞到额度上限会停。任务栏每分钟查一次，额度恢复了就把它叫起来，接着做到限前手上那件事。
- **要你定的事集中在一张网页上。** 不随 Claude 账号切换而变，手机上就能回；点完两分钟后回话自动送到 leader 的会话里。
- **便宜的活可以交给别家模型。** `superclaude assist` 通过 Kimi Code、Grok Build、DeepSeek Harness 的命令行派活：一家写初稿，另两家只读审查。派出前有四道闸（额度、分支、材料大小、目录）。
- **代码小，好改。** 约 5,000 行 Python，只用标准库，没有第三方依赖；576 条自动测试，另有 14 个手动运行的关卡脚本（大部分用真的 Claude Code 走全程）。
- **外部依赖变了会说出来。** `superclaude 自检` 检查 claude、zellij、钩子、额度数据、花名册，哪一项变了就点名。

## 它是怎么转起来的

```mermaid
flowchart LR
  you([你]) -->|点一下接进对话| bar[任务栏]
  you -->|手机上点选| page[拍板页]
  bar --> office[总裁办公室]
  bar --> leader[部门 leader]
  leader -->|superclaude call| staff[员工 · 后台会话]
  leader -->|superclaude assist| helper[外包 · Kimi / Grok / DeepSeek]
  staff -->|汇报文件| leader
  leader -->|superclaude ask| page
  page -->|回话自动送达| leader
```

| 角色 | 是什么 | 做什么 |
|---|---|---|
| 总裁办公室 | 一个 Claude 会话 | 告诉你谁在等你、改花名册、给 leader 带话、改这套系统本身 |
| leader | 每个部门一个 Claude 会话 | 跟你对话、拆活、叫员工、验收、把要你定的事报到拍板页 |
| 员工 | leader 叫出来的后台 Claude 会话 | 干一件具体的活，写汇报，通知 leader |
| 外包 | Kimi / Grok / DeepSeek 的命令行 | 写初稿或只读审查，不占 Claude 额度 |

三样东西都是普通文件，放在 `~/agent-company-data/` 下，可以手改：

- 花名册 `roster.json`：谁在哪个部门、对应哪个会话。
- 岗位文件 `posts/<编号>.md`：新会话靠它接手。
- 汇报 `reports/<编号>/<时间>.md`：第一行是四种状态之一（做完了 / 等回答 / 等验收 / 卡住了），任务栏就读这一行。

## 需要什么

- macOS。目前只在作者自己的一台 Mac 上用过。
- 系统自带的 `/usr/bin/python3`（3.9 及以上），不用装任何包。
- [Claude Code](https://claude.com/claude-code) 命令行，要有后台会话功能（`claude --bg`、`claude agents`）。按 2.1.330 测的。
- [zellij](https://zellij.dev) 0.44。
- 可选：Kimi Code、Grok Build、DeepSeek Harness 的命令行（用外包时才要）。
- 可选：一个 Cloudflare 账号和 `wrangler`（用拍板页时才要）。

## 安装

> 下面的步骤是照代码和作者本机的配置写的，还没有在第二台机器上从头走过一遍。哪一步对不上，以 `superclaude 自检` 的输出为准。

**1. 拉代码，把命令放进 PATH**

```bash
git clone https://github.com/jifeng123wh-ux/superclaude.git ~/agent-company
mkdir -p ~/.local/bin
ln -s ~/agent-company/bin/superclaude ~/.local/bin/superclaude   # ~/.local/bin 要在 PATH 里
```

**2. 装「开工卡」钩子**

在 `~/.claude/settings.json` 里加（已有 `hooks` 就并进去）：

```json
{
  "hooks": {
    "SessionStart": [
      {"hooks": [{"type": "command", "command": "/usr/bin/python3 $HOME/agent-company/bin/superclaude card 2>/dev/null || true"}]}
    ]
  }
}
```

花名册以外的会话，这个钩子什么也不输出，不影响你平时用 Claude Code。

**3. 让任务栏读得到 Claude 的额度**

任务栏从 `~/.claude/statusline-last.json` 读额度。这个文件要由你的状态栏脚本存下来。没有状态栏脚本的话，新建 `~/.claude/save-statusline.sh`：

```bash
#!/bin/bash
# 把 Claude Code 传给状态栏的数据存一份（只在带额度时存），再照常输出一行状态
input=$(cat)
case "$input" in *'"rate_limits"'*)
  out="$HOME/.claude/statusline-last.json"
  { printf '%s' "$input" > "$out.$$" && mv -f "$out.$$" "$out"; } 2>/dev/null ;;
esac
printf '%s' "$input" | /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin).get("model", {}).get("display_name", ""))'
```

再在 `~/.claude/settings.json` 里加：

```json
{"statusLine": {"type": "command", "command": "bash \"$HOME/.claude/save-statusline.sh\""}}
```

已经有自己的状态栏脚本，就把上面 `case … esac` 那一段加到它开头。不做这一步，任务栏没有 Claude 的额度条，`superclaude 自检` 会提示额度数据不在，自动续接改按「到限后满 5 小时」算；别的不受影响。

**4. 让后台员工能直接改项目文件（按需）**

Claude Code 默认让后台会话在隔离的工作树里改 git 仓库。想让员工像平时开窗口一样原地改，在 `~/.claude/settings.json` 里加 `"worktree": {"bgIsolation": "none"}`。代价是几个员工同时改同一个项目会互相踩，要 leader 派活时错开。不加也能用，员工的改动会落在单独的分支上。

**5. 自检，再打开**

```bash
superclaude 自检    # 全过会打印「自检通过」
superclaude         # 在一个不带 zellij 的终端标签页里运行
```

## 第一次用

1. 第一次运行会把仓库里的示例花名册 `seed/roster.json` 复制到 `~/agent-company-data/roster.json`。里面的部门和人是示例。
2. 打开 `~/agent-company-data/roster.json`，把部门改成你自己的任务。每个人的 `sid`、`session` 两项一起删掉（那是示例里的会话 ID 和会话名，你机器上没有；只删 `sid`、留着 `session` 会被当成「已经派出过」而不让开）。保存后任务栏几秒内自己更新。
3. 在任务栏里点「总裁办公室」，按回车。它会在后台新开一个会话接进来。之后加人、改部门都可以直接跟它说。
4. 点某个部门的 leader，按回车，把任务交给它。它需要人手时会自己运行 `superclaude call`。
5. 在对话里按 `Ctrl+Z` 回到说明屏，会话不会停。

会话里对你的称呼写死为「老板」。想换成自己的名字，全局替换 `company/`、`web/paiban/` 和 `tests/` 下的这两个字即可。

## 常用命令

| 命令 | 做什么 |
|---|---|
| `superclaude` | 打开任务栏；上次没关就接回去 |
| `superclaude inbox` | 打印「等你的事」：谁在等你、各自要你定什么 |
| `superclaude call <名字> "<任务>"` | leader 叫员工在后台干活 |
| `superclaude assist <kimi\|grok\|deepseek> <编号> <任务单>` | 叫外包 |
| `superclaude ask <编号> <事项.json>` | leader 把一件事报到拍板页 |
| `superclaude answers [编号]` | leader 取回你在拍板页上的回话 |
| `superclaude 换班 [编号]` | 换一个新会话接手，旧会话下岗 |
| `superclaude 收工 <编号>` | 验收完的员工从任务栏下掉 |
| `superclaude 续接 [--list]` | 把卡在额度上的后台会话叫起来 |
| `superclaude 自检` | 查外部依赖有没有变 |

每条命令的细节、退出码和边界情况都在 [docs/手册.md](docs/手册.md)。

## 可选：部署拍板页

拍板页是一个 Cloudflare Worker，加一个 D1 库和一个 KV（放附件），代码在 `web/paiban/`。大致步骤：

1. `wrangler d1 create superclaude-paiban`、`wrangler kv namespace create FILES`，把两个 ID 填进 `web/paiban/wrangler.toml`，`routes` 改成你自己的域名（或删掉这一行、把 `workers_dev` 改成 `true`）。
2. `wrangler d1 execute superclaude-paiban --remote --file schema.sql` 建表。
3. 生成一把钥匙（64 位十六进制，比如 `openssl rand -hex 32`），存进 `~/.superclaude_paiban_key` 并 `chmod 600`；再 `wrangler secret put KEY` 贴同一串。拿到这把钥匙的人能以你的身份回话，别放进仓库。
4. `wrangler deploy`。
5. 把地址告诉程序：设环境变量 `COMPANY_PAIBAN_URL`（写进 `~/.zshenv`，后台会话也要读得到），或者直接改 `company/paths.py` 里 `paiban_url()` 的默认地址。

不部署也能用：`ask` 会提示没连上拍板页、把事项存在本机，任务栏的「等你的事」照样列出来；你直接在那个 leader 的对话里回答就行。少的只是手机上那张网页和回话自动送达。

## 测试

```bash
cd ~/agent-company && /usr/bin/python3 -m unittest discover -s tests
```

不花额度，不碰任何真实会话。`tests/e2e` 会起真的 zellij，只建只删名字以 `gongsi-test-` 开头的会话。有两点先知道：机器很忙时（负载几十以上），`tests/e2e` 那 12 条会因为等界面超时而失败，闲下来重跑即可；仓库放在很深的目录下，`test_card_length_limits` 会失败（开工卡里带着仓库路径，这条量的是卡的长度），放在 `~/agent-company` 没这个问题。`tests/gate/` 下是手动运行的关卡：大部分用真的 Claude 走全程，会花一点额度（全用 haiku）；名字里带 `paiban` 的几个和 `real_deliver.py` 要先部署好拍板页。每个脚本做什么、花不花额度，见手册末尾。

## 目录

| 路径 | 内容 |
|---|---|
| `bin/superclaude` | 命令行入口 |
| `company/` | 全部逻辑：任务栏、状态、派活、换班、续接、拍板、外包 |
| `web/paiban/` | 拍板页的 Worker、网页和库表 |
| `seed/roster.json` | 示例花名册 |
| `zellij/config.kdl` | 任务栏用的 zellij 配置 |
| `tests/` | 测试；`fakes/` 是假的 claude、zellij 等 |
| `docs/手册.md` | 完整手册 |

## 现状和限制

- 这是一个人自用的工具整理出来的，不是打磨好的产品。只在一台 Mac 上跑过，依赖 Claude Code 和 zellij 的几个具体行为，它们升级后可能要跟着改。`superclaude 自检` 会指出是哪一项变了。
- 界面、提示词和文档都是中文。
- 示例花名册、测试里的部门名都是示例。手册和代码注释里的日期是实际踩坑的日期，留着是为了说明每条规则的来由。
- 外包三家的调用方式跟各自命令行的版本绑得很紧，换版本要重新验。
- 任务栏左下角 Kimi 的额度条，读的是作者自己写的一个 Kimi 状态栏脚本的缓存（`~/.kimi-code/statusline/usage-cache.json`），仓库里没有这个脚本；没有它，Kimi 那一块显示「暂无数据」，别的不受影响。Grok 的额度由任务栏自己从 Grok 界面里抄。
- 「切换 Claude 组织后自动接上」这部分，有几条路径作者自己也还没实测，手册里标了出来。

## 名字和归属

这是个人项目，和 Anthropic 没有关系，也不是 [SuperClaude Framework](https://github.com/SuperClaude-Org/SuperClaude_Framework)。Claude 是 Anthropic 的商标。

## 许可

MIT，见 [LICENSE](LICENSE)。
