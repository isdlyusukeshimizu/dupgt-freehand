"""Optional, narrowly scoped RBAC repair for a newly provisioned demo."""

from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode
from uuid import UUID

# https://learn.microsoft.com/azure/role-based-access-control/built-in-roles
FOUNDRY = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
PULL = "7f951dda-4ed3-4680-a7ca-43fe172d538d"
PUSH = "8311e382-0749-4cb8-b61a-304f252e45ec"
READ = "b93aa761-3e63-49ed-ac28-beffa264f7ac"
WRITE = "2a1e307c-b015-4ebd-883e-5b7698a07328"
REPO_ADMIN = "2efddaa5-3f1f-4df3-97df-af3f13818f4c"
OWNER = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
CONTRIBUTOR = "b24988ac-6180-42a0-ab88-20f7382dd24c"
NAMES = {
    FOUNDRY: "Foundry User",
    PULL: "AcrPull",
    PUSH: "AcrPush",
    READ: "Container Registry Repository Reader",
    WRITE: "Container Registry Repository Writer",
}
# Only the five keys above can ever be granted. Broader roles count for reads.
SUFFICIENT = {
    FOUNDRY: {
        FOUNDRY,
        "c883944f-8b7b-4483-af10-35834be79c4a",
        "eadc314b-1a2d-4efa-be10-5d325db5065e",
    },
    PULL: {PULL, PUSH, OWNER, CONTRIBUTOR},
    PUSH: {PUSH, OWNER, CONTRIBUTOR},
    READ: {READ, WRITE, REPO_ADMIN},
    WRITE: {WRITE, REPO_ADMIN},
}
KNOWN = set.union(*SUFFICIENT.values()) | {
    "acdd72a7-3385-48ef-bd42-f606fba81ae7",  # Reader
    "f58310d9-a9f6-439a-9e8d-f62e7b41a168",  # Role Based Access Control Administrator
    "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9",  # User Access Administrator
}
ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Need:
    subject: str
    principal: str
    scope: str
    role: str

    def label(self):
        return f"{self.subject} → {NAMES[self.role]}  {self.scope}"


class Unknown(Exception):
    """A read failed or the deployment does not match the demo layout."""


