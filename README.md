# 本の評価から映画を薦める AI エージェント

[推薦モデル DUPGT-CDR](https://github.com/isdlyusukeshimizu/DUPGT-CDR) を MCP ツールとして公開し、[Freehand](https://github.com/microsoft/FreeHand) から呼び出すサンプルです。Microsoft Foundry の Hosted Agent に「1本目はもう観ました」と伝えると、直前の回答から映画を特定し、その作品を除いて再推薦します。

架空の読者と作品のデータ、デモ用の学習済みモデルを同梱しています。再学習や手動での MCP 登録は不要です。

## 必要なもの

- Git、Bash、Python 3.10 以上。検証環境は Windows の WSL 2（Ubuntu）です。
- Docker Desktop（Buildx 同梱）など、作業するターミナルから `docker buildx` が使え、`linux/amd64` のイメージをビルド・実行できる環境。
- Azure CLI 2.80 以上、Azure Developer CLI（azd）1.37 以上、azd 拡張の `azure.ai.agents` 1.4.0 以上と `azure.ai.projects` 1.1.4 以上。拡張が未導入の場合は `azd ext install microsoft.foundry` を実行します。
- Azure パブリッククラウドのサブスクリプション。East US 2 で Hosted Agent と `gpt-5.4-mini`（Global Standard、容量 10）を利用でき、リソースグループの新規作成、リソースのデプロイ、対象リソースへのロール割り当てができること。Contributor 単独ではロールを割り当てられません。[Hosted Agent に必要な権限](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agent-permissions)

> Azure のリソース、推論、ログの保管などに料金が発生します。Freehand はシェルコマンドを実行するため、信頼できる利用者だけがアクセスできる検証環境でお試しください。

## コードを取得する

```bash
git clone https://github.com/isdlyusukeshimizu/dupgt-freehand.git
cd dupgt-freehand
```

手元の Docker で推薦と再推薦だけを試すには、`python3 rebuild.py local` を実行します。初回はパッケージをダウンロードします。Azure へのログインは不要です。

## Azure にデプロイする

```bash
az login
az account set --subscription "<使用するサブスクリプション ID>"
azd auth login --tenant-id "$(az account show --query tenantId -o tsv)"
```

両方の CLI で同じユーザーを選択します。次のコマンドは上から順に、結果を確認しながら実行してください。

| コマンド | 確認すること |
|---|---|
| `python3 rebuild.py check` | Docker、CLI、認証、主な権限とクォータを調べます。未確認の項目は Azure 側で確認してください。 |
| `python3 rebuild.py preview` | 作成予定のリソースとサブスクリプションを確認します。Azure リソースは作成されません。 |
| `python3 rebuild.py up` | ローカルで推薦をテストします。作成先を確認し、`deploy` と入力すると Foundry プロジェクト、モデル、Azure Container Registry（ACR）、監視リソースを新規作成し、エージェントをデプロイします。 |
| `python3 rebuild.py verify` | エージェントが `active` になったら実行します。Azure にテスト用の会話が保存され、2回の回答で作品順と予測評価が一致すると `PASS` が表示されます。 |

`up` は基盤の作成後、実行者とプロジェクトのマネージド ID の Foundry・ACR 権限を確認します。不足分の追加を求められた場合は、対象と範囲を確認し、許可する場合のみ `grant` と入力します。権限を判定できない場合、スクリプトは追加付与を見送ります。

## Playground で試す

`up` の最後に表示される Playground URL を開き、同じ会話で次の2件を順に送ります。

> reader-01 です。これまで読んだ本の評価をもとに、映画を2本、予測評価と一緒に薦めてください。

> 1本目はもう観ました。それを除いて、もう一度2本薦めてください。

| 回答 | 1位 | 2位 |
|---|---|---|
| 初回 | 第七軌道の夜明け（4.99） | 深宇宙の郵便船（3.98） |
| 除外後 | 深宇宙の郵便船（3.98） | 日曜だけの喫茶店（1.98） |

Log stream の `[DUPGT]` に `exclude=m01 ranked=m02,m04` があれば、1本目を除外して推薦モデルが再実行されたことを確認できます。

## 検証を終えたら

途中で失敗した場合もリソースが残ることがあります。同じディレクトリで `azd env list` を実行し、今回の環境を確認します。削除してよい場合のみ `azd down` を実行し、確認画面で対象を照合してください。
