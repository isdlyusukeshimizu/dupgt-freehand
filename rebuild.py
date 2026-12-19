#!/usr/bin/env python3
"""DUPGT-CDR の推薦デモを実行します。check / preview / up / verify の順に進めます。"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".run" / "target.json"
SERVICE = "dupgt-freehand"
REGION = "eastus2"
PLATFORM = "linux/amd64"


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def cmd(*argv, capture=False, optional=False):
    p = subprocess.run(
        argv,
        cwd=ROOT,
        check=False,
        text=True,
        encoding="utf-8",
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.DEVNULL if optional else None,
    )
    if p.returncode:
        if optional:
            return ""
        if capture and p.stdout:
            print(p.stdout[-1300:], file=sys.stderr)
        raise RuntimeError(
            "失敗した操作: "
            + " ".join(argv[:3])
            + "。表示されたエラーを確認し、同じディレクトリから再実行してください。"
        )
    return p.stdout.strip() if capture else ""


def tools(*names):
    for name in names:
        require(
            shutil.which(name),
            f"{name} が見つかりません。WSL のターミナルで実行してください。",
        )


def build():
    tools("docker")
    cmd("docker", "version", "--format", "Docker Server {{.Server.Version}}")
    builder = cmd("docker", "buildx", "inspect", "--bootstrap", capture=True)
    require(
        PLATFORM in builder,
        "Docker Desktop で linux/amd64 をビルドできるか確認してください。",
    )
    # Download the x86 wheels on WSL even on an ARM64 host. The Docker build rechecks hashes.
    cmd(sys.executable, "prepare_wheels.py")
    tag = "dupgt-rebuild:local"
    cmd(
        "docker",
        "buildx",
        "build",
        "--platform",
        PLATFORM,
        "--load",
        "--provenance=false",
        "--tag",
        tag,
        ".",
    )
    image = cmd(
        "docker",
        "image",
        "inspect",
        "--format",
        "{{.Os}}/{{.Architecture}}",
        tag,
        capture=True,
    )
    require(
        image == PLATFORM, f"Docker イメージが {image} です。linux/amd64 が必要です。"
    )
    execute = ["docker", "run", "--rm", "--platform", PLATFORM, "--network", "none"]
    cmd(*execute, tag, "python", "/app/smoke.py")


def account():
    row = json.loads(
        cmd("az", "account", "show", "--only-show-errors", "-o", "json", capture=True)
    )
    require(
        row.get("environmentName") == "AzureCloud" and row.get("state") == "Enabled",
        "有効な Azure パブリッククラウドのサブスクリプションを選択してください。",
    )
    print(f"Azure CLI の選択先  {row['name']}  ({row['id']})", flush=True)
    return {
        "subscription": str(uuid.UUID(row["id"])),
        "tenant": str(uuid.UUID(row["tenantId"])),
    }


def configure(allow_new):
    tools("az", "azd")
    # Shell exports left over from another project must not override this environment.
    for k in list(os.environ):
        if k.startswith(
            (
                "AZD_FOUNDRY_",
                "AZURE_AI_",
                "FOUNDRY_",
                "AZURE_CONTAINER_REGISTRY_",
                "APPLICATIONINSIGHTS_",
            )
        ) or k in (
            "AZURE_ENV_NAME",
            "AZURE_RESOURCE_GROUP",
            "AZURE_SUBSCRIPTION_ID",
            "AZURE_TENANT_ID",
            "AZURE_LOCATION",
            "AI_PROJECT_DEPLOYMENTS",
            "FREEHAND_HOME",
        ):
            del os.environ[k]
    selected = account()
    cmd("azd", "version")
    cmd("azd", "ai", "agent", "version")
    cmd("azd", "ai", "project", "version")
    if not STATE.exists():
        require(allow_new, "初回は python3 rebuild.py up を実行してください。")
        require(
            not (ROOT / ".azure").exists() or not any((ROOT / ".azure").glob("*/.env")),
            "別の azd 環境が見つかりました。専用の作業ディレクトリを使用してください。",
        )
        name = "dupgt-" + secrets.token_hex(4)
        STATE.parent.mkdir(mode=0o700, exist_ok=True)
        with STATE.open("x") as fp:
            json.dump({**selected, "name": name, "region": REGION}, fp, indent=2)
    info = json.loads(STATE.read_text())
    require(
        all(info.get(k) == v for k, v in selected.items()),
        "初回のテナントまたはサブスクリプションと異なります。az account set の選択先を確認してください。",
    )
    name = info["name"]
    require(
        re.fullmatch(r"dupgt-[0-9a-f]{8}", name) and info["region"] == REGION,
        "環境設定が不正です。",
    )
    if not (ROOT / ".azure" / name / ".env").is_file():
        require(
            allow_new and not (STATE.parent / "started").exists(),
            "設定ファイルが見つかりません。作成時の .azure と .run を確認してください。",
        )
        cmd(
            "azd",
            "env",
            "new",
            name,
            "--location",
            REGION,
            "--subscription",
            selected["subscription"],
            "--no-prompt",
        )
    cmd("azd", "env", "select", name)
    for key, expected in (
        ("AZURE_SUBSCRIPTION_ID", selected["subscription"]),
        ("AZURE_LOCATION", REGION),
    ):
        value = cmd("azd", "env", "get-value", key, capture=True)
        require(value.lower() == expected, f"{key} が初期化時と異なります。")
    configured_tenant = cmd(
        "azd", "env", "get-value", "AZURE_TENANT_ID", capture=True, optional=True
    )
    if configured_tenant:
        require(
            configured_tenant.lower() == selected["tenant"],
            "azd のテナントが異なります。",
        )
    elif allow_new:
        cmd("azd", "env", "set", "AZURE_TENANT_ID", selected["tenant"])
    print(
        f"azd 環境  {name}    リージョン  {REGION}    エージェント  {SERVICE}",
        flush=True,
    )
    return name, selected["subscription"]


def show():
    cmd("azd", "ai", "agent", "show", SERVICE)


def verify():
    from verify_chat import PROJECT_URL, check

    endpoint = cmd(
        "azd",
        "env",
        "get-value",
        "FOUNDRY_PROJECT_ENDPOINT",
        capture=True,
        optional=True,
    )
    if not PROJECT_URL.fullmatch(endpoint):
        details = cmd("azd", "ai", "agent", "show", SERVICE, capture=True)
        match = re.search(
            r"https://[a-zA-Z0-9-]+\.services\.ai\.azure\.com/api/projects/[a-zA-Z0-9_-]+(?=/agents/dupgt-freehand/)",
            details,
        )
        require(
            match,
            "Project endpoint を取得できません。azd ai agent show dupgt-freehand を確認してください。",
        )
        endpoint = match.group()
    print(
        "デモ用の2件のメッセージを送信します。会話は Foundry に保存され、推論料が発生します。"
    )
    check(endpoint)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=["check", "preview", "local", "up", "deploy", "show", "verify"],
    )
    action = parser.parse_args().action
    if action == "check":
        from preflight import check

        return check()
    if action == "local":
        return build()
    name, subscription = configure(action in {"preview", "up"})
    if action == "show":
        return show()
    if action == "verify":
        return verify()
    if action in {"preview", "up"}:
        print("作成予定の確認。ここでは Azure リソースを作成しません。", flush=True)
        cmd("azd", "provision", "--preview")
        if action == "preview":
            return
    else:
        require(
            (STATE.parent / "provisioned").is_file(),
            "基盤の作成が未確認です。up を使ってください。",
        )
    build()
    print(f"対象は {name} です。上記のサブスクリプションと変更内容を確認してください。")
    if action == "up":
        print(
            "専用の Foundry・モデル・ACR・監視などを構築し、ロール割り当てとエージェントのデプロイを実行します。"
        )
    else:
        print("この環境の dupgt-freehand に新しいバージョンをデプロイします。")
    if (
        input("Azure の利用料が発生します。進める場合は deploy と入力 > ").strip()
        != "deploy"
    ):
        print("中止しました。この操作で Azure リソースは変更していません。")
        return
    if action == "up":
        (STATE.parent / "started").touch()
        cmd("azd", "provision")
        (STATE.parent / "provisioned").touch()
    from access import ensure_access

    ensure_access(name, subscription)
    cmd("azd", "deploy", SERVICE)
    show()
    print(
        "Status が active なら Playground URL を開きます。自動で2往復を試すには python3 rebuild.py verify"
    )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (RuntimeError, ValueError, KeyError, EOFError, OSError) as exc:
        sys.exit("停止しました。 " + str(exc))
