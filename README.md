# A2A Weather Demo — ADK × Agent Engine ハイブリッドエージェント

Google ADK の A2A（Agent-to-Agent）プロトコルを使い、2つの Agent Engine が連携して天気予報を提供するデモです。

## アーキテクチャ

```
ユーザー
  ↓（Vertex AI Playground / API）
root-weather-adk   ← ルートエージェント（Agent Engine）
  ↓（A2A / HTTP+JSON）
sub-weather-adk    ← 天気専門エージェント（Agent Engine + A2A サーバー）
  ↓（wttr.in API）
天気データ
```

## プロジェクト構成

```
a2a-weather-demo/
├── README.md
├── .gitignore
├── sub-weather-adk/    # 天気専門サブエージェント（A2A サーバー機能付き）
│   ├── app/
│   │   ├── agent.py           # 天気エージェント定義
│   │   ├── tools.py           # wttr.in 天気取得ツール
│   │   └── agent_engine_app.py
│   ├── a2a_server.py          # ローカル A2A サーバー
│   └── Makefile
└── root-weather-adk/   # ルートエージェント（サブエージェントを A2A 経由で呼び出す）
    ├── app/
    │   ├── agent.py           # RemoteA2aAgent でサブエージェントを呼び出す
    │   └── agent_engine_app.py  # GCPAuth + A2AClientFactory 設定
    ├── docs/
    │   └── a2a_weather_comprehensive.md  # 詳細設計ドキュメント
    └── Makefile
```

## セットアップ

### 前提条件

- Python 3.12+
- [uv](https://github.com/astral-sh/uv)
- Google Cloud プロジェクト（Vertex AI API 有効化済み）
- `gcloud` CLI

### 1. sub-weather-adk（先にデプロイ）

```bash
cd sub-weather-adk
cp .env.example .env  # 必要に応じて編集
uv sync
make deploy
```

デプロイ後、出力された **Agent Card URL** をコピーしておく。

### 2. root-weather-adk

```bash
cd root-weather-adk
cp .env.example .env
# .env の A2A_AGENT_CARD_URL に sub-weather-adk の Agent Card URL を設定
uv sync
make deploy
```

### ローカルテスト

```bash
# ターミナル 1: sub-weather-adk を A2A サーバーとして起動
cd sub-weather-adk && make server

# ターミナル 2: root-weather-adk を ADK Playground で起動
cd root-weather-adk && make playground
```

## 詳細ドキュメント

→ [`root-weather-adk/docs/a2a_weather_comprehensive.md`](./root-weather-adk/docs/a2a_weather_comprehensive.md)

## 技術スタック

| 技術 | 用途 |
|---|---|
| [Google ADK](https://google.github.io/adk-docs/) | エージェントフレームワーク |
| [A2A Protocol](https://google.github.io/A2A/) | エージェント間通信 |
| [Vertex AI Agent Engine](https://cloud.google.com/vertex-ai/generative-ai/docs/reasoning-engine) | マネージドデプロイ |
| [agent-starter-pack](https://github.com/GoogleCloudPlatform/agent-starter-pack) | プロジェクトテンプレート |
| [wttr.in](https://github.com/chubin/wttr.in) | 天気データ（Apache 2.0） |

## ライセンス

Apache License 2.0
