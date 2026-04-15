# A2A ハイブリッドエージェントシステム — 包括設計・実装ドキュメント

> **対象プロジェクト**: `sub-weather-adk` / `root-weather-adk`  
> **記録日**: 2026年4月  
> **ADK バージョン**: google-adk >= 1.16.0  
> **ステータス**: 本番デプロイ済み（us-central1）

---

## 1. システム概要

### 目的

Google ADK（Agent Development Kit）と A2A（Agent-to-Agent）プロトコルを用いて、
2つのエージェントを連携させる「ハイブリッド分散エージェント」を実現する。

- **sub-weather-adk**: 天気予報データを取得・整形して返す専門エージェント（A2A サーバー）
- **root-weather-adk**: ユーザーの質問を受け取り、sub-weather に委任するルートエージェント

### 全体アーキテクチャ

```
ユーザー
  │
  ▼
root-weather-adk（Agent Engine / ADK Playground）
  │  RemoteA2aAgent
  │  A2A プロトコル（HTTP+JSON）
  ▼
sub-weather-adk（Agent Engine / uvicorn ローカルサーバー）
  │  get_weather_forecast ツール
  ▼
wttr.in JSON API（外部天気データ）
```

### プロジェクト構成

```
antigravity/
├── sub-weather-adk/          # adk_a2a テンプレート
│   ├── app/
│   │   ├── agent.py          # ★ 天気専門エージェント定義
│   │   ├── tools.py          # ★ wttr.in 天気取得ツール（追加ファイル）
│   │   ├── agent_engine_app.py  # Agent Engine デプロイ用ラッパー（テンプレートのまま）
│   │   └── app_utils/        # テレメトリ・デプロイユーティリティ
│   ├── a2a_server.py         # ★ ローカル A2A サーバー起動スクリプト（追加ファイル）
│   ├── Makefile              # ★ server ターゲット追加・us-central1 指定
│   └── pyproject.toml        # ★ httpx, python-dotenv 追加
│
└── root-weather-adk/         # adk テンプレート
    ├── app/
    │   ├── agent.py          # ★ RemoteA2aAgent 使用（テンプレートから変更）
    │   └── agent_engine_app.py  # テンプレートのまま（無修正）
    ├── docs/
    │   └── implementation_guide.md
    ├── Makefile              # ★ us-central1 + --set-env-vars 追加
    └── pyproject.toml        # ★ google-adk[a2a], a2a-sdk, python-dotenv 追加
```

> ★ = テンプレートから変更・追加したファイル

---

## 2. A2A プロトコルの基礎知識

### A2A とは

Agent-to-Agent（A2A）は Google が中心となって策定したオープンプロトコル。
エージェント同士が標準化された HTTP API で通信する仕様。

### Agent Card

各 A2A サーバーが `/.well-known/agent.json` で公開するメタデータ。
クライアント（root agent）はここを見て「このエージェントに何ができるか」を知る。

```bash
# ローカルサーバーの Agent Card を確認
curl -s http://localhost:8001/.well-known/agent.json | python3 -m json.tool

# Agent Engine（本番）の Agent Card を確認
curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  https://us-central1-aiplatform.googleapis.com/v1beta1/projects/PROJECT/locations/us-central1/reasoningEngines/ENGINE_ID/a2a/v1/card
```

### Agent Card URL のフォーマット

| 環境 | URL フォーマット |
|---|---|
| ローカル | `http://localhost:8001/.well-known/agent.json` |
| Agent Engine | `https://us-central1-aiplatform.googleapis.com/v1beta1/projects/{PROJECT}/locations/us-central1/reasoningEngines/{ENGINE_ID}/a2a/v1/card` |

### トランスポートプロトコル

| トランスポート | 用途 |
|---|---|
| `JSONRPC` | ローカル開発デフォルト |
| `HTTP+JSON` | **Agent Engine（本番）必須** |
| `GRPC` | 高パフォーマンス環境向け |

Agent Engine は `HTTP+JSON` のみサポート。Agent Card の `preferredTransport` フィールドで指定される。

---

## 3. sub-weather-adk の実装

### 3.1 agent.py — 天気専門エージェント

