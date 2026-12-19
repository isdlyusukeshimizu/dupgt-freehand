"""Foundry Responses front end for the private DUPGT-CDR research demo."""

import asyncio
import json

from azure.ai.agentserver.responses import (
    CreateResponse,
    ResponseContext,
    ResponsesAgentServerHost,
    ResponsesServerOptions,
    TextResponse,
)

from hosted.runner import run_freehand


app = ResponsesAgentServerHost(
    options=ResponsesServerOptions(default_fetch_history_count=20)
)


def message_text(item):
    """Read user/assistant text from the Responses adapter's normalized items."""
    if item.get("type") != "message" or item.get("role") not in {"user", "assistant"}:
        return None
    parts = item.get("content") or []
    if not isinstance(parts, list) or not all(
        isinstance(part, dict)
        and part.get("type") in {"input_text", "output_text"}
        and isinstance(part.get("text"), str)
        for part in parts
    ):
        return None
    text = "\n".join(part["text"] for part in parts)
    if not text.strip():
        return None
    return {"role": item["role"], "text": text}


async def run_until_cancelled(prompt, *signals):
    if any(signal.is_set() for signal in signals):
        raise asyncio.CancelledError
    call = asyncio.create_task(run_freehand(prompt))
    watchers = [asyncio.create_task(signal.wait()) for signal in signals]
    try:
        await asyncio.wait([call, *watchers], return_when=asyncio.FIRST_COMPLETED)
        if any(signal.is_set() for signal in signals):
            raise asyncio.CancelledError
        return await call
    finally:
        for task in [call, *watchers]:
            if not task.done():
                task.cancel()
        await asyncio.gather(call, *watchers, return_exceptions=True)


@app.response_handler
async def respond(request: CreateResponse, context: ResponseContext, cancelled: asyncio.Event):
    current = [message_text(item) for item in await context.get_input_items()]
    if not current or any(message is None for message in current) or current[-1]["role"] != "user":
        return TextResponse(context, request, text="本や映画について、最後のメッセージをテキストで送ってください。")

    history = [message_text(item) for item in await context.get_history()]
    turns = [message for message in history if message is not None] + current
    print(f"[DUPGT] history_messages={len(turns) - len(current)} input_messages={len(current)}", flush=True)
    prompt = (
        "このJSONは古い順の利用者とアシスタントの会話です。最後の利用者メッセージに日本語で答えてください。"
        "推薦は、実行環境のDUPGT-CDRの推薦ツールを呼び出し、得た作品名と順位を使ってください。"
        "過去の発言で現在も有効な読者ID、除外映画、訂正済みの本の評価を引き継いでください。\n"
        + json.dumps(turns, ensure_ascii=False)
    )

    async def generate():
        return await run_until_cancelled(prompt, cancelled, context.shutdown)

    return TextResponse(context, request, text=generate)


if __name__ == "__main__":
    app.run()
