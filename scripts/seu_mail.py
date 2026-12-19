#!/usr/bin/env python3
"""东南大学邮箱。IMAP 只读查询，SMTP 发信默认只显示预览。"""

import argparse
import base64
import email
import imaplib
import json
import mimetypes
import os
import re
import smtplib
import ssl
import sys
from email import policy
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path

# imap.seu.edu.cn 和 smtp.seu.edu.cn 的 CNAME，匹配服务端证书。
HOST = "imaphz.qiye.163.com"
PORT = 993
SMTP_HOST = "smtphz.qiye.163.com"
SMTP_PORT = 465

# imaplib 不带 ID 命令,先注册(允许在未认证状态发送)。
if "ID" not in imaplib.Commands:
    imaplib.Commands["ID"] = ("NONAUTH", "AUTH", "SELECTED")


def send_id(m, name="seu-mail-cli", version="1.1.0", vendor="seu-mail"):
    args = f'("name" "{name}" "version" "{version}" "vendor" "{vendor}")'
    typ, dat = m._simple_command("ID", args)
    return m._untagged_response(typ, dat, "ID")


def load_config():
    path = Path.home() / ".config" / "seu-mail" / "auth.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (ValueError, OSError):
        sys.exit("无法读取 ~/.config/seu-mail/auth.json，请检查访问权限和 UTF-8 JSON 格式。")
    if not isinstance(config, dict):
        sys.exit("auth.json 应为 JSON 对象，包含 user 和 pass，可选 from。")
    return config


def load_creds(config=None):
    user = os.getenv("SEU_MAIL_USER")
    password = os.getenv("SEU_MAIL_PASS")
    if user and password:
        return user, password
    if config is None:
        config = load_config()
    user, password = config.get("user"), config.get("pass")
    if not all(isinstance(v, str) and v.strip() for v in (user, password)):
        sys.exit("缺少账号或客户端授权码。请在本机配置 auth.json 或 SEU_MAIL_USER 和 SEU_MAIL_PASS。")
    return user, password


def connect():
    user, password = load_creds()
    m = imaplib.IMAP4_SSL(HOST, PORT, ssl_context=ssl.create_default_context(), timeout=30)
    try:
        # 网易要求登录前上报客户端 ID，否则可能返回 Unsafe Login。
        send_id(m)
        m.login(user, password)
    except imaplib.IMAP4.error:
        m.shutdown()
        sys.exit("IMAP 登录失败。请检查客户端授权码和网页版 IMAP 设置。")
    return m


def folder_name(name):
    """将中文夹名转为 IMAP modified UTF-7，兼容原始编码名。"""
    if not name or any(c in name for c in "\r\n\x00"):
        sys.exit("邮件夹名无效。请运行 folders 查看可用名称。")
    if name.isascii() and "&" in name and mu7_decode(name) != name:
        return name

    def encode(match):
        text = match.group()
        if text == "&":
            return "&-"
        token = base64.b64encode(text.encode("utf-16-be")).decode().rstrip("=")
        return "&" + token.replace("/", ",") + "-"

    return re.sub(r"&|[^\x20-\x7e]+", encode, name)


def mu7_decode(s):
    """IMAP modified UTF-7 -> str(用于邮件夹名)。"""

    def repl(m):
        t = m.group(1)
        if t == "":
            return "&"
        b = t.replace(",", "/")
        b += "=" * (-len(b) % 4)
        try:
            return base64.b64decode(b).decode("utf-16-be")
        except Exception:
            return "&" + t + "-"

    return re.sub(r"&([A-Za-z0-9+,]*)-", repl, s)


def header(msg, key):
    return " ".join(str(msg.get(key, "")).split())


class BodyText(HTMLParser):
    """仅提取可读文字，保留段落、列表和表格的边界。"""

    blocks = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "hr"}

    def __init__(self):
        super().__init__()
        self.hidden = set()
        self.pieces = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "head", "template"}:
            self.hidden.add(tag)
        elif not self.hidden:
            if tag in self.blocks:
                self.pieces.append("\n")
            elif tag in {"th", "td"}:
                self.pieces.append(" ")

    def handle_endtag(self, tag):
        self.hidden.discard(tag)
        if not self.hidden and tag in self.blocks:
            self.pieces.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.pieces.append(data)

    def text(self):
        lines = (" ".join(s.split()) for s in "".join(self.pieces).splitlines())
        return "\n".join(line for line in lines if line)


