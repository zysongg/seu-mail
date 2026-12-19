# seu-mail

在 Codex 里查东南大学邮箱，也可以直接运行 Python 命令。支持只读查信、按发件人和主题搜索、下载附件，以及预览和发送邮件。非校方项目。

> 查看邮件不会改变已读状态。发信默认只在本机预览。命令行加上 `--confirm` 会直接发送，脚本不会再弹窗确认。

## 安装

使用 Python 3.12 即可，无需安装第三方库。下载 [最新版本](../../releases/latest) 中的 `seu-mail.zip`，解压到 Codex 的 `skills` 目录。解压后应有以下文件。

```text
~/.codex/skills/seu-mail/
├── SKILL.md
├── agents/openai.yaml
└── scripts/seu_mail.py
```

如果设置了 `CODEX_HOME`，请将 `~/.codex` 换成该目录。也可以直接克隆仓库到 `skills/seu-mail`。已有同名目录时请先备份本地修改。

## 配置邮箱

1. 参考[东南大学网络与信息中心的邮箱说明](https://nic.seu.edu.cn/info/1070/1995.htm)，在网页版邮箱启用客户端服务并生成客户端授权密码。
2. 在用户主目录创建 `.config/seu-mail/auth.json`，将下方占位符替换为本人的完整学校邮箱地址和客户端授权密码。文件用 UTF-8 保存，仅允许本人读取。

```json
{
  "user": "<学校邮箱地址>",
  "pass": "<客户端授权密码>"
}
```

也可同时设置环境变量 `SEU_MAIL_USER` 和 `SEU_MAIL_PASS`，它们优先于文件中的登录信息。配置文件可另加 `from` 字段，指定已开通的发件别名。

**请勿在聊天、仓库或 Issue 中粘贴授权码、真实邮件、附件或联系人。** 在 Codex 中查信时，命令输出会进入当前会话。只需要列表时，无需读取正文。

## 使用

在新一轮对话中试试以下请求。

- 「用 `$seu-mail` 看最近 20 封未读邮件，列出需要我处理的事情和截止日期。」
- 「在学校邮箱最近 100 封邮件中搜索‘选课’，告诉我通知里的时间安排。」
- 「用学校邮箱起草一封会议邀请，先给我看预览。」

也可以在项目根目录直接运行命令。若系统使用 `python3`，请替换命令中的 `python`。

```sh
python -X utf8 scripts/seu_mail.py folders
python -X utf8 scripts/seu_mail.py list --unread -n 10
python -X utf8 scripts/seu_mail.py search "选课" -n 100
python -X utf8 scripts/seu_mail.py --folder "已发送" search "会议"
python -X utf8 scripts/seu_mail.py read 123
python -X utf8 scripts/seu_mail.py download 123 -o ./attachments
python -X utf8 scripts/seu_mail.py send --to recipient@example.org --subject "会议安排" --body "请确认会议时间。"
```

搜索只匹配指定邮件夹最近 N 封的发件人和主题，默认 50 封。加 `--unread` 时先筛选未读邮件。读取和下载时，用列表第一列的 UID 替换 `123`，并使用相同的邮件夹。默认邮件夹是收件箱。

发信前核对预览中的地址、主题、正文和附件。只有确认后才在同一命令末尾添加 `--confirm`。若提交中断，请先核实发送状态，避免重复发送。更多选项见 [SKILL.md](SKILL.md)。

## 离线测试

在仓库根目录运行 `python -X utf8 -m unittest discover -s tests -v`。测试使用虚构邮件和模拟服务器，无需配置账号。
