"""Local stdio MCP demo. Run with Python 3.10–3.14; no Azure, LLM or API key."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent
TOOL = "recommend_movies"


async def recommend(session, args):
    # The SDK sends a tools/call request. All scores, titles and IDs come from the server.
    response = await session.call_tool(TOOL, args)
    if response.isError:
        raise RuntimeError(response.content[0].text)
    if response.structuredContent is not None:
        return response.structuredContent
    return json.loads(response.content[0].text)


def show(title, result, color):
    if color:
        title = f"\033[1;36m{title}\033[0m"
    print(f"\n{title}")
    print(result["ranking_ja"])


async def main(reader_id, raw, step):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-m", "dupgt_agent.server",
              "--bundle", "examples/demo", "--transport", "stdio"],
        cwd=ROOT,
    )
    color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    # Server diagnostics go to a separate log. Client errors stay visible.
    with (Path.cwd() / "mcp-server.log").open("w", encoding="utf-8") as log:
        async with stdio_client(params, errlog=log) as (read, write):
            async with ClientSession(read, write) as session:
                info = await session.initialize()
                tools = await session.list_tools()
                if TOOL not in {t.name for t in tools.tools}:
                    raise RuntimeError(f"{TOOL} が登録されていません。")
                initial = {"reader_id": reader_id, "top_k": 2}
                first = await recommend(session, initial)
                if not first["recommendations"]:
                    raise RuntimeError("除外できる作品がありません。")
                top = first["recommendations"][0]
                if not raw:
                    print(f'{first["model"]}  |  MCP (stdio)  |  {info.serverInfo.name}.{TOOL}')
                    print(f'reader_id = {reader_id}   top_k = {initial["top_k"]}')
                    show("1回目　初回の推薦", first, color)
                    if step:
                        await asyncio.to_thread(input, "\nEnter キーで1位の映画を除外して再実行します。")

                # The first result determines the ID to exclude. No movie IDs are hard-coded.
                updated = {**initial, "exclude_movie_ids": [top["movie_id"]]}
                second = await recommend(session, updated)
                if any(r["movie_id"] == top["movie_id"] for r in second["recommendations"]):
                    raise RuntimeError("除外対象が2回目の結果に残っています。")
                if raw:
                    records = [{"arguments": args, "result": data}
                               for args, data in [(initial, first), (updated, second)]]
                    print(json.dumps(records, ensure_ascii=False, indent=2))
                else:
                    show(f'2回目　『{top["title"]}』を除外（{top["movie_id"]}）', second, color)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="2回の推薦を MCP の標準入出力で実行します。")
    parser.add_argument("reader_id", nargs="?", default="reader-01",
                        choices=["reader-01", "reader-02"])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--raw", action="store_true", help="2回分の引数とツールの返却データを JSON 表示")
    group.add_argument("--step", action="store_true", help="初回の結果を表示したら Enter キーを待つ")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.reader_id, args.raw, args.step))
    except Exception:
        print("実行に失敗しました。ターミナルの例外と mcp-server.log を確認してください。", file=sys.stderr)
        raise
