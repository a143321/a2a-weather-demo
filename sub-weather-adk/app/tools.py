"""
天気予報ツール: wttr.in JSON API から天気データを取得・整形する。

sub-weather エージェントが使用するツール群。
LLM はツール結果を加工せずそのまま返す設計なので、
このファイルで整形まで完結させる。
"""

import json
import logging
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)

# wttr.in の天気コード → 日本語テキスト変換
_WEATHER_CODE_TO_JA: dict[str, str] = {
    "113": "晴れ",
    "116": "晴れ時々曇り",
    "119": "曇り",
    "122": "どんよりとした曇り",
    "143": "霧",
    "176": "ところにより小雨",
    "179": "ところによりみぞれ",
    "182": "ところにより冬雨",
    "185": "ところにより霧雨に霜",
    "200": "ところにより雷雨",
    "227": "小雪",
    "230": "大雪",
    "248": "吹雪",
    "260": "霧のような降雪",
    "263": "小雨 / 霧雨",
    "266": "霧雨",
    "281": "ゆっくりした冷たい霧雨",
    "284": "強い霧雨",
    "293": "小雨",
    "296": "にわか雨",
    "299": "中程度の雨",
    "302": "雨",
    "305": "強い雨",
    "308": "大雨",
    "311": "冷たい霧雨",
    "314": "強い冷たい霧雨",
    "317": "小雨とみぞれ",
    "320": "中程度のみぞれ",
    "323": "ところにより小雪",
    "326": "ところにより雪",
    "329": "ところにより中程度の雪",
    "332": "ところにより大雪",
    "335": "ところにより猛吹雪",
    "338": "大雪",
    "350": "霰",
    "353": "にわか小雨",
    "356": "にわか中程度の雨",
    "359": "にわか大雨",
    "362": "にわか小雨とみぞれ",
    "365": "にわか中程度のみぞれ",
    "368": "にわか小雪",
    "371": "にわか中程度の雪",
    "374": "にわか中程度の霰",
    "377": "にわか中程度の霰",
    "386": "ところにより雷雨",
    "389": "大雷雨",
    "392": "雷雪",
    "395": "中程度の猛吹雪と雷",
}

# 時間帯インデックス → 表示名
_HOURLY_INDEX_TO_LABEL: dict[int, str] = {
    0: "0時",
    1: "3時",
    2: "6時",
    3: "9時",
    4: "12時",
    5: "15時",
    6: "18時",
    7: "21時",
}


def _weather_code_to_ja(code: str) -> str:
    return _WEATHER_CODE_TO_JA.get(code, f"不明（コード: {code}）")


def _format_current_conditions(current: dict) -> str:
    """現在の気象情報を整形する。"""
    obs_time_raw = current.get("localObsDateTime", "")
    try:
        dt = datetime.strptime(obs_time_raw, "%Y-%m-%d %I:%M %p")
        obs_time = dt.strftime("%Y年%m月%d日 %H:%M")
    except ValueError:
        obs_time = obs_time_raw

    temp_c = current.get("temp_C", "不明")
    feels_like = current.get("FeelsLikeC", "不明")
    humidity = current.get("humidity", "不明")
    wind_dir = current.get("winddir16Point", "不明")
    wind_speed = current.get("windspeedKmph", "不明")
    visibility = current.get("visibility", "不明")
    weather_code = current.get("weatherCode", "")
    weather_desc_list = current.get("weatherDesc", [{}])
    weather_desc_en = weather_desc_list[0].get("value", "") if weather_desc_list else ""
    weather_ja = _weather_code_to_ja(weather_code)

    return (
        f"**更新日時**: {obs_time} JST\n\n"
        f"- **天気**: {weather_ja}（{weather_desc_en}）\n"
        f"- **気温**: {temp_c}°C（体感: {feels_like}°C）\n"
        f"- **湿度**: {humidity}%\n"
        f"- **風**: {wind_dir} {wind_speed} km/h\n"
        f"- **視程**: {visibility} km\n"
    )


