"""
ローカル開発用 A2A サーバー。

sub-weather-adk エージェントを A2A プロトコルでサービスとして公開する。
使用方法:
    make server
    または
    uv run uvicorn a2a_server:a2a_app --host localhost --port 8001
"""

from dotenv import load_dotenv
load_dotenv()

from google.adk.a2a.utils.agent_to_a2a import to_a2a
from app.agent import root_agent

# A2A サーバーアプリ（uvicorn で起動）
a2a_app = to_a2a(root_agent, port=8001)