def text_body(msg):
    for kind in ("plain", "html"):
        part = msg.get_body(preferencelist=(kind,))
        if part is None:
            continue
        try:
            body = part.get_content().strip()
        except LookupError:
            body = (part.get_payload(decode=True) or b"").decode("utf-8", "replace").strip()
        if kind == "html":
            parser = BodyText()
            parser.feed(body)
            parser.close()
            body = parser.text()
        if body:
            return body
    return "（无可读文本正文）"


def attachments(msg):
    return [(part.get_filename(), part) for part in msg.walk() if part.get_filename()]


def select_folder(m, folder):
    folder = folder_name(folder)
    quoted = '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'
    typ, _ = m.select(quoted, readonly=True)
    if typ != "OK":
        sys.exit("无法打开邮件夹，请用 folders 查看原始编码名")


def recent_uids(m, folder, n, unread=False):
    select_folder(m, folder)
    typ, data = m.uid("search", None, "UNSEEN" if unread else "ALL")
    if typ != "OK" or not data or data[0] is None:
        sys.exit("邮件查询失败")
    uids = data[0].split()
    return uids[-n:]


def cmd_folders(args):
    with connect() as m:
        typ, data = m.list()
        if typ != "OK":
            sys.exit("获取邮件夹失败，请检查 IMAP 服务。")
        for line in data:
            if not line:
                continue
            raw = line.decode(errors="replace")
            decoded = mu7_decode(raw)
            print(decoded if decoded == raw else f"{decoded}  [原始: {raw}]")


def headers(m, uids):
    # UID 可能位于 IMAP 字面量前后。响应的顺序也未必等于请求顺序。
    for start in range(0, len(uids), 50):
        batch = uids[start:start + 50]
        fields = "(UID BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])"
        typ, data = m.uid("fetch", b",".join(batch), fields)
        if typ != "OK":
            sys.exit("读取邮件头失败，查询结果不完整。")
        found = {}
        for i, item in enumerate(data):
            if not isinstance(item, tuple):
                continue
            meta, raw = item
            if i + 1 < len(data) and isinstance(data[i + 1], bytes):
                meta += b" " + data[i + 1]
            match = re.search(rb"\bUID\s+([0-9]+)\b", meta, re.I)
            if match and raw:
                found[match[1]] = email.message_from_bytes(raw, policy=policy.default)
        for uid in batch:
            if uid not in found:
                sys.exit(f"未能读取 UID {uid.decode()} 的邮件头，列表可能已变化。请重新查询。")
            yield uid.decode(), found[uid]


def cmd_headers(args):
    if args.limit <= 0:
        sys.exit("邮件数量必须大于 0。")
    query = getattr(args, "query", None)
    keyword = query.casefold().strip() if query is not None else None
    if keyword == "":
        sys.exit("搜索词不能为空。")
    with connect() as m:
        uids = recent_uids(m, args.folder, args.limit, args.unread)
        hits = 0
        for uid, msg in headers(m, uids[::-1]):
            sender = header(msg, "From")
            subject = header(msg, "Subject")
            if keyword and not any(keyword in field.casefold() for field in (sender, subject)):
                continue
            hits += 1
            print(f"{uid:>8}  {header(msg, 'Date')}  {sender}  {subject or '（无主题）'}")
        scope = "未读邮件" if args.unread else "邮件"
        if keyword:
            print(f"# 命中 {hits} 封（{mu7_decode(args.folder)} 最近 {len(uids)} 封{scope}，匹配发件人和主题）")
        elif not hits:
            print(f"{mu7_decode(args.folder)} 中没有{scope}。")


