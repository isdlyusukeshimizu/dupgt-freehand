"""Run one isolated, time-bounded Freehand turn for the hosted research demo."""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
from urllib.parse import urlsplit

APP = Path(__file__).resolve().parents[1]
TOKEN_ENV = "DUPGT_FOUNDRY_TOKEN"
MAX_INPUT_BYTES = 128_000
MAX_ANSWER_BYTES = 32_000
TURN_TIMEOUT = 120
MAX_TURNS = 8


async def _model_route() -> tuple[str, str, str]:
    """Only deployment settings, never request data, select the model endpoint."""
    from azure.identity.aio import DefaultAzureCredential

    endpoint = os.environ["FOUNDRY_PROJECT_ENDPOINT"].rstrip("/")
    deployment = os.environ["DUPGT_MODEL_DEPLOYMENT"].strip()
    parts = urlsplit(endpoint)
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment or not deployment):
        raise ValueError("Invalid Foundry project endpoint or model deployment")
    async with DefaultAzureCredential() as credential:
        token = await credential.get_token("https://ai.azure.com/.default")
    return endpoint + "/openai/v1", deployment, token.token


def _prepare(root: Path, base_url: str, deployment: str) -> dict[str, str]:
    bin_dir = Path(sys.executable).parent
    workspace = root / "work"
    home = root / "home"
    settings = home / ".freehand"
    workspace.mkdir()
    settings.mkdir(parents=True)
    (workspace / ".venv" / "bin").mkdir(parents=True)
    (workspace / ".venv" / "bin" / "freehand").symlink_to(bin_dir / "freehand")
    for name in ("AGENTS.md", "recommend"):
        shutil.copyfile(APP / name, workspace / name)
    (workspace / "recommend").chmod(0o700)
    config = {
        "projects": {str(workspace.resolve()): "trusted"},
        "provider": "openai-responses",
        "model": deployment,
        "api_base": base_url,
        "auth": "api_key",
        "api_key_env": TOKEN_ENV,
        "shell_environment_policy": {"inherit": "core", "ignore_default_excludes": False},
        "bash_timeout_s": 30,
        "reasoning_effort": "low",
        "prompt_cache_key": False,
        "request_max_retries": 1,
        "stream_max_retries": 0,
        "max_output_tokens": 2_048,
        "mcp_servers": {"dupgt": {"command": str(bin_dir / "dupgt-agent"),
                                 "env": {"DUPGT_DEMO_TRACE": str(root / "calls.log")},
                                 "args": ["--bundle", str(APP / "examples" / "demo")]}},
    }
    (settings / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return {"HOME": str(home), "FREEHAND_HOME": str(settings),
            "PATH": f"{bin_dir}:/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8", "PYTHONUTF8": "1", "OPENBLAS_NUM_THREADS": "1"}


def _children(pid: int) -> set[int]:
    """Look up direct children, including shells that launch new process groups."""
    found: set[int] = set()
    for entry in Path("/proc").glob("[0-9]*/stat"):
        try:
            # Fields following '(process name)' begin with state, then parent PID.
            state = entry.read_text(encoding="utf-8", errors="replace").rsplit(") ", 1)[1].split()
            if int(state[1]) == pid and state[0] != "Z":
                found.add(int(entry.parent.name))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return found


def _stop_descendants(pid: int):
    # Freeze each child before enumerating its children, so a shell cannot fork
    # additional processes between our traversal and termination.
    for child in _children(pid):
        try:
            os.kill(child, signal.SIGSTOP)
            _stop_descendants(child)
            os.kill(child, signal.SIGKILL)
        except ProcessLookupError:
            continue


def _worker() -> int:
    # Freehand normally puts each bash in its own process group. Being a Linux
    # subreaper lets us clean up any detached demo commands after a normal turn.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) == -1:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "Unable to set child subreaper")
    from freehand.cli import run_print

    # Worker-local compatibility setting for the pinned freehand-ai 0.1.3.
    # Preserve provider-issued reasoning/function_call IDs in stateless input.
    # call_id stays unchanged. Do not forward message.id (it may be None).
    from freehand.runtime.providers import Responses
    Responses.UNSENT_ID = ("message",)

    try:
        # Pinned Freehand 0.1.3 headless CLI implementation. An override here
        # enforces the turn budget; its user config does not accept max_turns.
        return run_print("-", Path.cwd(), {"max_turns": MAX_TURNS}, as_json=True)
    finally:
        _stop_descendants(os.getpid())


async def _answer(process: asyncio.subprocess.Process, payload: bytes) -> str:
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(payload)
    await process.stdin.drain()
    process.stdin.close()
    total_bytes = 0
    answer = None
    async for line in process.stdout:
        total_bytes += len(line)
        if total_bytes > 512_000:
            raise RuntimeError("Freehand exceeded its event size limit")
        event = json.loads(line)
        if event.get("type") == "result" and event.get("status") == "done":
            answer = event.get("summary")
        elif event.get("type") == "result":
            # Don't print credentials, shell commands, free text, or the raw model error.
            reason = str(event.get("summary") or "")
            code = next((v for v in ("400","401","403","404","429","500","503") if v in reason), None)
            print("[DUPGT] Freehand failed" + (" HTTP hint=" + code if code else ""),
                  file=sys.stderr, flush=True)
    if await process.wait() or not isinstance(answer, str) or not answer.strip():
        raise RuntimeError("Freehand did not complete the recommendation")
    if len(answer.encode("utf-8")) > MAX_ANSWER_BYTES:
        raise RuntimeError("Freehand returned too much text")
    return answer


def _show_trace(root: Path):
    """Emit a small allowlisted diagnostic in the parent container only."""
    from dupgt_agent.demo_trace import LINE
    try:
        fd = os.open(root / "calls.log", os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as log:
            for line in log.read(8192).decode("ascii", "replace").splitlines():
                if LINE.fullmatch(line):
                    print("[DUPGT] " + line, file=sys.stderr, flush=True)
    except OSError:
        pass


async def run_freehand(prompt: str) -> str:
    """Process a full caller-supplied conversation snapshot as one fresh Freehand turn."""
    payload = prompt.encode("utf-8")
    if not payload.strip() or len(payload) > MAX_INPUT_BYTES:
        raise ValueError("Empty or oversized Freehand input")
    base_url, deployment, bearer = await asyncio.wait_for(_model_route(), timeout=30)
    with tempfile.TemporaryDirectory(prefix="dupgt-turn-") as private:
        root = Path(private)
        env = _prepare(root, base_url, deployment)
        env[TOKEN_ENV] = bearer
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", __file__, "--worker", cwd=root / "work", env=env,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, start_new_session=True, limit=256_000,
        )
        try:
            return await asyncio.wait_for(_answer(process, payload), TURN_TIMEOUT)
        finally:
            if process.returncode is None:
                try:
                    os.kill(process.pid, signal.SIGSTOP)
                    _stop_descendants(process.pid)
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await process.wait()
            _show_trace(root)


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    raise SystemExit(_worker())