`adk_a2a` テンプレートのダミーツールを `get_weather_forecast` に差し替えたもの。
構造はテンプレートに準拠（最小差分）。

```python
# app/agent.py
import os
import google.auth
from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.models import Gemini
from app.tools import get_weather_forecast

_, project_id = google.auth.default()
os.environ["GOOGLE_CLOUD_PROJECT"] = project_id
os.environ["GOOGLE_CLOUD_LOCATION"] = "global"   # Gemini の接続先（グローバルエンドポイント）
os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "True"

root_agent = Agent(
    name="weather_sub_agent",
    model=Gemini(model="gemini-2.5-flash"),
    description="指定都市の天気予報をJSON APIから取得し、日本語で整形して返すエージェント",
    instruction=(
        "あなたは天気予報専門エージェントです。"
        "ユーザーから都市名を受け取ったら、必ず get_weather_forecast ツールを呼び出し、"
        "その結果をそのままユーザーに返してください。"
        "都市名が日本語の場合は英語に変換してください（例：東京→Tokyo）。"
    ),
    tools=[get_weather_forecast],
)

app = App(root_agent=root_agent, name="app")
```

**設計のポイント:**
- `GOOGLE_CLOUD_LOCATION=global`: リージョン固定せず Gemini グローバルエンドポイントを使用（自動フェイルオーバー）
- `name="weather_sub_agent"`: root 側の `RemoteA2aAgent` の name と一致させる

### 3.2 tools.py — 天気取得ツール（追加ファイル）

wttr.in の JSON API からリアルタイムの天気データを取得し、
日本語マークダウンに整形する。LLM はこの結果を一切加工せず返す設計。

```
tools.py の構成:
  get_weather_forecast(city: str) → str   # 公開エントリポイント
    ├── _format_weather_json()             # JSON → マークダウン変換
    │     ├── _format_current_conditions() # 現在の気象条件
    │     ├── _format_daily_summary()      # 3日間の日別サマリー
    │     └── _format_hourly_forecast()    # 時間帯別予報（今日・明日）
    └── _weather_code_to_ja()              # 天気コード → 日本語変換
```

```python
def get_weather_forecast(city: str) -> str:
    """指定した都市の天気予報を取得し、日本語の整形済みレポートを返す。"""
    url = f"https://wttr.in/{city}?format=j1"
    with httpx.Client(timeout=10.0) as client:
        response = client.get(url)
        response.raise_for_status()
    data = response.json()
    return _format_weather_json(city, data)
```

**依存ライブラリ追加（pyproject.toml）:**
```toml
"httpx>=0.27.0,<1.0.0",
"python-dotenv>=1.0.0,<2.0.0",
```

### 3.3 agent_engine_app.py — Agent Engine デプロイ用ラッパー（テンプレートのまま）

`adk_a2a` テンプレートが生成したファイルを**無修正**で使用。
`A2aAgent` ベースクラスを使い、A2A エグゼキューターと Agent Card を構築する。

```python
from vertexai.preview.reasoning_engines import A2aAgent  # ⚠️ preview 名前空間

class AgentEngineApp(A2aAgent):
    @staticmethod
    def create(...) -> Any:
        # Agent Card を動的に構築
        agent_card = asyncio.run(AgentEngineApp.build_agent_card(app=app))
        return AgentEngineApp(
            agent_executor_builder=lambda: A2aAgentExecutor(runner=create_runner()),
            agent_card=agent_card,
        )

    @staticmethod
    async def build_agent_card(app: App) -> AgentCard:
        agent_card.preferred_transport = TransportProtocol.http_json  # Agent Engine は HTTP+JSON 必須
        agent_card.supports_authenticated_extended_card = True
        return agent_card
```

**ポイント:**
- `preferred_transport = TransportProtocol.http_json`: Agent Engine は JSONRPC 非サポートのため必須
- `supports_authenticated_extended_card = True`: GCP Bearer Token 認証を宣言
- `InMemorySessionService`: セッションはメモリ管理（ステートレス設計）

### 3.4 a2a_server.py — ローカル A2A サーバー（追加ファイル）

ローカル開発時に sub-weather エージェントを A2A サーバーとして起動する。