def _format_daily_summary(weather_day: dict, label: str) -> str:
    """日別サマリーを整形する。"""
    date_str = weather_day.get("date", "")
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        date_label = dt.strftime("%m月%d日")
    except ValueError:
        date_label = date_str

    max_temp = weather_day.get("maxtempC", "不明")
    min_temp = weather_day.get("mintempC", "不明")
    uv_index = weather_day.get("uvIndex", "不明")

    hourly = weather_day.get("hourly", [])
    max_rain_chance = max(
        int(h.get("chanceofrain", 0)) for h in hourly
    ) if hourly else 0

    weather_descs = [
        h.get("weatherDesc", [{}])[0].get("value", "")
        for h in hourly if h.get("weatherDesc")
    ]
    main_weather = weather_descs[len(weather_descs) // 2] if weather_descs else "不明"
    weather_code = hourly[len(hourly) // 2].get("weatherCode", "") if hourly else ""
    weather_ja = _weather_code_to_ja(weather_code)

    return (
        f"### 📅 {label}（{date_label}）\n"
        f"- **天気**: {weather_ja}\n"
        f"- **最高気温**: {max_temp}°C / **最低気温**: {min_temp}°C\n"
        f"- **最大降水確率**: {max_rain_chance}%\n"
        f"- **UV指数**: {uv_index}\n"
    )


def _format_hourly_forecast(weather_day: dict, label: str) -> str:
    """時間帯別予報を整形する。"""
    hourly = weather_day.get("hourly", [])
    if not hourly:
        return ""

    date_str = weather_day.get("date", "")
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        date_label = dt.strftime("%m月%d日")
    except ValueError:
        date_label = date_str

    lines = [f"\n#### 📅 {label}（{date_label}）の時間帯別予報"]
    for i, h in enumerate(hourly):
        time_label = _HOURLY_INDEX_TO_LABEL.get(i, f"{i * 3}時")
        temp = h.get("tempC", "不明")
        code = h.get("weatherCode", "")
        desc_list = h.get("weatherDesc", [{}])
        desc_en = desc_list[0].get("value", "") if desc_list else ""
        weather_ja = _weather_code_to_ja(code)
        rain_chance = h.get("chanceofrain", "0")
        lines.append(
            f"  - **{time_label}**: {weather_ja} {temp}°C"
            f"（降水確率: {rain_chance}%）"
        )

    return "\n".join(lines)


def _format_weather_json(city: str, data: dict) -> str:
    """wttr.in の JSON レスポンスを日本語マークダウンに整形する。"""
    current = data.get("current_condition", [{}])[0]
    weather_days = data.get("weather", [])
    # nearest_area の観測点名（例: Kita-Rokujo）ではなく、
    # ユーザーが指定した都市名をそのままタイトルに使う
    area_name = city

    sections = [f"# 🌤 {area_name}の天気予報"]
    sections.append(_format_current_conditions(current))
    sections.append(f"\n## {len(weather_days)}日間の天気予報\n")

    day_labels = ["今日", "明日", "明後日"]
    for i, day in enumerate(weather_days):
        label = day_labels[i] if i < len(day_labels) else f"{i + 1}日後"
        sections.append(_format_daily_summary(day, label))

    sections.append("\n## 時間帯別予報\n")
    for i, day in enumerate(weather_days[:2]):  # 今日・明日のみ
        label = day_labels[i] if i < len(day_labels) else f"{i + 1}日後"
        hourly_text = _format_hourly_forecast(day, label)
        if hourly_text:
            sections.append(hourly_text)

    return "\n".join(sections)


def get_weather_forecast(city: str) -> str:
    """指定した都市の天気予報を取得し、日本語の整形済みレポートを返す。

    wttr.in の JSON API からリアルタイムの天気データを取得し、
    日本語のマークダウン形式で整形されたレポートを返す。
    LLM はこの結果をそのままユーザーに返すこと。

    Args:
        city: 天気予報を取得する都市名（英語表記推奨）。
              例: "Tokyo", "Osaka", "New York", "London"

    Returns:
        日本語マークダウン形式の天気予報レポート。
        エラーの場合はエラーメッセージを返す。
    """
    url = f"https://wttr.in/{city}?format=j1"
    logger.info(f"[TOOL] get_weather_forecast 開始: city={city}")
    logger.info(f"[TOOL] API リクエスト: {url}")

    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(url)
            response.raise_for_status()
    except httpx.TimeoutException:
        return f"❌ タイムアウト: {city} の天気データの取得に失敗しました。"
    except httpx.HTTPStatusError as e:
        return f"❌ API エラー ({e.response.status_code}): {city} の天気データを取得できませんでした。"
    except httpx.RequestError as e:
        return f"❌ 通信エラー: {city} の天気データの取得中にエラーが発生しました。詳細: {e}"

    try:
        data = response.json()
        logger.info(f"[TOOL] JSON 取得完了: {len(response.content)} バイト")
    except json.JSONDecodeError:
        return f"❌ JSON パースエラー: {city} のレスポンスが不正な形式です。"

    result = _format_weather_json(city, data)
    logger.info(f"[TOOL] 整形完了: {len(result)} 文字")
    return result
