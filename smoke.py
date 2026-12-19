"""Exercise the image's Freehand → stdio → synthetic model path without credentials."""
import json
from pathlib import Path
import subprocess
import tempfile

from hosted.runner import _prepare


def require(condition, explanation):
    if not condition:
        raise SystemExit("FAIL: " + explanation)


def main():
    with tempfile.TemporaryDirectory(prefix="dupgt-smoke-") as folder:
        root = Path(folder)
        # Use the hosted handler's ephemeral configuration, including the MCP registration.
        env = _prepare(root, "https://offline.invalid", "offline")

        def run(*args):
            result = subprocess.run(
                args, cwd=root / "work", env=env, check=True, timeout=120,
                stdout=subprocess.PIPE, text=True, encoding="utf-8"
            )
            return result.stdout.strip()

        tools = run("freehand", "mcp", "tools", "dupgt")
        names = {line.split()[0] for line in tools.splitlines() if line.strip()}
        require({"recommend_movies", "get_reading_profile", "search_catalog"} <= names,
                "MCP ツールの登録を確認してください。")
        print("MCP tools:", ", ".join(sorted(names)), flush=True)

        first = run("./recommend", "reader-01", "2")
        print("1回目\n" + first, flush=True)
        require(first.splitlines() == [
            "1位『第七軌道の夜明け』（予測評価 4.99）",
            "2位『深宇宙の郵便船』（予測評価 3.98）",
        ], "初回の順位または予測評価が違います。")
        title = first.split("『", 1)[1].split("』", 1)[0]
        query = json.dumps({"domain": "movies", "query": title}, ensure_ascii=False)
        matches = json.loads(run("freehand", "mcp", "call", "dupgt", "search_catalog", query))
        require(matches["total_matches"] == 1 and matches["matches"][0]["title"] == title,
                "タイトルを一意に特定できません。")
        movie_id = matches["matches"][0]["id"]
        require(movie_id == "m01", "検索した映画 ID が違います。")

        second = run("./recommend", "reader-01", "2", "--exclude", movie_id)
        print(f"2回目（{movie_id} を除外）\n{second}", flush=True)
        require(second.splitlines() == [
            "1位『深宇宙の郵便船』（予測評価 3.98）",
            "2位『日曜だけの喫茶店』（予測評価 1.98）",
        ], "再推薦の順位または予測評価が違います。")
        calls = (root / "calls.log").read_text(encoding="ascii").splitlines()
        require(calls == [
            "recommend_movies reader=reader-01 top_k=2 exclude=- ranked=m01,m02",
            "search_catalog matched=m01 exact_title=yes",
            "recommend_movies reader=reader-01 top_k=2 exclude=m01 ranked=m02,m04",
        ], "ツールの引数または推薦結果の ID が違います。")
    print("PASS  Freehand CLI → MCP（stdio）→ DUPGT-CDR。LLM と Azure は未使用です。")


if __name__ == "__main__":
    main()