```python
# a2a_server.py（全体 11行）
from dotenv import load_dotenv
load_dotenv()

from google.adk.a2a.utils.agent_to_a2a import to_a2a
from app.agent import root_agent

# A2A サーバーアプリ（uvicorn で起動）
a2a_app = to_a2a(root_agent, port=8001)
```

**起動コマンド:**
```bash
make server
# 内部: uv run uvicorn a2a_server:a2a_app --host localhost --port 8001
```

---

## 4. root-weather-adk の実装

### 4.1 agent.py — RemoteA2aAgent を使うルートエージェント

テンプレートの `adk` から最小限の変更で A2A クライアントを実現。

```python
# app/agent.py
import os
import google.auth
from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent  # ⚠️ 直接 import 必要
from google.adk.apps import App
from google.adk.models import Gemini

load_dotenv()

_, project_id = google.auth.default()
os.environ["GOOGLE_CLOUD_PROJECT"] = project_id
os.environ["GOOGLE_CLOUD_LOCATION"] = "global"
os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "True"

weather_sub_agent = RemoteA2aAgent(
    name="weather_sub_agent",
    agent_card=os.environ.get(
        "A2A_AGENT_CARD_URL",
        "http://localhost:8001/.well-known/agent.json",  # ローカルデフォルト
    ),
    httpx_client=None,  # ⚠️ pickle 対策: None で初期化（set_up() で注入される）
)

root_agent = Agent(
    name="root_agent",
    model=Gemini(model="gemini-2.5-flash"),
    description="天気予報を提供するルートエージェント",
    instruction="あなたは天気情報アシスタントです。天気の質問は weather_sub_agent に委任してください。",
    sub_agents=[weather_sub_agent],
)

app = App(root_agent=root_agent, name="app")
```

**3つの重要ポイント（Experimental 対応）:**

#### ① RemoteA2aAgent の import パス（ADK 1.x 固有）

```python
# ❌ 動かない（google.adk.agents.__init__ に未エクスポート）
from google.adk.agents import RemoteA2aAgent

# ✅ 正しい（モジュール直接 import）
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
```

#### ② httpx_client=None（pickle 対策）

Agent Engine デプロイ時、エージェントオブジェクトは pickle でシリアライズされる。
httpx クライアントは pickle 不可のため、`None` で初期化する。
Agent Engine 側の `set_up()` で適切なクライアントが注入される。

```python
# ❌ pickle エラーになる
weather_sub_agent = RemoteA2aAgent(
    agent_card="...",
    httpx_client=httpx.Client()  # pickle 不可
)

# ✅ None で初期化（遅延注入）
weather_sub_agent = RemoteA2aAgent(
    agent_card="...",
    httpx_client=None
)
```

#### ③ A2A_AGENT_CARD_URL の環境変数管理

| 環境 | 値 | 設定方法 |
|---|---|---|
| ローカル | `http://localhost:8001/.well-known/agent.json` | `.env` ファイル |
| Agent Engine | `https://us-central1-aiplatform.googleapis.com/v1beta1/...` | `--set-env-vars` (make deploy) |

### 4.2 agent_engine_app.py — GCPAuth を追加（テンプレートから変更）

`adk` テンプレートをベースに、Agent Engine 間 A2A 通信用の GCP 認証を追加。

```python
import google.auth
import google.auth.transport.requests
import httpx
from vertexai.agent_engines.templates.adk import AdkApp


class GCPAuth(httpx.Auth):
    """GCP Bearer Token を httpx リクエストに自動注入する Auth クラス。

    Agent Engine 間の A2A 通信で必要な認証を処理する。
    リクエストごとにトークンをリフレッシュするため、長時間動作にも対応。
    """
    def __init__(self, scopes: list[str] | None = None):
        self._scopes = scopes or ["https://www.googleapis.com/auth/cloud-platform"]

    def auth_flow(self, request: httpx.Request):
        credentials, _ = google.auth.default(scopes=self._scopes)
        credentials.refresh(google.auth.transport.requests.Request())
        request.headers["Authorization"] = f"Bearer {credentials.token}"
        yield request


class AgentEngineApp(AdkApp):
    def set_up(self) -> None:
        vertexai.init()
        setup_telemetry()
        super().set_up()
        ...
        # ⚠️ pickle 対策: httpx.AsyncClient は pickle 不可のため
        #    モジュールロード時ではなく set_up() 内で初期化する
        from app.agent import weather_sub_agent
        _agent_card_url = os.environ.get("A2A_AGENT_CARD_URL", "")
        _is_remote = _agent_card_url.startswith("https://")
        weather_sub_agent._httpx_client = httpx.AsyncClient(
            timeout=httpx.Timeout(600.0),
            auth=GCPAuth() if _is_remote else None,
        )
```

