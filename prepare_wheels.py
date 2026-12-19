#!/usr/bin/env python3
"""Stage the exact Python 3.12 / Linux AMD64 wheels for this demo, on any host."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import time
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "wheelhouse"
ENTRY = re.compile(
    r"([\w.-]+) @ (https://files\.pythonhosted\.org/packages/[0-9a-f/]+/([\w.+-]+\.whl))"
    r" --hash=sha256:([0-9a-f]{64})"
)


def parse_lock():
    wheels = []
    for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        match = ENTRY.fullmatch(line)
        if not match or match[1] != match[3].split("-")[0]:
            raise ValueError("requirements.lock のデータを確認してください。")
        wheels.append(match.groups())
    if not wheels or len({pkg for pkg, *_ in wheels}) != len(wheels):
        raise ValueError("requirements.lock が空または重複しています。")
    return wheels


def fetch(item):
    _, url, filename, expected = item
    dest = CACHE / filename
    if dest.is_symlink():
        raise ValueError(f"シンボリックリンクは使用できません。{filename}")
    if dest.is_file() and sha256(dest.read_bytes()).hexdigest() == expected:
        return
    for attempt in range(3):
        try:
            with urlopen(url, timeout=60) as response:
                data = response.read()
            if sha256(data).hexdigest() != expected:
                raise ValueError(f"ハッシュが一致しません。{filename}")
            with NamedTemporaryFile(dir=CACHE, delete=False) as f:
                f.write(data)
            Path(f.name).replace(dest)
            return
        except OSError as exc:
            if attempt == 2:
                raise RuntimeError(f"{filename} を取得できません。{exc}") from exc
            time.sleep(2 ** attempt)


def main():
    if CACHE.is_symlink():
        raise SystemExit("wheelhouse にシンボリックリンクは使用できません。")
    CACHE.mkdir(exist_ok=True)
    wheels = parse_lock()
    print("Linux AMD64 / CPython 3.12 向けのパッケージを検証します。", flush=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = [pool.submit(fetch, item) for item in wheels]
        for done, job in enumerate(as_completed(jobs), 1):
            try:
                job.result()
            except Exception as exc:
                for other in jobs:
                    other.cancel()
                raise SystemExit(f"{exc}\n接続を確認してから再実行してください。") from exc
            if done % 20 == 0 or done == len(jobs):
                print(f"検証済み {done}/{len(jobs)}", flush=True)
    # Use relative wheel paths with pip --require-hashes from inside wheelhouse.
    manifest = CACHE / "local.lock"
    if manifest.is_symlink():
        raise SystemExit("local.lock にシンボリックリンクは使用できません。")
    manifest.write_text("".join(f"./{fname} --hash=sha256:{sha}\n"
                                for _, _, fname, sha in wheels), encoding="utf-8")
    print("準備が完了しました。")


if __name__ == "__main__":
    main()
