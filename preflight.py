"""Read-only prerequisites for the sample's default fresh Azure deployment."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import uuid
from fnmatch import fnmatchcase
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSIONS = (
    (("az", "version", "--query", '"azure-cli"', "-o", "tsv"), "2.80.0"),
    (("azd", "version"), "1.37.0"),
    (("azd", "ai", "agent", "version"), "1.4.0"),
    (("azd", "ai", "project", "version"), "1.1.4"),
)
ACTIONS = (
    "Microsoft.Resources/subscriptions/resourceGroups/write",
    "Microsoft.Resources/deployments/write",
    "Microsoft.Authorization/roleAssignments/write",
)
SKU = "OpenAI.GlobalStandard.gpt-5.4-mini"
CAPACITY = 10


def _read(*args):
    # Do not echo credentials, CLI diagnostics, or tenant-specific metadata.
    try:
        p = subprocess.run(
            args,
            cwd=ROOT,
            check=False,
            timeout=45,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if p.returncode == 0:
            return p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise RuntimeError(" ".join(args[:3]) + " に失敗しました。")


def _json(*args):
    try:
        return json.loads(_read(*args, "-o", "json"))
    except ValueError:
        raise RuntimeError("CLI の JSON 応答を確認できませんでした。") from None


def _access(data):
    """Return missing actions, or None for inconclusive/conditional results."""
    if not isinstance(data, dict) or data.get("nextLink") or not data.get("value"):
        return None
    remaining = set(ACTIONS)
    for row in data["value"]:
        if not isinstance(row, dict) or row.get("condition"):
            return None
        grants, exclusions = row.get("actions"), row.get("notActions") or []
        if not (isinstance(grants, list) and isinstance(exclusions, list)):
            return None
        if not all(isinstance(op, str) for op in grants + exclusions):
            return None
        # notActions subtracts only from this grant, not from other roles.
        for action in ACTIONS:
            allowed = any(fnmatchcase(action.lower(), op.lower()) for op in grants)
            if allowed and not any(
                fnmatchcase(action.lower(), op.lower()) for op in exclusions
            ):
                remaining.discard(action)
    return sorted(remaining)


def _quota(rows):
    if not isinstance(rows, list):
        return None
    hits = [
        row
        for row in rows
        if isinstance(row, dict)
        and isinstance(row.get("name"), dict)
        and str(row["name"].get("value")).lower() == SKU.lower()
    ]
    if len(hits) != 1:
        return None
    total, used = hits[0].get("limit"), hits[0].get("currentValue")
    if not all(type(n) in (int, float) and n >= 0 for n in (total, used)):
        return None
    return total - used


def check() -> None:
    if sys.version_info < (3, 10):  # noqa: UP036 - invoked with the host Python
        raise RuntimeError("Python 3.10 以上が必要です。")
    print(f"[OK] Python {sys.version.split()[0]}")
    for command, minimum in VERSIONS:
        label = " ".join(command[:-1]) if command[0] == "azd" else "az"
        found = re.search(r"\b(\d+\.\d+\.\d+)\b", _read(*command))
        if not found or tuple(map(int, found[1].split("."))) < tuple(
            map(int, minimum.split("."))
        ):
            raise RuntimeError(f"{label} は {minimum} 以上を確認してください。")
        print(f"[OK] {label} {found[1]}")
    if _read("docker", "version", "--format", "{{.Server.Os}}") != "linux":
        raise RuntimeError("Docker を Linux コンテナーで起動してください。")
    builder = _read("docker", "buildx", "inspect")
    if "linux/amd64" in builder:
        print("[OK] Docker / Buildx linux/amd64")
    elif "Platforms:" in builder and "linux/" in builder:
        raise RuntimeError("Buildx に linux/amd64 がありません。")
    else:
        print(
            "[未確認] docker buildx inspect --bootstrap で linux/amd64 を確認してください。"
        )

    account = _json("az", "account", "show")
    if (
        not isinstance(account, dict)
        or account.get("state") != "Enabled"
        or account.get("environmentName") != "AzureCloud"
    ):
        raise RuntimeError(
            "Azure CLI で有効な Azure パブリッククラウドのサブスクリプションを選択してください。"
        )
    sub = str(uuid.UUID(str(account.get("id"))))
    _read(
        "az", "account", "get-access-token", "--subscription", sub, "--output", "none"
    )
    try:
        auth = _json("azd", "auth", "status")
    except RuntimeError:
        auth = _json("azd", "auth", "login", "--check-status")
    if not isinstance(auth, dict) or str(auth.get("status")).lower() not in {
        "authenticated",
        "success",
        "logged-in",
    }:
        raise RuntimeError(
            "azd auth login で Azure CLI と同じアカウントにサインインしてください。"
        )
    principal = auth.get("email") or auth.get("principalName")
    user = (account.get("user") or {}).get("name")
    if (
        principal
        and user
        and "@" in principal
        and "@" in user
        and principal.casefold() != user.casefold()
    ):
        raise RuntimeError(
            "az と azd のユーザーが異なります。同じアカウントでログインしてください。"
        )
    print("[OK] az / azd ログイン")
    if not principal or not user:
        print("[未確認] az と azd に同じユーザーでサインインしたか確認してください。")

    url = f"https://management.azure.com/subscriptions/{sub}/providers/Microsoft.Authorization/permissions?api-version=2022-04-01"
    try:
        missing = _access(_json("az", "rest", "--method", "GET", "--url", url))
    except RuntimeError:
        missing = None
    if missing is None:
        print(
            "[未確認] サブスクリプションでのリソースグループ作成・デプロイ・ロール割り当て権限"
        )
    elif missing:
        raise RuntimeError(
            "新規構築に必要なサブスクリプション権限が不足しています。 "
            + ", ".join(missing)
        )
    else:
        print(
            "[OK] サブスクリプションの主な管理操作  RG 作成・デプロイ・ロール割り当て"
        )

    try:
        free = _quota(
            _json(
                "az",
                "cognitiveservices",
                "usage",
                "list",
                "--location",
                "eastus2",
                "--subscription",
                sub,
            )
        )
    except RuntimeError:
        free = None
    label = f"eastus2 / {SKU}  新規構築の既定値 {CAPACITY}"
    if free is None:
        print(f"[未確認] {label}  Foundry でクォータを確認してください。")
    elif free < CAPACITY:
        print(
            f"[要確認] {label}  空き {free:g}。既存デプロイの使用分も含めて確認してください。"
        )
    else:
        print(f"[OK] {label}  空き {free:g}")
    print(
        "確認終了。Azure Policy、個別リソースの権限や実際のモデル提供状況はデプロイ時に判定されます。"
    )