**ポイント:**
- `GCPAuth` は `httpx.Auth` のサブクラス — sync/async 両方の httpx クライアントで動作する
- `set_up()` 内で注入することで pickle 問題を回避（`httpx.AsyncClient` は pickle 不可）
- `_is_remote` で URL が `https://` で始まる場合のみ認証付きクライアントを使用（ローカル開発との共存）

---

## 5. 設計判断: sub_agents 方式 vs tools 方式

### 今回採用: sub_agents 方式（RemoteA2aAgent）

```
ユーザー → root_agent → [委任] → weather_sub_agent → 結果をそのまま返す
```

**特徴:**
- sub の返答はルート LLM を**経由しない**（委任・transfer パターン）
- 実装がシンプル（ADK 公式チュートリアル準拠）
- sub の出力整形が不要な場合に適している

**今回の天気予報ユースケースに合っている理由:**  
`tools.py` で整形済みのレポートを返すため、ルート LLM による再整形が不要。

### 代替案: tools 方式（A2AClientFactory）

```
ユーザー → root_agent → ツール呼び出し → sub_agent → 生データ → root LLM が整形 → ユーザー
```

**特徴:**
- sub の返答がルート LLM を**経由する**（ルートが再加工できる）
- ルートが複数サブの情報を統合して回答する場合に有利
- 実装が複雑（A2AClientFactory を手動管理）

**将来の第3弾記事のテーマ:** sub_agents の結果をルート LLM に返す高度な連携
（ADK が `return_to_parent=True` 相当をサポートした場合）

---

## 6. デプロイ

### デプロイ順序

```
Step 1: sub-weather-adk を us-central1 にデプロイ
         ↓ Agent Card URL 取得
Step 2: root-weather-adk/.env の A2A_AGENT_CARD_URL を更新
         ↓
Step 3: root-weather-adk をデプロイ（Makefile が .env から URL を自動注入）
```

### Makefile の仕組み

**sub-weather-adk/Makefile:**
```makefile
deploy:
    uv run -m app.app_utils.deploy \
        --location us-central1 \          # デプロイリージョン
        --source-packages=./app \
        --entrypoint-module=app.agent_engine_app \
        --entrypoint-object=agent_engine \
        ...
```

**root-weather-adk/Makefile:**
```makefile
deploy:
    $(eval A2A_URL := $(shell grep '^A2A_AGENT_CARD_URL' .env | cut -d= -f2-))
    uv run -m app.app_utils.deploy \
        --location us-central1 \
        --set-env-vars="A2A_AGENT_CARD_URL=$(A2A_URL)" \  # .env から読み込んで注入
        ...
```

**なぜ `--set-env-vars` が必要か:**  
`.env` ファイルは**ローカル実行時のみ**読まれる。Agent Engine 上では環境変数を
デプロイ時に `--set-env-vars` で渡す必要がある。

### デプロイ時間

Agent Engine のデプロイは**5〜10分**かかる。  
理由: コンテナビルド・スケーリング設定・マネージドランタイム初期化が内部で行われるため。

デプロイ完了後に出力される情報:

```
✅ Deployment successful!
🪪 Agent Card URL: https://us-central1-aiplatform.googleapis.com/v1beta1/projects/.../a2a/v1/card
Engine ID: XXXXXXXXXXXXXXXXXX
```

### GCP リージョンの選択理由

