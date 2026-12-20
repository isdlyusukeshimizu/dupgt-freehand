# 本の評価から映画を薦める AI エージェント

Microsoft Foundry の Hosted Agent を使ったクロスドメイン推薦のサンプルです。Playground で読者 ID を伝えると、映画の評価履歴がなくても、その読者が本に付けた評価をもとに映画を薦めます。

「1本目はもう観ました」と続けると、Foundry Models の LLM が直前の回答から作品名を特定します。[Freehand](https://github.com/microsoft/FreeHand) は MCP 経由で [推薦モデル DUPGT-CDR](https://github.com/isdlyusukeshimizu/DUPGT-CDR) を呼び出し、その作品を除いたランキングと映画ごとの予測評価を取得します。

![チャットアプリから Entra ID 認証を経て Foundry Agent Service にメッセージを送信。Hosted Agent コンテナー内の Freehand は Agent Identity で Foundry Models を呼び出し、MCP 経由で DUPGT-CDR に推薦を依頼する](docs/images/00-architecture.webp)

<details>
<summary>Playground での会話例を見る</summary>

![初回の推薦で1位だった『第七軌道の夜明け』を視聴済みと伝えると、再推薦では『深宇宙の郵便船』が1位になり、『日曜だけの喫茶店』が2位に入る](docs/images/16-playground-chat.png)

</details>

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

Docker、各 CLI、ログイン状態、サブスクリプションでの主な管理権限、モデルのクォータを確認します。`[未確認]` や `[要確認]` があれば、表示された案内に沿って確認してください。作成するリソースごとのロール割り当ては手順 6 で確認します。

![check の実行例。Docker、ログイン、リソースグループの作成やロール割り当て、クォータなどの項目に OK と表示されている](docs/images/05-check.png)

### 5. 作成予定のリソースを確認する

```bash
python3 rebuild.py preview
```

`Subscription` と `Location` が意図したデプロイ先か確認し、`Create` の行で作成予定のリソースを確認します。この時点では Azure リソースは作成されません。

![preview の実行例。East US 2 に作成予定の Foundry プロジェクト、モデル、コンテナーレジストリ、監視リソースなどが並ぶ](docs/images/06-preview.png)

### 6. Hosted Agent をデプロイする（Azure の利用料が発生します）

```bash
python3 rebuild.py up
```

作成予定のリソースが再び表示されます。続いて、手元の Docker でイメージをビルドし、Freehand から MCP 経由で推薦と再推薦を試します。

<details>
<summary>パッケージの検証と Docker ビルドの表示例</summary>

![パッケージの検証が終わり、Docker のビルドに FINISHED と表示された例](docs/images/07-docker-build.png)

</details>

ここでの `PASS` は、手元で推薦モデルを呼び出せたことを示します。サブスクリプションと変更内容を確認し、Azure にデプロイする場合は **`deploy` と入力して Enter を押します**。

![ローカルテストの PASS に続く、Azure の利用料に関する確認欄に deploy と入力した例](docs/images/08-deploy-confirm.png)

**モデルの選択画面が表示されたら**、[azure.yaml](azure.yaml) と同じ値を指定します。最初の3項目は矢印キーで選び、各画面で **Enter** を押します。最後に容量として **`10`** を入力し、**Enter** を押します。

| 画面の項目 | 選択・入力する値 |
|---|---|
| モデル（AI model） | `gpt-5.4-mini` |
| バージョン（version） | `2026-03-17` |
| デプロイの種類（SKU） | `GlobalStandard` |
| 容量（deployment capacity） | `10` |

<details>
<summary>モデルの選択から容量の入力までの4画面を見る</summary>

画面の `quota available` は利用可能なクォータです。表示される数値は環境によって異なります。

![モデルの一覧から gpt-5.4-mini を選択](docs/images/09-model.png)

![バージョンに 2026-03-17 を選択](docs/images/10-model-version.png)

![SKU に GlobalStandard を選択](docs/images/11-model-sku.png)

![deployment capacity に 10 を入力](docs/images/12-model-capacity.png)

</details>

リソースの作成後、[access.py](access.py) が Foundry と Azure Container Registry（ACR）のロール割り当てを確認します。確認対象は、実行者と Foundry プロジェクトのマネージド ID です。

**`grant` の入力を求められた場合**は、対象の ID、ロール、適用範囲を確認してください。追加を許可する場合は `grant` と入力し、追加せずに進む場合は空欄のまま **Enter** を押します。

エージェントのデプロイが完了すると、`dupgt-freehand` の行に `Done` と表示されます。

![azd deploy で dupgt-freehand のステータスが Done になった例](docs/images/13-access-check.png)

`up` の最後に表示される一覧で、**`Status` が `active`** になっていることを確認します。

![デプロイした dupgt-freehand の Status が active になった例](docs/images/14-agent-active.png)

<a name="playground-url"></a>

同じ一覧の下部にある **`Playground URL`** が、ブラウザーでエージェントと会話するためのリンクです。`Endpoint (responses)` の1行上にあります。

![ターミナルの出力で、Endpoint (responses) のすぐ上にある Playground URL の行を赤枠で示した例](docs/images/14-playground-url.png)

見逃した場合は、デプロイしたディレクトリで `python3 rebuild.py show` を実行すると、同じ一覧を再表示できます。

### 7. エージェントが `active` になったら動作を確認する

```bash
python3 rebuild.py verify
```

Azure 上のエージェントに映画を2本薦めてもらい、続けて「1本目」を除いた再推薦を依頼します。テスト用の会話は Foundry に保存され、推論料が発生します。

2回の回答で作品の順位と予測評価が期待どおりなら **`PASS`** と表示されます。この例では、初回の1位『第七軌道の夜明け』が候補から外れ、2位だった『深宇宙の郵便船』が1位になります。

![verify の実行例。2回目は深宇宙の郵便船と日曜だけの喫茶店が推薦され、2回とも作品順と予測評価が一致して PASS と表示された](docs/images/15-verify.png)

## Playground で試す

[手順 6 の `Playground URL`](#playground-url) をブラウザーで開き、同じ会話で次のメッセージを順に送ります。

> [!NOTE]
> このデモで使える読者 ID は [`reader-01` と `reader-02`](examples/demo/catalog.json#L47-L94) の2つです。下の例では `reader-01` を使います。
>
> [AGENTS.md](AGENTS.md#L4) では「ID が不明なら尋ねる。別の人の ID を仮定しない。」と指示しています。`1,2` と入力しても、`1` を `reader-01` に読み替えるルールはありません。読者 ID は省略せず、登録されているとおりに入力してください。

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

`DEFAULT` が `true` の行が、現在選択されている環境です。`NAME` 列の環境名が、今回の検証で作成した環境名と一致することを確認します。

![azd env list の実行例。DEFAULT が true の行の NAME に、dupgt- で始まる環境名が表示されている](docs/images/17-azd-env-list.png)

デプロイが途中で失敗した場合も、Azure にリソースが残ることがあります。

### 検証用リソースを削除する（不要になった場合のみ）

```bash
azd down
```

確認画面に表示されるリソースグループ名が、先ほどの環境名の先頭に `rg-` を付けた名前と一致することを確認します。**リソースグループとその中のすべてのリソースを削除してよい場合のみ、`Yes` を選んで Enter を押してください。**

![azd down の確認画面で検証用リソースグループの削除に Yes を選び、SUCCESS と表示された例](docs/images/18-azd-down.png)

`SUCCESS: Your application was removed from Azure` と表示されたら、削除は完了です。手元のソースコードは残ります。
