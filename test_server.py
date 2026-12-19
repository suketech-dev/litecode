import ast
import os
import tempfile
import unittest
from pathlib import Path

SERVER_PATH = Path(__file__).with_name("server.py")


def load_server_namespace():
    src = SERVER_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(SERVER_PATH))
    # ตัดคำสั่งระดับ module ที่รัน serve_forever() ทิ้งตอนโหลดสำหรับ test เพื่อไม่ให้ค้าง
    safe_body = [
        node for node in tree.body
        if not (isinstance(node, ast.Expr) and "serve_forever" in ast.unparse(node))
        and not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
                 and "__name__" in ast.unparse(node.test))
        and not (isinstance(node, ast.Expr) and "LiteCode running at" in ast.unparse(node))
    ]
    mod_ast = ast.Module(body=safe_body, type_ignores=[])
    ns = {"__name__": "server_test_import", "__file__": str(SERVER_PATH)}
    exec(compile(mod_ast, str(SERVER_PATH), "exec"), ns)
    return ns


srv = load_server_namespace()


class LiteCodeServerTests(unittest.TestCase):
    def test_truncate_output(self):
        fn = srv["truncate_output"]
        self.assertEqual(fn("hello", limit=10), "hello")
        out = fn("a" * 50, limit=10)
        self.assertTrue(len(out) < 50 or "truncat" in out.lower())

    def test_safe_path_valid_and_traversal(self):
        safe_path = srv["safe_path"]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            f = base / "hello.txt"
            f.write_text("ok", encoding="utf-8")
            self.assertEqual(safe_path("hello.txt", base=base), f.resolve())
            with self.assertRaises(Exception):
                safe_path("../etc/passwd", base=base)

    def test_safe_path_symlink_escape(self):
        safe_path = srv["safe_path"]
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            base = Path(tmp).resolve()
            secret = Path(outside) / "secret.txt"
            secret.write_text("nope", encoding="utf-8")
            link = base / "escape.txt"
            os.symlink(secret, link)
            with self.assertRaises(Exception):
                safe_path("escape.txt", base=base)

    def test_parse_git_status(self):
        parse_git_status = srv["parse_git_status"]
        sample = "\n".join([
            "## feat/git-panel...origin/feat/git-panel",
            " M index.html",
            "M  server.py",
            "?? notes.txt",
            "R  old.py -> new.py",
        ])
        branch, files = parse_git_status(sample)
        self.assertEqual(branch, "feat/git-panel")
        self.assertEqual(len(files), 4)
        self.assertTrue(files[0]["unstaged"])
        self.assertTrue(files[1]["staged"])
        self.assertTrue(files[2]["untracked"])
        self.assertEqual(files[3]["path"], "new.py")

    def test_safe_rel_git_path(self):
        safe_rel = srv["safe_rel_git_path"]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            self.assertEqual(safe_rel("sub/a.py", base=base), "sub/a.py")
            with self.assertRaises(Exception):
                safe_rel("", base=base)
            with self.assertRaises(Exception):
                safe_rel("../outside.py", base=base)


if __name__ == "__main__":
    unittest.main(verbosity=2)