| リージョン | 新機能 | レイテンシ（日本から） | 採用理由 |
|---|---|---|---|
| `us-central1` | ✅ 最も早い | ❌ 遠い | **採用**: Experimental 機能を最速で利用 |
| `us-west1` | ✅ 早い | △ やや遠い | 開発・デバッグ向き |
| `asia-northeast1` | ❌ 遅い | ✅ 近い | 本番・日本ユーザー向け |

---

## 7. ローカルテスト

### Step 1: 依存パッケージのインストール

```bash
# sub-weather-adk
cd ~/projects/antigravity/a2a-weather-demo/sub-weather-adk
uv sync   # または make install

# root-weather-adk
cd ~/projects/antigravity/a2a-weather-demo/root-weather-adk
uv sync
```

> **`make install` が動かない場合:**
> `uv` がシステムの PATH に通っていない可能性。`source ~/.bashrc` 後に再試行。

### Step 2: A2A サーバー + Playground 起動

```bash
# ターミナル 1: sub-weather-adk（A2A サーバー）
cd ~/projects/antigravity/a2a-weather-demo/sub-weather-adk
make server           # http://localhost:8001 で起動

# ターミナル 2: root-weather-adk（ADK Playground）
cd ~/projects/antigravity/a2a-weather-demo/root-weather-adk
make playground       # http://localhost:8501 をブラウザで開く
```

### Step 3: テスト

ADK Playground で「東京の天気を教えて」と入力。期待する動作:
```
ユーザー → root_agent → weather_sub_agent（RemoteA2aAgent）
→ A2A リクエスト → sub-weather（localhost:8001）
→ get_weather_forecast("Tokyo") → wttr.in API
→ 日本語マークダウンレポートを返却
```

### A2A 通信の確認コマンド

```bash
# Agent Card の確認
curl -s http://localhost:8001/.well-known/agent.json | python3 -m json.tool

# A2A タスクの手動送信
curl -X POST http://localhost:8001/ \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": "test-1",
    "method": "message/send",
    "params": {
      "message": {
        "role": "user",
        "parts": [{"kind": "text", "text": "東京の天気を教えて"}],
        "messageId": "msg-001"
      }
    }
  }'
```

---

## 8. 環境変数一覧

| 変数名 | 用途 | ローカル | Agent Engine |
|---|---|---|---|
| `GOOGLE_CLOUD_PROJECT` | GCP プロジェクト ID | `.env` | ADC から自動取得 |
| `GOOGLE_CLOUD_LOCATION` | Gemini エンドポイント | `global` | `global` |
| `GOOGLE_GENAI_USE_VERTEXAI` | Vertex AI 使用フラグ | `True` | `True` |
| `A2A_AGENT_CARD_URL` | sub-weather の接続先 | `http://localhost:8001/...` | Agent Engine の URL |
| `LOGS_BUCKET_NAME` | ログ保存先 GCS バケット | （未設定時はメモリ） | 任意 |

---

## 9. ⚠️ Experimental/Beta コンポーネントと変更リスク

> **⚠️ 本システムは 2026年4月時点の実装です。**  
> 以下のコンポーネントは Google ADK の更新により変更される可能性があります。

| # | 場所 | 現在のコード | リスク | 変更後の予想 |
|---|---|---|---|---|
| 1 | Agent Card URL | `v1beta1/.../a2a/v1/card` | GA 時に `/v1/` に変更 | `.env` 書き換えのみ |
| 2 | `agent_engine_app.py` | `vertexai.preview.reasoning_engines` | `preview` 名前空間が削除される | `vertexai.reasoning_engines` に変更 |
| 3 | `agent.py` (root) | `google.adk.agents.remote_a2a_agent` | `__init__` に公式エクスポートされる | `from google.adk.agents import RemoteA2aAgent` に変更（シンプルになる）|
| 4 | 起動時警告 | `[EXPERIMENTAL] RemoteA2aAgent` | 安定版移行後に警告消える | 対応不要 |
| 5 | GEMINI.md のモデル | `gemini-3-flash-preview` | Preview モデルは廃止される | `gemini-2.5-flash` など安定版に更新 |

**影響の大きさ:**
```
大きい: vertexai.preview の削除 → agent_engine_app.py の修正が必要
中くらい: v1beta1 URL の変更 → .env の書き換えだけで OK
小さい: import パスの変更 → 1行の修正で OK
```

