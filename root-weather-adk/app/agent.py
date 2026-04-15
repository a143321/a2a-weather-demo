# ruff: noqa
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

import os

import google.auth
from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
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
        "http://localhost:8001/.well-known/agent.json",
    ),
    httpx_client=None,  # pickle 対策: set_up() で注入
)

root_agent = Agent(
    name="root_agent",
    model=Gemini(model="gemini-2.5-flash"),
    description="天気予報を提供するルートエージェント",
    instruction="あなたは天気情報アシスタントです。天気の質問は weather_sub_agent に委任してください。",
    sub_agents=[weather_sub_agent],
)

app = App(
    root_agent=root_agent,
    name="app",
)