def _cli(*args):
    try:
        return subprocess.run(
            args,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unknown from exc


def _read(*args, plain=False):
    result = _cli(*args) if plain else _cli(*args, "-o", "json")
    if result.returncode:
        raise Unknown
    if plain:
        return result.stdout.strip()
    doc = json.loads(result.stdout)
    if not isinstance(doc, dict):
        raise Unknown
    return doc


def _deployer(sub):
    cli = _read("az", "account", "show", "--subscription", sub)
    principal = _read(
        "az",
        "ad",
        "signed-in-user",
        "show",
        "--subscription",
        sub,
        "--query",
        "{id:id}",
    )
    login = cli["user"]["name"].casefold()
    try:
        dev = _read("azd", "auth", "status")
        if dev["status"] != "authenticated" or dev["type"] != "user":
            raise Unknown
        email = dev["email"]
    except (Unknown, KeyError, ValueError):
        # Older azd releases have only the human-readable login status.
        status = _read("azd", "auth", "login", "--check-status", plain=True)
        match = re.search(r"Logged in to Azure as (\S+)", status)
        if not match:
            raise Unknown
        email = match[1]
    if cli["user"]["type"] != "user" or not login or login != email.casefold():
        raise Unknown
    return str(UUID(principal["id"]))


def _targets(env, sub):
    if not re.fullmatch("dupgt-[0-9a-f]{8}", env) or str(UUID(sub)) != sub:
        raise Unknown
    rg = f"rg-{env}"
    base = f"/subscriptions/{sub}/resourceGroups/{rg}/providers"
    url = _read("azd", "env", "get-value", "FOUNDRY_PROJECT_ENDPOINT", plain=True)
    server = _read(
        "azd", "env", "get-value", "AZURE_CONTAINER_REGISTRY_ENDPOINT", plain=True
    )
    endpoint = re.fullmatch(
        r"https://([a-zA-Z0-9-]+)\.services\.ai\.azure\.com/api/projects/" + env + "/?",
        url,
    )
    registry = re.fullmatch(r"([a-zA-Z0-9]+)(?:-[a-zA-Z0-9]+)?\.azurecr\.io", server)
    if not endpoint or not registry:
        raise Unknown
    account = f"{base}/Microsoft.CognitiveServices/accounts/{endpoint[1]}"
    project = f"{account}/projects/{env}"
    acr = f"{base}/Microsoft.ContainerRegistry/registries/{registry[1]}"
    p = _read(
        "az",
        "cognitiveservices",
        "account",
        "project",
        "show",
        "-g",
        rg,
        "-n",
        endpoint[1],
        "--project-name",
        env,
        "--subscription",
        sub,
    )
    reg = _read("az", "acr", "show", "-g", rg, "-n", registry[1], "--subscription", sub)
    if (
        p["id"].casefold() != project.casefold()
        or reg["id"].casefold() != acr.casefold()
        or reg["loginServer"].casefold() != server.casefold()
        or "SystemAssigned" not in p["identity"]["type"]
    ):
        raise Unknown
    mi = str(UUID(p["identity"]["principalId"]))
    user = _deployer(sub)
    pull, push = {
        "legacyregistrypermissions": (PULL, PUSH),
        "rbac": (PULL, PUSH),
        "abacrepositorypermissions": (READ, WRITE),
        "rbac-abac": (READ, WRITE),
    }[reg["roleAssignmentMode"].casefold()]
    return (
        Need("User", user, project, FOUNDRY),
        Need("ServicePrincipal", mi, account, FOUNDRY),
        Need("ServicePrincipal", mi, acr, pull),
        Need("User", user, acr, push),
    )


def _state(need):
    # atScope includes ancestors; assignedTo includes transitive group membership.
    query = urlencode(
        {
            "api-version": "2022-04-01",
            "$filter": f"atScope() and assignedTo('{need.principal}')",
        }
    )
    url = f"https://management.azure.com{need.scope}/providers/Microsoft.Authorization/roleAssignments?{query}"
    doc = _read("az", "rest", "--method", "get", "--url", url)
    if doc.get("nextLink") or not isinstance(doc["value"], list):
        raise Unknown
    unknown = False
    for row in doc["value"]:
        props = row["properties"]
        role = props["roleDefinitionId"].rsplit("/", 1)[-1].lower()
        if props.get("condition") or role not in KNOWN:
            unknown = True
        elif role in SUFFICIENT[need.role]:
            return "OK"
    return "不明" if unknown else "不足"


def _apply(need, sub):
    if _state(need) != "不足":
        return
    result = _cli(
        "az",
        "role",
        "assignment",
        "create",
        "--subscription",
        sub,
        "--assignee-object-id",
        need.principal,
        "--assignee-principal-type",
        need.subject,
        "--role",
        need.role,
        "--scope",
        need.scope,
        "-o",
        "none",
    )
    if result.returncode and "RoleAssignmentExists" not in result.stderr:
        raise RuntimeError(
            "ロールを付与できません。管理者に確認してください。 " + need.label()
        )
    for delay in (0, 3, 7, 15):
        time.sleep(delay)
        if _state(need) == "OK":
            print("付与を確認しました。", need.label())
            return
    raise RuntimeError(
        "ロールの反映を確認できません。少し待って deploy を再実行してください。"
    )


def ensure_access(env_name: str, subscription: str) -> None:
    """Never substitute a new principal or create broad permissions on a failed lookup."""
    try:
        targets = _targets(env_name, subscription)
        states = {n: _state(n) for n in targets}
        if "不足" in states.values():
            time.sleep(5)
            states = {n: _state(n) if s == "不足" else s for n, s in states.items()}
        for need, status in states.items():
            print(f"[{status}]", need.label())
        pending = [n for n in targets if states[n] == "不足"]
        if "不明" in states.values():
            print(
                "カスタムロールや条件付き割り当ては手動確認が必要です。権限を変更せず azd に進みます。"
            )
            return
        if not pending:
            return
        print("不足分のみ付与します。対象の ID、ロール、リソースを確認してください。")
        for need in pending:
            print(need.principal, need.label())
        if (
            input("付与する場合は grant と入力（空欄で付与せずに続行） > ").strip()
            != "grant"
        ):
            print("追加のロール付与をスキップしました。")
            return
        if targets != _targets(env_name, subscription):
            raise RuntimeError("対象が変わったため停止しました。")
    except (Unknown, KeyError, AttributeError, TypeError, ValueError):
        # This lookup is advisory. Skip grants and let azd report deployment errors.
        return
    for need in pending:
        try:
            _apply(need, subscription)
        except (Unknown, KeyError, AttributeError, TypeError, ValueError) as exc:
            raise RuntimeError(
                "付与処理中に確認が中断されました。反映状況を確認し、"
                "同じ場所で python3 rebuild.py deploy を再実行してください。 "
                + need.label()
            ) from exc