**変更の見つけ方:**  
[ADK Python Releases](https://github.com/google/adk-python/releases) で `BREAKING CHANGE` を検索。

**Zenn 記事向け免責文:**
```
> ⚠️ **注意**: 本記事は 2026年4月時点の実装です。
> Agent Engine A2A サポートは現在 Experimental/Preview のため、
> Google ADK のアップデートにより動作しなくなる可能性があります。
> 最新の情報は ADK リリースノートを確認してください。
```

---

## 10. agent-starter-pack テンプレートについて

`agent-starter-pack` は Google Cloud が提供するエージェントプロジェクト生成ツール。`npx create-react-app` の Python / GCP 版。

```
agent-starter-pack（生成ツール）
  ↓ 内部で使う
google-adk（エージェントランタイム）
  ↓ 内部で使う
google-genai（Gemini API / Vertex AI）
```

### 事前準備: uv / uvx のインストール

```bash
# 公式インストーラー（推奨）
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.bashrc   # PATH に反映

# snap の場合（Ubuntu）
sudo snap install astral-uv --classic

# 確認
uv --version && uvx --version
```

> **`uvx` とは:** Python 版の `npx`。ローカルにインストールせずパッケージを一時実行できる。

### テンプレートの選択

| テンプレート | 用途 | 今回の対応 |
|---|---|---|
| `adk_a2a` | A2A サーバー | `sub-weather-adk` |
| `adk` | 通常の ADK エージェント | `root-weather-adk` |

### プロジェクト作成コマンド

```bash
# sub-weather-adk（A2A サーバー）
mkdir sub-weather-adk && cd sub-weather-adk
uvx agent-starter-pack create -if sub-weather-adk
# 選択: adk_a2a → agent_engine → simple（CI/CDなし）→ us-central1

# root-weather-adk（RemoteA2aAgent）
cd ..
mkdir root-weather-adk && cd root-weather-adk
uvx agent-starter-pack create -if root-weather-adk
# 選択: adk → agent_engine → simple（CI/CDなし）→ us-central1
```

| オプション | 意味 |
|---|---|
| `-if` | 現在のフォルダにそのまま展開（in-folder） |
| `-a adk_a2a` | A2A テンプレート指定（非対話式） |
| `-d agent_engine` | デプロイ先指定（非対話式） |
| `-p` | prototype モード（CI/CD・Terraform なし） |

### テンプレートからの差分（変更ファイル）

**sub-weather-adk:**

| ファイル | 変更内容 |
|---|---|
| `app/agent.py` | ダミーツール → `get_weather_forecast` に差し替え |
| `app/tools.py` | **新規追加**: wttr.in API 天気取得・整形ツール |
| `a2a_server.py` | **新規追加**: ローカル A2A サーバー起動（11行） |
| `Makefile` | `server` ターゲット追加（ローカル A2A 起動用） |
| `pyproject.toml` | `httpx`, `python-dotenv` を依存関係に追加 |

**root-weather-adk:**

| ファイル | 変更内容 |
|---|---|
| `app/agent.py` | `RemoteA2aAgent` 追加、`load_dotenv()` 追加 |
| `app/agent_engine_app.py` | `GCPAuth` クラス追加、`A2AClientFactory` で http_json 対応 |
| `pyproject.toml` | `google-adk[a2a]`, `a2a-sdk`, `python-dotenv` を追加 |

### テンプレートの提供するもの

```
生成されるファイル:
  app/agent.py              ← ★ 変更する
  app/agent_engine_app.py   ← ★ GCPAuth 追加（root のみ）
  app/app_utils/            ← そのまま（telemetry, deploy, typing ユーティリティ）
  Makefile                  ← ★ 一部変更（location, env-vars）
  pyproject.toml            ← ★ 依存追加
  GEMINI.md                 ← Gemini CLI 用コンテキスト（そのまま）
  tests/                    ← テスト雛形（そのまま）
  .env.example              ← ★ 参考に .env を作成
```

### make コマンド一覧

| コマンド | 内容 |
|---|---|
| `make install` | 依存パッケージのインストール（`uv sync`） |
| `make playground` | ADK Web UI でエージェントをテスト（ポート 8501） |
| `make server` | ★ A2A サーバーとしてローカル起動（ポート 8001）※追加 |
| `make deploy` | Agent Engine にデプロイ |
| `make inspector` | A2A Protocol Inspector（Node.js ビルド必要） |
| `make test` | テスト実行 |
| `make lint` | コード品質チェック |

---

## 11. 🔧 トラブルシューティング（Agent Engine デプロイ後）

### エラー1: 401 Unauthorized

```
HTTP Error 401: Client error '401 Unauthorized' for url '.../a2a/v1/card'
```

**原因:** `RemoteA2aAgent` がデフォルトで認証なし httpx クライアントを使用するため。

**対処:**  
`agent_engine_app.py` に `GCPAuth` クラスを追加し、`set_up()` 内で認証済みクライアントを注入する（セクション 4.2 参照）。

```python
weather_sub_agent._httpx_client = httpx.AsyncClient(
    timeout=httpx.Timeout(600.0),
    auth=GCPAuth() if _is_remote else None,
)
```

---

### エラー2: 403 Forbidden（GCPAuth 追加後も発生）

```
HTTP Error 403: Client error '403 Forbidden' for url '.../a2a/v1/card'
```

**原因:** GCP 認証トークンは送れているが、root-weather-adk の **サービスアカウントに sub-weather-adk の呼び出し権限がない**。

**確認方法 — どの SA が使われているかを見る:**
```bash
# デプロイログの末尾に表示される
Service Account: service-XXXXXXXXXX@gcp-sa-aiplatform-re.iam.gserviceaccount.com
```

**対処 — IAM ロールを付与する:**
```bash
gcloud projects add-iam-policy-binding YOUR_PROJECT_ID \
  --member="serviceAccount:service-XXXXXXXXXX@gcp-sa-aiplatform-re.iam.gserviceaccount.com" \
  --role="roles/aiplatform.user"
```

> ⚠️ IAM の反映に 1〜2 分かかる場合がある。エラーが続く場合は少し待ってから再試行。

**エラー進捗の見方:**

| エラーコード | 意味 | 状態 |
|---|---|---|
| `401 Unauthorized` | 認証なし（トークン未送信） | GCPAuth 未実装 |
| `403 Forbidden` | 認証あり、権限なし | **IAM 設定が必要** |
| `200 OK` | 成功 | ✅ 動作中 |

---

### ログの確認方法

```bash
# root-weather-adk（Engine ID: 922297291413389312）のログ
gcloud logging read \
  'resource.type="aiplatform.googleapis.com/ReasoningEngine" AND resource.labels.reasoning_engine_id="922297291413389312"' \
  --project=elegant-karma-492109-n2 \
  --limit=30 \
  --format="value(textPayload, jsonPayload.message, severity)"
```

**確認すべきログメッセージ:**

| ログ | 意味 |
|---|---|
| `[SETUP] GCP Auth httpx client injected successfully` | GCPAuth が正常に注入された ✅ |
| `[SETUP] Injecting httpx client ... remote=True` | リモート判定が正しく動作 ✅ |
| `HTTP/1.1 401 Unauthorized` | GCPAuth が効いていない → `agent_engine_app.py` を確認 |
| `HTTP/1.1 403 Forbidden` | IAM 権限不足 → `gcloud` で `roles/aiplatform.user` を付与 |
| `HTTP/1.1 200 OK` | A2A 通信成功 ✅ |

---

## 12. 📚 関連リンク

| リソース | URL |
|---|---|
| agent-starter-pack GitHub | https://github.com/GoogleCloudPlatform/agent-starter-pack |
| ADK Python GitHub | https://github.com/google/adk-python |
| ADK Python Releases（変更追跡用） | https://github.com/google/adk-python/releases |
| A2A Protocol | https://a2a-protocol.org/ |
| ADK ドキュメント | https://google.github.io/adk-docs/ |
| Vertex AI Agent Engine ドキュメント | https://cloud.google.com/vertex-ai/docs/reasoning-engines/overview |
| wttr.in API | https://wttr.in/:help |
