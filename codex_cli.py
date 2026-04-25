"""
Codex CLI stdio client — talks to `codex app-server --listen stdio://` via JSON-RPC 2.0.

Prerequisites:
  npm install -g @openai/codex
  codex login
"""

import json
import queue
import subprocess
import threading
from typing import Optional

from config import CODEX_MODEL

CODEX_COMMAND = "codex"
CODEX_APP_SERVER_ARGS = ["app-server", "--listen", "stdio://"]
INIT_TIMEOUT = 30    # seconds for handshake / control-plane calls
TURN_TIMEOUT = 180   # seconds for a full scoring turn


class CodexCLIError(RuntimeError):
    pass


class CodexCLIClient:
    """Thread-safe JSON-RPC wrapper around the Codex CLI app-server process."""

    def __init__(self):
        try:
            self._proc = subprocess.Popen(
                [CODEX_COMMAND] + CODEX_APP_SERVER_ARGS,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except FileNotFoundError:
            raise CodexCLIError(
                "Codex CLI not found.\n"
                "  Install: npm install -g @openai/codex\n"
                "  Log in:  codex login"
            )

        self._id_lock = threading.Lock()
        self._next_id = 1

        self._pending_lock = threading.Lock()
        self._pending: dict[int, queue.Queue] = {}

        self._notif_lock = threading.Lock()
        self._notif_handlers: list = []

        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    # ------------------------------------------------------------------
    # Internal I/O
    # ------------------------------------------------------------------

    def _read_loop(self):
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue

            # RPC response: has "id", no "method"
            if "id" in msg and "method" not in msg:
                with self._pending_lock:
                    q = self._pending.get(msg["id"])
                if q:
                    q.put(msg)

            # Notification or server request: has "method"
            elif "method" in msg:
                with self._notif_lock:
                    handlers = list(self._notif_handlers)
                for handler in handlers:
                    try:
                        handler(msg)
                    except Exception:
                        pass

    def _write(self, msg: dict):
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()

    # ------------------------------------------------------------------
    # RPC primitives
    # ------------------------------------------------------------------

    def request(self, method: str, params=None, timeout: int = INIT_TIMEOUT):
        with self._id_lock:
            req_id = self._next_id
            self._next_id += 1

        q: queue.Queue = queue.Queue()
        with self._pending_lock:
            self._pending[req_id] = q

        self._write({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})

        try:
            resp = q.get(timeout=timeout)
        except queue.Empty:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(f"'{method}' timed out after {timeout}s")

        with self._pending_lock:
            self._pending.pop(req_id, None)

        if "error" in resp:
            err = resp["error"]
            msg_text = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise CodexCLIError(f"'{method}' failed: {msg_text}")

        return resp.get("result") or {}

    def notify(self, method: str, params=None):
        self._write({"jsonrpc": "2.0", "method": method, "params": params})

    # ------------------------------------------------------------------
    # Protocol helpers
    # ------------------------------------------------------------------

    def initialize(self):
        """Handshake: initialize + initialized."""
        self.request("initialize", {
            "clientInfo": {"name": "job-search-scorer", "version": "1.0.0"},
            "capabilities": {},
        })
        self.notify("initialized")

    def start_thread(self, model: str = CODEX_MODEL) -> str:
        """Create an ephemeral conversation thread. Returns threadId."""
        result = self.request("thread/start", {
            "model": model,
            "approvalPolicy": "never",
            "sandbox": "read-only",
            "ephemeral": True,
        })
        # ID is nested under result["thread"]["id"] as a UUID with dashes;
        # turn/start expects the 32-char simple format (no dashes).
        thread_obj = result.get("thread") or {}
        raw_id = (
            thread_obj.get("id")
            or result.get("threadId")
            or result.get("thread_id")
            or result.get("id", "")
        )
        return raw_id.replace("-", "")

    def run_turn(self, thread_id: str, prompt: str, timeout: int = TURN_TIMEOUT) -> str:
        """Send a prompt and return the complete response text.

        Notifications use UUID-with-dashes threadId; we store the 32-char
        stripped version for turn/start. Normalize both sides for comparison.
        Text arrives as streaming item/agentMessage/delta chunks; completion
        is signalled by thread/status/changed -> idle.
        """
        done = threading.Event()
        item_chunks: dict[str, list[str]] = {}  # itemId -> delta chunks

        def tid_matches(notif_tid: str) -> bool:
            return notif_tid.replace("-", "") == thread_id

        def on_notification(msg: dict):
            params = msg.get("params") or {}
            method = msg.get("method", "")
            notif_tid = params.get("threadId", "")

            if not tid_matches(notif_tid):
                return

            if method == "item/agentMessage/delta":
                item_id = params.get("itemId", "")
                delta = params.get("delta", "")
                if item_id not in item_chunks:
                    item_chunks[item_id] = []
                item_chunks[item_id].append(delta)

            elif method == "thread/status/changed":
                status = params.get("status") or {}
                if isinstance(status, dict) and status.get("type") == "idle":
                    done.set()

        with self._notif_lock:
            self._notif_handlers.append(on_notification)
        try:
            self.request("turn/start", {
                "threadId": thread_id,
                "input": [{"type": "text", "text": prompt}],
                "approvalPolicy": "never",
            }, timeout=timeout)

            if not done.wait(timeout=timeout):
                raise TimeoutError(
                    f"turn in thread {thread_id!r} did not complete within {timeout}s"
                )
            return "".join("".join(chunks) for chunks in item_chunks.values())
        finally:
            with self._notif_lock:
                self._notif_handlers.remove(on_notification)

    def close(self):
        try:
            self._proc.stdin.close()
        except Exception:
            pass
        self._proc.terminate()
        try:
            self._proc.wait(timeout=5)
        except Exception:
            self._proc.kill()


# ---------------------------------------------------------------------------
# Shared singleton — one CLI process reused across all worker threads
# ---------------------------------------------------------------------------

_client: Optional[CodexCLIClient] = None
_client_lock = threading.Lock()


def _get_client() -> CodexCLIClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = CodexCLIClient()
            _client.initialize()
    return _client


def score_batch(prompt: str) -> str:
    """Score one batch via the Codex CLI. Returns raw response text."""
    client = _get_client()
    thread_id = client.start_thread()
    return client.run_turn(thread_id, prompt)


def close_client():
    """Shut down the shared Codex CLI process."""
    global _client
    with _client_lock:
        if _client:
            _client.close()
            _client = None
