#!/usr/bin/env python3
import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

APP_DIR = Path(__file__).resolve().parent
WORKSPACE = Path(os.environ.get("LITE_CODE_DIR", os.getcwd())).resolve()
HOST = "127.0.0.1"
PORT = int(os.environ.get("LITE_CODE_PORT", "4173"))
IGNORE_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".next", "dist", "build"}
MAX_FILE_BYTES = 1_000_000
MAX_BODY_BYTES = 2_000_000
MAX_TERM_OUTPUT_CHARS = 200_000
SESSION_TOKEN = secrets.token_urlsafe(24)
WORKSPACE_LOCK = threading.Lock()


def get_workspace() -> Path:
    with WORKSPACE_LOCK:
        return WORKSPACE


def truncate_output(text: str, limit: int = MAX_TERM_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"


def run_osascript(args: list, timeout: int = 120):
    """Run osascript without shell=True. Returns (canceled, stdout, error)."""
    if sys.platform != "darwin":
        return False, "", "__UNSUPPORTED__"
    proc = subprocess.run(
        ["osascript", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        err = (proc.stderr or "").strip()
        if "User canceled" in err or "-128" in err:
            return True, "", ""
        return False, "", err or "Dialog failed"
    chosen = proc.stdout.strip()
    if not chosen:
        return True, "", ""
    return False, chosen, ""


def safe_path(rel_path: str, base: Path = None) -> Path:
    ws = base if base is not None else get_workspace()
    clean = (rel_path or "").lstrip("/")
    target = (ws / clean).resolve()
    if target != ws and ws not in target.parents:
        raise ValueError("Path escapes workspace")
    return target



def run_git(args: list, timeout: int = 15, base: Path = None) -> dict:
    import subprocess
    ws = (base if base is not None else get_workspace()).resolve()
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
        )
        return {
            "ok": proc.returncode == 0,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "exit_code": proc.returncode,
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "stdout": "", "stderr": "Git command timed out", "exit_code": -1}
    except FileNotFoundError:
        return {"ok": False, "stdout": "", "stderr": "git not found on PATH", "exit_code": -1}


def safe_rel_git_path(rel_path: str, base: Path = None) -> str:
    ws = (base if base is not None else get_workspace()).resolve()
    target = safe_path(rel_path, base=ws)
    if target == ws:
        raise ValueError("Invalid path")
    return target.relative_to(ws).as_posix()


def parse_git_status(output: str):
    branch = ""
    files = []
    for line in output.splitlines():
        if line.startswith("## "):
            branch = line[3:].split("...")[0].strip()
            continue
        if len(line) < 4:
            continue
        xy = line[:2]
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        files.append({
            "path": path,
            "code": xy,
            "staged": xy[0] not in (" ", "?"),
            "unstaged": xy[1] != " ",
            "untracked": xy == "??",
        })
    return branch, files


def list_files(max_files: int = 1000, base: Path = None):
    ws = base if base is not None else get_workspace()
    items = []
    for root, dirs, files in os.walk(ws):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS)
        rel_root = Path(root).relative_to(ws)
        for name in sorted(files):
            rel = str(rel_root / name) if str(rel_root) != "." else name
            items.append(rel)
            if len(items) >= max_files:
                return items
    return items


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _allowed_hosts(self) -> tuple:
        return (f"{HOST}:{PORT}", f"localhost:{PORT}")

    def _is_valid_host(self) -> bool:
        return self.headers.get("Host", "") in self._allowed_hosts()

    def _is_valid_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        return origin in (f"http://{HOST}:{PORT}", f"http://localhost:{PORT}")

    def _is_authorized(self) -> bool:
        if not self._is_valid_host() or not self._is_valid_origin():
            return False
        token = self.headers.get("X-LiteCode-Token", "")
        return bool(token) and hmac.compare_digest(token, SESSION_TOKEN)

    def _send_json(self, code: int, obj: dict):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise OverflowError(f"Payload too large (max {MAX_BODY_BYTES} bytes)")
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            if not self._is_valid_host():
                return self._send_json(403, {"error": "Forbidden host"})
            template = (APP_DIR / "index.html").read_text(encoding="utf-8")
            html = template.replace("__LITECODE_TOKEN__", SESSION_TOKEN).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(html)
            return

        if not self._is_authorized():
            return self._send_json(403, {"error": "Unauthorized"})

        if parsed.path == "/api/git/status":
            ws = get_workspace()
            res = run_git(["status", "--porcelain=v1", "-b"], base=ws)
            if not res["ok"]:
                return self._send_json(400, {"error": res["stderr"].strip() or "Not a git repository"})
            branch, files = parse_git_status(res["stdout"])
            remote_res = run_git(["remote", "get-url", "origin"], base=ws)
            remote = remote_res["stdout"].strip() if remote_res["ok"] else ""
            return self._send_json(200, {"branch": branch, "remote": remote, "files": files})

        if parsed.path == "/api/git/diff":
            from urllib.parse import parse_qs
            ws = get_workspace()
            qs = parse_qs(parsed.query)
            raw_path = qs.get("path", [""])[0]
            try:
                rel = safe_rel_git_path(raw_path, base=ws)
            except Exception as err:
                return self._send_json(400, {"error": str(err)})
            staged = qs.get("staged", ["0"])[0] == "1"
            args = ["diff", "--cached", "--", rel] if staged else ["diff", "--", rel]
            res = run_git(args, base=ws)
            if not res["ok"]:
                return self._send_json(400, {"error": res["stderr"].strip() or "Diff failed"})
            return self._send_json(200, {"path": rel, "diff": truncate_output(res["stdout"])})

        if parsed.path == "/api/files":
            ws = get_workspace()
            return self._send_json(200, {"workspace": str(ws), "files": list_files(base=ws)})

        if parsed.path == "/api/file":
            qs = parse_qs(parsed.query)
            rel = (qs.get("path") or [""])[0]
            try:
                p = safe_path(rel)
                if not p.is_file():
                    return self._send_json(404, {"error": "File not found"})
                if p.stat().st_size > MAX_FILE_BYTES:
                    return self._send_json(413, {"error": "File too large (>1MB)"})
                data = p.read_bytes()
                if b"\x00" in data:
                    return self._send_json(415, {"error": "Binary file is read-only / unsupported"})
                return self._send_json(200, {"path": rel, "content": data.decode("utf-8", errors="replace")})
            except Exception as exc:
                return self._send_json(400, {"error": str(exc)})

        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        global WORKSPACE
        if not self._is_authorized():
            return self._send_json(403, {"error": "Unauthorized"})

        parsed = urlparse(self.path)
        try:
            body = self._read_json()
        except OverflowError as exc:
            return self._send_json(413, {"error": str(exc)})
        except Exception:
            return self._send_json(400, {"error": "Invalid JSON"})

        if parsed.path == "/api/workspace/browse":
            try:
                canceled, chosen, err = run_osascript(
                    ["-e", 'POSIX path of (choose folder with prompt "Select Workspace Folder")']
                )
                if err == "__UNSUPPORTED__":
                    return self._send_json(501, {"error": "Native folder picker requires macOS"})
                if canceled:
                    return self._send_json(200, {"ok": False, "canceled": True})
                if err:
                    return self._send_json(500, {"error": err})
                target = Path(chosen).expanduser().resolve()
                if not target.exists() or not target.is_dir():
                    return self._send_json(404, {"error": "Folder not found"})
                with WORKSPACE_LOCK:
                    WORKSPACE = target
                files = list_files(base=target)
                return self._send_json(200, {"ok": True, "workspace": str(target), "files": files})
            except subprocess.TimeoutExpired:
                return self._send_json(408, {"error": "Folder picker timed out"})
            except Exception as exc:
                return self._send_json(500, {"error": str(exc)})

        if parsed.path == "/api/workspace":
            raw_path = (body.get("path") or "").strip()
            if not raw_path:
                return self._send_json(400, {"error": "Folder path is required"})
            try:
                target = Path(raw_path).expanduser().resolve()
                if not target.exists() or not target.is_dir():
                    return self._send_json(404, {"error": "Folder not found"})
                with WORKSPACE_LOCK:
                    WORKSPACE = target
                files = list_files(base=target)
                return self._send_json(200, {"ok": True, "workspace": str(target), "files": files})
            except Exception as exc:
                return self._send_json(400, {"error": str(exc)})

        if parsed.path == "/api/file/browse":
            try:
                canceled, chosen, err = run_osascript(
                    ["-e", 'POSIX path of (choose file with prompt "Select File to Open")']
                )
                if err == "__UNSUPPORTED__":
                    return self._send_json(501, {"error": "Native file picker requires macOS"})
                if canceled:
                    return self._send_json(200, {"ok": False, "canceled": True})
                if err:
                    return self._send_json(500, {"error": err})
                target = Path(chosen).expanduser().resolve()
                if not target.is_file():
                    return self._send_json(404, {"error": "File not found"})
                if target.stat().st_size > MAX_FILE_BYTES:
                    return self._send_json(413, {"error": "File too large (>1MB)"})
                data = target.read_bytes()
                if b"\x00" in data:
                    return self._send_json(415, {"error": "Binary file is read-only / unsupported"})

                ws = get_workspace()
                if ws in target.parents:
                    return self._send_json(
                        200,
                        {
                            "ok": True,
                            "path": str(target.relative_to(ws)),
                            "content": data.decode("utf-8", errors="replace"),
                            "requires_switch": False,
                            "workspace": str(ws),
                        },
                    )
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "path": target.name,
                        "content": data.decode("utf-8", errors="replace"),
                        "requires_switch": True,
                        "workspace": str(target.parent),
                    },
                )
            except subprocess.TimeoutExpired:
                return self._send_json(408, {"error": "File picker timed out"})
            except PermissionError:
                return self._send_json(403, {"error": "Permission denied reading file"})
            except Exception as exc:
                return self._send_json(500, {"error": str(exc)})

        if parsed.path == "/api/file/save_as":
            suggested = (body.get("suggested_name") or "untitled.txt").strip() or "untitled.txt"
            suggested = Path(suggested).name or "untitled.txt"
            content = body.get("content", "")
            try:
                canceled, chosen, err = run_osascript(
                    [
                        "-e", "on run argv",
                        "-e", 'POSIX path of (choose file name with prompt "Save File As" default name (item 1 of argv))',
                        "-e", "end run",
                        "--",
                        suggested,
                    ]
                )
                if err == "__UNSUPPORTED__":
                    return self._send_json(501, {"error": "Native Save As dialog requires macOS"})
                if canceled:
                    return self._send_json(200, {"ok": False, "canceled": True})
                if err:
                    return self._send_json(500, {"error": err})
                target = Path(chosen).expanduser().resolve()
                if target.is_dir():
                    return self._send_json(400, {"error": "Selected path is a folder"})
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

                ws = get_workspace()
                if ws in target.parents:
                    rel = str(target.relative_to(ws))
                    return self._send_json(
                        200,
                        {
                            "ok": True,
                            "path": rel,
                            "requires_switch": False,
                            "workspace": str(ws),
                            "files": list_files(base=ws),
                        },
                    )
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "path": target.name,
                        "requires_switch": True,
                        "workspace": str(target.parent),
                    },
                )
            except subprocess.TimeoutExpired:
                return self._send_json(408, {"error": "Save As dialog timed out"})
            except PermissionError:
                return self._send_json(403, {"error": "Permission denied writing file"})
            except Exception as exc:
                return self._send_json(500, {"error": str(exc)})

        if parsed.path == "/api/file":
            rel = (body.get("path") or "").strip()
            if not rel:
                return self._send_json(400, {"error": "Path is required"})
            try:
                p = safe_path(rel)
                if p.is_file() and b"\x00" in p.read_bytes():
                    return self._send_json(415, {"error": "Cannot overwrite binary file"})
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body.get("content", ""), encoding="utf-8")
                return self._send_json(200, {"ok": True, "path": rel})
            except Exception as exc:
                return self._send_json(400, {"error": str(exc)})

        if parsed.path == "/api/file/rename":
            old_rel = (body.get("old_path") or "").strip()
            new_rel = (body.get("new_path") or "").strip()
            if not old_rel or not new_rel:
                return self._send_json(400, {"error": "old_path and new_path are required"})
            try:
                src = safe_path(old_rel)
                dst = safe_path(new_rel)
                if not src.is_file():
                    return self._send_json(404, {"error": "Source file not found"})
                if dst.exists():
                    return self._send_json(409, {"error": "Target already exists"})
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.rename(dst)
                return self._send_json(200, {"ok": True, "old_path": old_rel, "new_path": new_rel})
            except Exception as exc:
                return self._send_json(400, {"error": str(exc)})

        if parsed.path == "/api/file/delete":
            rel = (body.get("path") or "").strip()
            if not rel:
                return self._send_json(400, {"error": "Path is required"})
            try:
                ws = get_workspace()
                p = safe_path(rel, base=ws)
                if p == ws or not p.is_file():
                    return self._send_json(404, {"error": "File not found"})
                p.unlink()
                return self._send_json(200, {"ok": True, "path": rel})
            except Exception as exc:
                return self._send_json(400, {"error": str(exc)})

        if parsed.path == "/api/git/stage":
            ws = get_workspace()
            payload = self._read_json()
            try:
                rel = safe_rel_git_path(payload.get("path", ""), base=ws)
            except Exception as err:
                return self._send_json(400, {"error": str(err)})
            res = run_git(["add", "--", rel], base=ws)
            if not res["ok"]:
                return self._send_json(400, {"error": res["stderr"].strip() or "Stage failed"})
            return self._send_json(200, {"ok": True})

        if parsed.path == "/api/git/unstage":
            ws = get_workspace()
            payload = self._read_json()
            try:
                rel = safe_rel_git_path(payload.get("path", ""), base=ws)
            except Exception as err:
                return self._send_json(400, {"error": str(err)})
            res = run_git(["restore", "--staged", "--", rel], base=ws)
            if not res["ok"]:
                return self._send_json(400, {"error": res["stderr"].strip() or "Unstage failed"})
            return self._send_json(200, {"ok": True})

        if parsed.path == "/api/git/commit":
            ws = get_workspace()
            payload = self._read_json()
            msg = (payload.get("message") or "").strip()
            if not msg:
                return self._send_json(400, {"error": "Commit message required"})
            res = run_git(["commit", "-m", msg], base=ws)
            if not res["ok"]:
                return self._send_json(400, {"error": (res["stderr"] or res["stdout"]).strip()})
            return self._send_json(200, {"ok": True, "output": truncate_output(res["stdout"])})

        if parsed.path == "/api/git/pull":
            ws = get_workspace()
            res = run_git(["pull", "--ff-only"], timeout=30, base=ws)
            if not res["ok"]:
                return self._send_json(400, {"error": (res["stderr"] or res["stdout"]).strip()})
            return self._send_json(200, {"ok": True, "output": truncate_output(res["stdout"] + res["stderr"])})

        if parsed.path == "/api/git/push":
            ws = get_workspace()
            res = run_git(["push"], timeout=30, base=ws)
            if not res["ok"]:
                return self._send_json(400, {"error": (res["stderr"] or res["stdout"]).strip()})
            return self._send_json(200, {"ok": True, "output": truncate_output(res["stdout"] + res["stderr"])})

        if parsed.path == "/api/terminal":
            cmd = (body.get("cmd") or "").strip()
            if not cmd:
                return self._send_json(400, {"error": "Command is required"})
            try:
                proc = subprocess.run(
                    cmd,
                    shell=True,
                    cwd=str(get_workspace()),
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                return self._send_json(
                    200,
                    {
                        "exit_code": proc.returncode,
                        "stdout": truncate_output(proc.stdout),
                        "stderr": truncate_output(proc.stderr),
                    },
                )
            except subprocess.TimeoutExpired:
                return self._send_json(408, {"error": "Command timed out (30s)"})
            except Exception as exc:
                return self._send_json(500, {"error": str(exc)})

        self._send_json(404, {"error": "Not found"})


if __name__ == "__main__":
    print(f"LiteCode running at http://{HOST}:{PORT}  |  Workspace: {WORKSPACE}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
