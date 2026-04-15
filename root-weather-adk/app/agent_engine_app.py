# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import logging
import os
from typing import Any

import google.auth
import google.auth.transport.requests
import httpx
import vertexai
from dotenv import load_dotenv
from google.adk.artifacts import GcsArtifactService, InMemoryArtifactService
from google.cloud import logging as google_cloud_logging
from vertexai.agent_engines.templates.adk import AdkApp

from app.agent import app as adk_app
from app.app_utils.telemetry import setup_telemetry
from app.app_utils.typing import Feedback

# Load environment variables from .env file at runtime
load_dotenv()


class GCPAuth(httpx.Auth):
    """GCP サービスアカウントの Bearer Token を httpx リクエストに自動注入する Auth クラス。

    Agent Engine 間の A2A 通信で必要な認証を処理する。
    リクエストごとにトークンをリフレッシュするため、長時間動作にも対応。
    """

    def __init__(self, scopes: list[str] | None = None):
        self._scopes = scopes or ["https://www.googleapis.com/auth/cloud-platform"]

    def auth_flow(self, request: httpx.Request):
        """認証フローの実装。リクエスト送信前に Bearer Token を注入する。"""
        credentials, _ = google.auth.default(scopes=self._scopes)
        credentials.refresh(google.auth.transport.requests.Request())
        request.headers["Authorization"] = f"Bearer {credentials.token}"
        yield request


class AgentEngineApp(AdkApp):
    def set_up(self) -> None:
        """Initialize the agent engine app with logging, telemetry, and GCP auth."""
        vertexai.init()
        setup_telemetry()
        super().set_up()
        logging.basicConfig(level=logging.INFO)
        logging_client = google_cloud_logging.Client()
        self.logger = logging_client.logger(__name__)
        if gemini_location:
            os.environ["GOOGLE_CLOUD_LOCATION"] = gemini_location

        # GCP 認証付き httpx クライアント + トランスポート設定を RemoteA2aAgent に注入
        # ⚠️ pickle 対策: a2a.* の import と httpx.AsyncClient の作成は set_up() 内で行う
        # ⚠️ supported_transports=[] は全許可ではなく JSONRPC のみにフォールバック（A2A SDK 仕様）
        #    → JSONRPC と http_json を明示的に指定する必要がある
        from a2a.client.client import ClientConfig as A2AClientConfig
        from a2a.client.client_factory import ClientFactory as A2AClientFactory
        from a2a.types import TransportProtocol
        from app.agent import weather_sub_agent

        _agent_card_url = os.environ.get("A2A_AGENT_CARD_URL", "")
        _is_remote = _agent_card_url.startswith("https://")
        logging.info(
            f"[SETUP] Injecting A2A client into weather_sub_agent "
            f"(remote={_is_remote}, url={_agent_card_url[:60]}...)"
        )

        # 1. GCP 認証付き httpx クライアント作成
        httpx_client = httpx.AsyncClient(
            timeout=httpx.Timeout(600.0),
            auth=GCPAuth() if _is_remote else None,
        )

        # 2. トランスポート設定（Agent Engine = HTTP+JSON、ローカル = JSONRPC）
        a2a_config = A2AClientConfig(
            httpx_client=httpx_client,
            streaming=False,
            polling=False,
            supported_transports=[
                TransportProtocol.jsonrpc,    # ローカル開発用
                TransportProtocol.http_json,  # Agent Engine 用（必須）
            ],
        )

        # 3. RemoteA2aAgent に注入
        weather_sub_agent._httpx_client = httpx_client
        weather_sub_agent._a2a_client_factory = A2AClientFactory(config=a2a_config)
        logging.info("[SETUP] A2A client factory injected successfully")


    def register_feedback(self, feedback: dict[str, Any]) -> None:
        """Collect and log feedback."""
        feedback_obj = Feedback.model_validate(feedback)
        self.logger.log_struct(feedback_obj.model_dump(), severity="INFO")

    def register_operations(self) -> dict[str, list[str]]:
        """Registers the operations of the Agent."""
        operations = super().register_operations()
        operations[""] = operations.get("", []) + ["register_feedback"]
        return operations


gemini_location = os.environ.get("GOOGLE_CLOUD_LOCATION")
logs_bucket_name = os.environ.get("LOGS_BUCKET_NAME")
agent_engine = AgentEngineApp(
    app=adk_app,
    artifact_service_builder=lambda: (
        GcsArtifactService(bucket_name=logs_bucket_name)
        if logs_bucket_name
        else InMemoryArtifactService()
    ),
)