def fetch_message(args):
    if not re.fullmatch(r"[1-9][0-9]*", args.uid):
        sys.exit("请输入列表第一列的数字 UID。")
    with connect() as m:
        select_folder(m, args.folder)
        typ, data = m.uid("fetch", args.uid, "(BODY.PEEK[])")
        if typ != "OK":
            sys.exit("读取邮件失败，请核对邮件夹和 UID。")
        raw = b"".join(x[1] for x in data if isinstance(x, tuple))
        if not raw:
            sys.exit(f"在 {mu7_decode(args.folder)} 中未找到 UID {args.uid}，请核对邮件夹和 UID。")
        return email.message_from_bytes(raw, policy=policy.default)


def cmd_read(args):
    msg = fetch_message(args)
    for key in ("Date", "From", "To", "Cc", "Subject"):
        if key in msg:
            print(f"{key + ':':<9}{header(msg, key)}")
    atts = attachments(msg)
    if atts:
        print("附件：", "、".join(f for f, _ in atts))
    print("-" * 60)
    print(text_body(msg))


def cmd_download(args):
    msg = fetch_message(args)
    files = attachments(msg)
    if not files:
        print("该邮件没有附件。")
        return
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for fn, part in files:
        payload = part.get_payload(decode=True)
        if payload is None and part.get_content_type() == "message/rfc822":
            payload = part.get_payload(0).as_bytes()
        if payload is None:
            print(f"无法解码附件 {fn}，已跳过。", file=sys.stderr)
            continue
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", fn).rstrip(" .") or f"att{n}"
        if os.name == "nt" and Path(safe).is_reserved():
            safe = "_" + safe
        target = out / safe
        index = 1
        while True:
            try:
                with target.open("xb") as stream:
                    stream.write(payload)
                break
            except FileExistsError:
                base = Path(safe)
                target = out / f"{base.stem} ({index}){base.suffix}"
                index += 1
        print(f"保存 {target}  ({len(payload)} bytes)")
        n += 1
    if n != len(files):
        sys.exit(f"已保存 {n} 个附件，另有 {len(files) - n} 个无法解码。")


def cmd_send(args):
    config = load_config()
    user, pw = load_creds(config)
    sender = args.sender or config.get("from") or user
    body = Path(args.body_file).read_text(encoding="utf-8-sig") if args.body_file else args.body
    if not isinstance(sender, str):
        sys.exit("请检查 auth.json 的 from 字段，应为有效邮箱地址。")
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(args.to)
    if args.cc:
        msg["Cc"] = ", ".join(args.cc)
    msg["Subject"] = args.subject
    msg.set_content(body)
    for key in ("From", "To", "Cc"):
        if key not in msg:
            continue
        addresses = msg[key].addresses
        if (
            msg[key].defects
            or not addresses
            or (key == "From" and len(addresses) != 1)
            or any(not addr.username or not addr.domain for addr in addresses)
        ):
            sys.exit(f"{key} 地址格式无效，请填写完整邮箱地址。")
    attached = []
    for filename in args.attach:
        path = Path(filename)
        content = path.read_bytes()
        content_type, encoding = mimetypes.guess_type(path.name)
        if content_type is None or encoding is not None:
            content_type = "application/octet-stream"
        maintype, subtype = content_type.split("/", 1)
        msg.add_attachment(content, maintype=maintype, subtype=subtype, filename=path.name)
        attached.append((path.name, len(content)))

    if not args.confirm:
        print("邮件预览（未发送）")
        print(f"发件人：{msg['From']}")
        print(f"收件人：{msg['To']}")
        print(f"抄送：{msg.get('Cc', '无')}")
        print(f"主题：{args.subject}")
        print("附件：" + ("、".join(f"{name} ({size} 字节)" for name, size in attached) or "无"))
        print("\n" + (body or "（空正文）"))
        return

    accepted = False
    submitting = False
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ssl.create_default_context(), timeout=30) as s:
            s.login(user, pw)
            submitting = True
            refused = s.send_message(msg)
            accepted = True
    except smtplib.SMTPAuthenticationError:
        sys.exit("SMTP 登录失败。请检查客户端授权码和 SMTP 设置。")
    except smtplib.SMTPRecipientsRefused:
        sys.exit("邮件未发送，服务器拒绝了所有收件地址。")
    except (smtplib.SMTPDataError, smtplib.SMTPSenderRefused) as exc:
        sys.exit(f"服务器拒绝接收邮件（SMTP {exc.smtp_code}），请核对发件地址和邮件内容。")
    except OSError:
        if not submitting:
            raise
        if not accepted:
            sys.exit("提交时连接中断，发送状态未知。请先核实，不要自动重发。")
    if refused:
        sys.exit("部分地址被拒收，请勿重复发送整封邮件。拒收地址：" + ", ".join(refused))
    print(f"已发送至 SMTP 服务器，收件人：{msg['To']}" + (f"，抄送：{msg['Cc']}" if args.cc else ""))


