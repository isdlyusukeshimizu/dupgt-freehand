# 本の評価から映画を薦める AI エージェント

[推薦モデル DUPGT-CDR](https://github.com/isdlyusukeshimizu/DUPGT-CDR) を MCP ツールとして公開し、[Freehand](https://github.com/microsoft/FreeHand) から呼び出すサンプルです。Microsoft Foundry の Hosted Agent に「1本目はもう観ました」と伝えると、直前の回答から映画を特定し、その作品を除いて再推薦します。

架空の読者と作品のデータ、デモ用の学習済みモデルを同梱しています。再学習や手動での MCP 登録は不要です。

## 必要なもの

- Git、Bash、Python 3.10 以上。検証環境は Windows の WSL 2（Ubuntu）です。
- Docker Desktop（Buildx 同梱）など、作業するターミナルから `docker buildx` が使え、`linux/amd64` のイメージをビルド・実行できる環境。
- Azure CLI 2.80 以上、Azure Developer CLI（azd）1.37 以上、azd 拡張の `azure.ai.agents` 1.4.0 以上と `azure.ai.projects` 1.1.4 以上。
- Azure パブリッククラウドのサブスクリプション。East US 2 で Hosted Agent と `gpt-5.4-mini`（Global Standard、容量 10）を利用でき、リソースグループの新規作成、リソースのデプロイ、対象リソースへのロール割り当てができること。Contributor 単独ではロールを割り当てられません。[Hosted Agent に必要な権限](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agent-permissions)

> Azure のリソース、推論、ログの保管などに料金が発生します。Freehand はシェルコマンドを実行するため、信頼できる利用者だけがアクセスできる検証環境でお試しください。

## コードを取得する

```bash
git clone https://github.com/isdlyusukeshimizu/dupgt-freehand.git
cd dupgt-freehand
```

以降のコマンドは、取得した `dupgt-freehand` ディレクトリで実行してください。

### 手元の Docker で推薦と再推薦を試す（任意）

```bash
python3 rebuild.py local
```

初回はパッケージをダウンロードします。Azure へのログインは不要です。手順 6 の `up` でも同じテストを行うため、デプロイまで進める場合は省略できます。

## Azure にデプロイする

### azd の Foundry 拡張をインストールする（未導入の場合のみ）

```bash
azd ext install microsoft.foundry
```

「必要なもの」に記載した `azure.ai.agents` と `azure.ai.projects` が導入済みなら、手順 1 に進んでください。

### 1. Azure CLI（`az`）でログインしてサブスクリプションを選ぶ

```bash
az login
```

ブラウザーに「Pick an account」が表示されたら、検証用のサブスクリプションを利用できるアカウントを選びます。

<img src="docs/images/01-az-account.png" width="280" alt="az login で開く Microsoft Azure のアカウント選択画面">

ターミナルに一覧が表示されたら、`*` が付いたサブスクリプションを使う場合はそのまま **Enter** を押します。別のものを使う場合は、左端の番号を入力して **Enter** を押してください。

![サブスクリプションの選択画面。例では 1 番に既定の選択を示すアスタリスクが付いている](docs/images/02-az-subscription.png)

### 2. サブスクリプションを変更する（手順 1 で選択済みなら不要）

```bash
az account set --subscription "<使用するサブスクリプション ID>"
```

`<使用するサブスクリプション ID>` を実際の ID に置き換えると、Azure CLI の操作対象が切り替わります。

### 3. Azure Developer CLI（`azd`）でログインする

```bash
azd auth login --tenant-id "$(az account show --query tenantId -o tsv)"
```

デプロイには Azure Developer CLI（`azd`）を使います。このコマンドは、Azure CLI（`az`）で選んだサブスクリプションのテナント ID を取得し、`azd` に渡します。

ここで再び「Pick an account」が表示されても正常です。**手順 1 と同じアカウント**を選びます。

<img src="docs/images/03-azd-account.png" width="280" alt="azd auth login で再び表示されるアカウント選択画面">

ターミナルに `Logged in to Azure as ...` と表示され、アカウントが合っていればログイン完了です。画像の黄色いメッセージは、`az` の出力形式の変更と `azd` の更新のお知らせです。

![azd のログイン成功を示す Logged in to Azure as の表示例](docs/images/04-azd-signed-in.png)

<a name="4-デプロイして動作を確認する"></a>

### 4. デプロイの前提条件を確認する

```bash
python3 rebuild.py check
```

Docker、各 CLI のバージョン、ログイン状態、主な権限とクォータを確認します。`[未確認]` の項目があれば、表示された案内に沿って確認してください。

### 5. 作成予定のリソースを確認する

```bash
python3 rebuild.py preview
```

対象のサブスクリプションと作成予定のリソースを確認します。この時点では Azure リソースは作成されません。

### 6. Hosted Agent をデプロイする（Azure の利用料が発生します）

```bash
python3 rebuild.py up
```

作成予定のリソースが表示され、手元の Docker で推薦と再推薦のテストが実行されます。テストが `PASS` になったら、サブスクリプションと変更内容を確認します。

確認メッセージが表示されたら、**`deploy` と入力して Enter を押す**と、Azure リソースの作成が始まります。

`up` は Foundry プロジェクト、モデルのデプロイ、Azure Container Registry（ACR）、監視リソースを作成します。

エージェントのデプロイ前に、実行者とプロジェクトのマネージド ID が Foundry と ACR にアクセスできるか確認します。不足分の追加を求められた場合は、対象と範囲を確認し、許可する場合のみ `grant` と入力します。権限を判定できない場合、スクリプトは追加付与を見送ります。

### 7. エージェントが `active` になったら動作を確認する

```bash
python3 rebuild.py verify
```

エージェントに映画の推薦と再推薦を依頼します。2回の回答で作品の順位と予測評価が期待どおりなら `PASS` と表示されます。テスト用の会話は Azure に保存され、推論料が発生します。

## Playground で試す

`up` の最後に表示される Playground URL を開き、同じ会話で次のメッセージを順に送ります。

### 映画を2本推薦してもらう

```text
reader-01 です。これまで読んだ本の評価をもとに、映画を2本、予測評価と一緒に薦めてください。
```

### 1本目を除いて再推薦してもらう

```text
1本目はもう観ました。それを除いて、もう一度2本薦めてください。
```

| 回答 | 1位 | 2位 |
|---|---|---|
| 初回 | 第七軌道の夜明け（4.99） | 深宇宙の郵便船（3.98） |
| 除外後 | 深宇宙の郵便船（3.98） | 日曜だけの喫茶店（1.98） |

Log stream の `[DUPGT]` に `exclude=m01 ranked=m02,m04` があれば、1本目を除外して推薦モデルが再実行されたことを確認できます。

## 検証を終えたら

### 削除対象の環境を確認する

```bash
azd env list
```

デプロイが途中で失敗した場合も、リソースが残ることがあります。現在選択されている環境が今回の検証用環境か確認してください。

### 検証用リソースを削除する（不要になった場合のみ）

```bash
azd down
```

確認画面で削除対象を照合し、今回の検証用リソースだけが表示されている場合に削除を確定してください。
