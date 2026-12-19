"""Exercise the CLI without a real account, mailbox or network."""

import io
import sys
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from email.message import EmailMessage
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import seu_mail as mail


class MailTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.tmp = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(Path, "home", return_value=self.tmp))
        stack.enter_context(patch.object(mail, "load_creds", return_value=("user@example.org", "dummy")))
        stack.enter_context(patch("socket.create_connection", side_effect=AssertionError("network")))
        self.imap = stack.enter_context(patch.object(mail, "connect")).return_value.__enter__.return_value
        self.imap.select.return_value = ("OK", [b"3"])
        self.smtp = stack.enter_context(patch.object(mail.smtplib, "SMTP_SSL"))
        self.client = self.smtp.return_value.__enter__.return_value
        self.draft = ["send", "--to", "recipient@example.org", "--subject", "会议", "--body", "请确认时间。"]

    def cli(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["seu-mail", *args]), redirect_stdout(out):
            mail.main()
        return out.getvalue()

    def test_folders(self):
        self.imap.list.return_value = ("OK", [b'() "/" "&XfJT0ZAB-"'])
        self.assertIn("已发送", self.cli("folders"))
        for name in ("已发送", "归档 & 通知", "INBOX"):
            self.assertEqual(mail.mu7_decode(mail.folder_name(name)), name)

    def test_unread_headers_in_uid_order(self):
        def fetch(cmd, ids, fields):
            if cmd == "search":
                self.assertEqual(fields, "UNSEEN")
                return "OK", [b"1 2 3"]
            self.assertEqual(ids, b"3,2")
            self.assertIn("BODY.PEEK", fields)
            return "OK", [
                (b"2 (UID 2 BODY[] {16}", b"Subject: older\r\n"), b")",
                (b"3 (BODY[] {16}", b"Subject: newer\r\n"), b" UID 3)",
            ]

        self.imap.uid.side_effect = fetch
        result = self.cli("list", "--unread", "-n", "2")
        self.assertLess(result.index("newer"), result.index("older"))
        result = self.cli("search", "NEW", "--unread", "-n", "2")
        self.assertIn("命中 1 封", result)
        self.assertNotIn("older", result)

    def test_read_and_download(self):
        msg = EmailMessage()
        msg.set_content("<style>hide</style><p>选课 &amp; 报名</p>", subtype="html")
        msg.add_attachment(b"data", maintype="application", subtype="pdf", filename="通知.pdf")
        self.imap.uid.return_value = ("OK", [(b"1 (UID 7 BODY[]", msg.as_bytes()), b")"])
        result = self.cli("--folder", "已发送", "read", "7")
        self.imap.select.assert_called_with('"&XfJT0ZAB-"', readonly=True)
        self.imap.uid.assert_called_with("fetch", "7", "(BODY.PEEK[])")
        self.assertIn("选课 & 报名", result)
        self.assertNotIn("hide", result)
        (self.tmp / "通知.pdf").write_bytes(b"old")
        self.cli("--folder", "已发送", "download", "7", "-o", str(self.tmp))
        self.assertEqual((self.tmp / "通知.pdf").read_bytes(), b"old")
        self.assertEqual((self.tmp / "通知 (1).pdf").read_bytes(), b"data")

    def test_preview_is_local_and_confirmation_must_be_explicit(self):
        self.assertIn("未发送", self.cli(*self.draft))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.cli(*self.draft, "--conf")
        self.smtp.assert_not_called()
        self.client.send_message.return_value = {}
        self.cli(*self.draft, "--confirm")
        self.client.send_message.assert_called_once()

    def test_partial_delivery_and_timeout_never_retry(self):
        self.client.send_message.side_effect = [{"cc@example.org": (550, b"refused")}, TimeoutError()]
        for failure in ("部分地址被拒收", "发送状态未知"):
            with self.assertRaisesRegex(SystemExit, failure):
                self.cli(*self.draft, "--cc", "cc@example.org", "--confirm")
        self.assertEqual(self.client.send_message.call_count, 2)


if __name__ == "__main__":
    unittest.main()