def main():
    p = argparse.ArgumentParser(description="东南大学邮箱 · 只读查信与预览发信", allow_abbrev=False)
    p.add_argument("--folder", default="INBOX", help="邮件夹名称或原始编码，放在子命令前，默认 INBOX")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("folders", help="列出邮件夹").set_defaults(func=cmd_folders)

    pl = sub.add_parser("list", help="按从新到旧的顺序列出邮件")
    pl.add_argument("-n", "--limit", type=int, default=20, help="最多列出多少封，默认 20")
    ps = sub.add_parser("search", help="按发件人或主题搜索最近的邮件")
    ps.add_argument("query", help="关键词，忽略大小写")
    ps.add_argument("-n", "--scan", dest="limit", type=int, default=50, help="扫描最近多少封，默认 50")
    for parser in (pl, ps):
        parser.add_argument("--unread", action="store_true", help="先筛选未读邮件，再取最近 N 封")
        parser.set_defaults(func=cmd_headers)

    pr = sub.add_parser("read", help="打印某封正文")
    pr.add_argument("uid", help="当前邮件夹的邮件 UID")
    pr.set_defaults(func=cmd_read)

    pd = sub.add_parser("download", help="保存某封附件")
    pd.add_argument("uid", help="当前邮件夹的邮件 UID")
    pd.add_argument("-o", "--out", default="./attachments", help="保存目录，默认 ./attachments")
    pd.set_defaults(func=cmd_download)

    pse = sub.add_parser("send", help="预览邮件，明确确认后发送", description="默认只显示预览，不连接 SMTP 服务器。", allow_abbrev=False)
    pse.add_argument("--to", action="append", required=True, help="收件人，可重复")
    pse.add_argument("--cc", action="append", default=[], help="抄送，可重复")
    pse.add_argument("--subject", required=True, help="邮件主题")
    body = pse.add_mutually_exclusive_group()
    body.add_argument("--body", default="", help="纯文本正文")
    body.add_argument("--body-file", help="UTF-8 正文文件路径")
    pse.add_argument("--attach", action="append", default=[], help="附件文件路径，可重复")
    pse.add_argument("--from", dest="sender", help="发件地址，默认取配置中的 from 或登录账号")
    pse.add_argument("--confirm", action="store_true", help="实际发送，仅在用户确认预览后使用")
    pse.set_defaults(func=cmd_send)

    args = p.parse_args()
    try:
        args.func(args)
    except ssl.SSLCertVerificationError:
        sys.exit("邮件服务器证书验证失败。请核对系统时间和主机名，保留证书校验。")
    except imaplib.IMAP4.error:
        sys.exit("IMAP 请求失败，请检查邮件夹名称和连接状态。")
    except smtplib.SMTPException:
        sys.exit("无法建立 SMTP 会话，请检查发信服务设置。")
    except (FileNotFoundError, PermissionError, IsADirectoryError) as exc:
        sys.exit(f"无法访问文件，请检查路径和权限：{exc.filename}")
    except TimeoutError:
        sys.exit("连接邮件服务器超时，请检查网络。")
    except OSError as exc:
        sys.exit(f"操作失败：{exc.strerror or '请检查网络连接和文件路径。'}")
    except UnicodeDecodeError:
        sys.exit("无法读取正文文件，请使用 UTF-8 编码。")
    except ValueError:
        sys.exit("邮件格式无效，请检查收发地址和主题，邮件头不能包含换行。")


if __name__ == "__main__":
    main()
