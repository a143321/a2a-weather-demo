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
from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.models import Gemini

from app.tools import get_weather_forecast

_, project_id = google.auth.default()
os.environ["GOOGLE_CLOUD_PROJECT"] = project_id
os.environ["GOOGLE_CLOUD_LOCATION"] = "global"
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

app = App(
    root_agent=root_agent,
    name="app",
)
