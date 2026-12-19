"""Check the two-turn demonstration on a deployed Hosted Agent."""

import json
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request

NAME = "dupgt-freehand"
AGENT = "/agents/" + NAME
RESPONSES = AGENT + "/endpoint/protocols/openai/responses"
PROJECT_URL = re.compile(
    r"https://[a-zA-Z0-9-]+\.services\.ai\.azure\.com/api/projects/[a-zA-Z0-9_-]+/?"
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # Never forward a bearer token to another host.
    def redirect_request(self, *args, **kwargs):
        return None


def _token():
    try:
        proc = subprocess.run(
            [
                "az",
                "account",
                "get-access-token",
                "--resource",
                "https://ai.azure.com",
                "--query",
                "accessToken",
                "-o",
                "tsv",
                "--only-show-errors",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=35,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError(
            "Azure CLI を実行できません。az version を確認してください。"
        ) from None
    token = proc.stdout.strip()
    if proc.returncode or not token or re.search(r"\s", token):
        raise RuntimeError(
            "Foundry 用トークンを取得できません。az login とテナントを確認してください。"
        )
    return token


def _safe_code(data):
    # Error messages can echo headers, prompts and internal details. Log only a short code.
    err = data.get("error") if isinstance(data, dict) else None
    code = err.get("code") if isinstance(err, dict) else None
    return (
        code
        if isinstance(code, str) and re.fullmatch(r"[a-zA-Z][\w.-]{0,62}", code)
        else "-"
    )


class _Client:
    def __init__(self, endpoint):
        if not isinstance(endpoint, str) or not PROJECT_URL.fullmatch(endpoint):
            raise ValueError(
                "Azure Public Cloud の Foundry プロジェクト URL を指定してください。"
            )
        self.url = endpoint.rstrip("/")
        self.opener = urllib.request.build_opener(_NoRedirect())
        self.expires = time.monotonic() + 900
        self.token = _token()

    def request(self, method, path, body=None, *, missing_ok=False):
        payload = None if body is None else json.dumps(body).encode("utf-8")
        for attempt in range(13):
            remaining = self.expires - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(
                    "Foundry 操作が時間切れです。デプロイ状態と権限を確認してください。"
                )
            req = urllib.request.Request(
                self.url + path + "?api-version=v1",
                data=payload,
                method=method,
                headers={
                    "Authorization": "Bearer " + self.token,
                    "Content-Type": "application/json",
                },
            )
            try:
                with self.opener.open(
                    req, timeout=min(remaining, 240 if path == RESPONSES else 45)
                ) as r:
                    value = json.loads(r.read() or b"{}")
                if type(value) is not dict:
                    raise RuntimeError("Foundry から予期しない応答が返りました。")
                return value
            except urllib.error.HTTPError as e:
                with e:
                    try:
                        code = _safe_code(json.loads(e.read(65536)))
                    except (ValueError, UnicodeError):
                        code = "-"
                if missing_ok and e.code == 404:
                    return None
                # Retry rejected requests during RBAC propagation. Never replay an
                # ambiguous POST (e.g. 5xx or a transport timeout).
                auth = e.code in (401, 403)
                transient = method == "GET" and e.code in (429, 500, 502, 503, 504)
                if (auth or transient) and attempt < 12:
                    if attempt == 0:
                        print(
                            f"Foundry HTTP {e.code}。権限の反映またはサービスの復旧を待ちます。",
                            file=sys.stderr,
                        )
                    time.sleep(min(5 * (attempt + 1), 20))
                    if e.code == 401:
                        self.token = _token()
                    continue
                hint = ""
                if auth:
                    hint = " サインイン先とプロジェクトのデータプレーン権限を確認してください。"
                if method == "DELETE" and e.code == 409:
                    hint = " セッションが残っている可能性があります。状態を確認してから再実行してください。強制削除はしません。"
                raise RuntimeError(
                    f"Foundry {method} {path} HTTP {e.code} ({code})。{hint}"
                ) from None
            except (OSError, ValueError):
                raise RuntimeError(
                    f"Foundry {method} {path} の通信または応答の読み取りに失敗。実行状況を確認してください。"
                ) from None


def _verify_turn(response, turn, expected):
    if response.get("status") != "completed":
        raise RuntimeError(
            f"{turn}回目の回答が完了しませんでした ({_safe_code(response)})。"
        )
    text = "\n".join(
        part["text"]
        for item in response.get("output", [])
        if item.get("type") == "message" and item.get("role") == "assistant"
        for part in item.get("content", [])
        if part.get("type") == "output_text"
    )
    # Exclusion notes can legitimately repeat the m01 title below the ranked list.
    normalized = unicodedata.normalize("NFKC", text).replace("*", "").replace("`", "")
    lines = re.findall(
        r"(?m)^[ \t]*(?:[-+・] *)?(\d+)(?: *位|[.)] +)[ \t]*([^\n]*)", normalized
    )
    if len(lines) != 2:
        raise RuntimeError(
            f"{turn}回目の回答から2件の順位を確認できません。Playground で表示形式を確認してください。"
        )
    for rank, ((number, line), (title, score)) in enumerate(zip(lines, expected), 1):
        titles = re.findall(
            "第七軌道の夜明け|深宇宙の郵便船|灯台通りの台所|日曜だけの喫茶店", line
        )
        scores = re.findall(r"(?<![\d.-])\d+\.\d+(?![\d.])", line)
        if int(number) != rank or titles != [title] or scores != [score]:
            raise RuntimeError(
                f"{turn}回目の{rank}位の作品または予測評価が一致しません。"
            )
    print(f"{turn}回目")
    for number, line in lines:
        print(number + "位 " + line.strip())


def check(endpoint):
    """Run the same two requests as the article. Only endpoint-invoke access is needed."""
    client = _Client(endpoint)
    first = client.request(
        "POST",
        RESPONSES,
        {
            "input": "reader-01 です。これまで読んだ本の評価をもとに、映画を2本、予測評価と一緒に薦めてください。",
            "store": True,
            "stream": False,
        },
    )
    _verify_turn(first, 1, [("第七軌道の夜明け", "4.99"), ("深宇宙の郵便船", "3.98")])
    if not first.get("id"):
        raise RuntimeError("初回の応答 ID がありません。")
    payload = {
        "input": "1本目はもう観ました。それを除いて、もう一度2本薦めてください。",
        "previous_response_id": first["id"],
        "store": True,
        "stream": False,
    }
    if first.get("agent_session_id"):
        payload["agent_session_id"] = first["agent_session_id"]
    second = client.request("POST", RESPONSES, payload)
    _verify_turn(second, 2, [("深宇宙の郵便船", "3.98"), ("日曜だけの喫茶店", "1.98")])
    print(
        "PASS  2回とも作品順と予測評価が一致しました。実際のツール呼び出しは Log stream で確認できます。"
    )
