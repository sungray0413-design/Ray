"""core/llm.py
統一呼叫 ChatGPT (OpenAI)、Claude (Anthropic)、Gemini (Google)。

API Key 放在 .streamlit/secrets.toml（或同名環境變數）：
    OPENAI_API_KEY    = "sk-..."
    ANTHROPIC_API_KEY = "sk-ant-..."
    GEMINI_API_KEY    = "AI..."          # 也接受 GOOGLE_API_KEY

套件（只需要安裝你會用到的）：
    pip install openai anthropic google-genai
"""
from __future__ import annotations

import time

from core.config import get_secret
from core.log import get_logger

log = get_logger(__name__)

SYSTEM_PROMPT = (
    "你是資料分析助理。使用者會提供從 YouTube 後台下載的資料，以及程式已精確計算的加總與統計。"
    "請以繁體中文回答；引用資料中的數字時以提供的加總與統計為準，不要自己重新加總大量數字；"
    "資料若被截斷（只列出前 N 列），請在結論中說明；資料不足以回答時要明說，不要編造。"
)

# 模型名稱更新很快，這裡只是常用建議；介面上可以按「列出可用模型」查你的帳號實際能用的，或自訂模型 ID。
PROVIDERS = {
    "ChatGPT (OpenAI)": {
        "keys": ["OPENAI_API_KEY"], "pip": "openai",
        "models": ["gpt-6.1-terra", "gpt-6-luna", "gpt-6.1-sol", "gpt-6-astra"],
    },
    "Claude (Anthropic)": {
        "keys": ["ANTHROPIC_API_KEY"], "pip": "anthropic",
        "models": ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5", "claude-fable-5-1"],
    },
    "Gemini (Google)": {
        "keys": ["GEMINI_API_KEY", "GOOGLE_API_KEY"], "pip": "google-genai",
        "models": ["gemini-3.8-flash", "gemini-4-argon", "gemini-flash-latest"],
    },
}


# ---------- API Key ----------
def get_api_key(provider: str) -> str:
    for name in PROVIDERS[provider]["keys"]:
        val = get_secret(name)
        if val:
            return val
    return ""


def has_key(provider: str) -> bool:
    return bool(get_api_key(provider))


def _require_key(provider: str) -> str:
    key = get_api_key(provider)
    names = " 或 ".join(PROVIDERS[provider]["keys"])
    if not key:
        raise ValueError(f"找不到 {provider} 的 API Key。請在 .streamlit/secrets.toml 加入 {names}，然後重啟 Streamlit。")
    if not key.isascii():
        raise ValueError(f"{names} 含有中文或全形字元（可能還留著提示文字）。內容只能是半形英數字與符號，請重新貼上金鑰。")
    return key


def _need(import_fn, provider: str):
    try:
        return import_fn()
    except ImportError:
        pip = PROVIDERS[provider]["pip"]
        raise RuntimeError(f"尚未安裝 {pip}。請在 (.venv) 視窗執行：pip install {pip}")


# ---------- 呼叫模型 ----------
def ask_llm(provider: str, model: str, text: str, question: str, system: str = SYSTEM_PROMPT) -> str:
    """text＝資料與背景，question＝使用者的 prompt。回傳模型的文字回答。
    紀錄檔只記服務、模型、字數與耗時，不記 prompt 和資料內容。"""
    t0 = time.monotonic()
    try:
        answer = _call_llm(provider, model, text, question, system)
    except Exception:
        log.exception("AI 呼叫失敗｜%s｜%s｜輸入 %d 字｜%.1f 秒", provider, model, len(text) + len(question),
                      time.monotonic() - t0)
        raise
    log.info("AI 呼叫｜%s｜%s｜輸入 %d 字｜回答 %d 字｜%.1f 秒", provider, model, len(text) + len(question),
             len(answer), time.monotonic() - t0)
    return answer


def _call_llm(provider: str, model: str, text: str, question: str, system: str) -> str:
    model = (model or "").strip()
    if not model:
        raise ValueError("請先選擇或輸入模型 ID。")
    key = _require_key(provider)
    user_msg = f"{text}\n\n---\n【我的問題】\n{question}"

    if provider.startswith("ChatGPT"):
        openai = _need(lambda: __import__("openai"), provider)
        client = openai.OpenAI(api_key=key)
        r = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user_msg}])
        return r.choices[0].message.content or ""

    if provider.startswith("Claude"):
        anthropic = _need(lambda: __import__("anthropic"), provider)
        client = anthropic.Anthropic(api_key=key)
        r = client.messages.create(model=model, max_tokens=8000, system=system,
                                   messages=[{"role": "user", "content": user_msg}])
        return "".join(b.text for b in r.content if getattr(b, "type", "") == "text")

    genai, types = _need(lambda: (__import__("google.genai", fromlist=["genai"]),
                                  __import__("google.genai.types", fromlist=["types"])), provider)
    client = genai.Client(api_key=key)
    r = client.models.generate_content(
        model=model, contents=user_msg, config=types.GenerateContentConfig(system_instruction=system))
    return r.text or ""


def list_models(provider: str) -> list[str]:
    """向該服務查詢你的 API Key 實際可用的模型（只保留文字對話模型）。"""
    key = _require_key(provider)
    skip = ("image", "audio", "realtime", "transcribe", "tts", "embedding", "live", "moderation",
            "sora", "robotics", "omni", "imagen", "veo", "lyria", "whisper")
    if provider.startswith("ChatGPT"):
        openai = _need(lambda: __import__("openai"), provider)
        ids = [m.id for m in openai.OpenAI(api_key=key).models.list()]
        ids = [i for i in ids if i.startswith("gpt-") and not any(x in i for x in skip)]
    elif provider.startswith("Claude"):
        anthropic = _need(lambda: __import__("anthropic"), provider)
        ids = [m.id for m in anthropic.Anthropic(api_key=key).models.list(limit=100)]
    else:
        genai = _need(lambda: __import__("google.genai", fromlist=["genai"]), provider)
        ids = []
        for m in genai.Client(api_key=key).models.list():
            actions = getattr(m, "supported_actions", None) or []
            name = (m.name or "").split("/", 1)[-1]
            if "generateContent" in actions and name.startswith("gemini") and not any(x in name for x in skip):
                ids.append(name)
    return sorted(set(ids), reverse=True)


# ---------- 錯誤說明 ----------
def explain_error(provider: str, e: Exception) -> str:
    msg = str(e)
    low = msg.lower()
    if isinstance(e, UnicodeEncodeError) or "'ascii' codec" in low:
        return ("API Key 含有中文或全形字元（最常見的是金鑰欄位還留著中文提示文字）。"
                "請檢查 .streamlit/secrets.toml 和 Windows 環境變數，內容只能是半形英數字與符號。")
    if any(k in low for k in ("insufficient_quota", "credit_balance", "credit balance is too low", "no credits")):
        return (f"{provider} 帳戶沒有可用額度。API 是另外儲值計費的，和 ChatGPT Plus／Claude Pro 之類的訂閱方案分開。"
                f"請到該服務的 Billing 頁面儲值，或在上方改選其他 AI 服務。\n原始錯誤：{msg[:300]}")
    if "resource_exhausted" in low or ("429" in low and "quota" in low):
        return (f"{provider} 的額度或請求頻率已達上限。請稍後再試、改用其他模型，或到 Google AI Studio 查看方案與額度。"
                f"\n原始錯誤：{msg[:300]}")
    if any(k in low for k in ("invalid_api_key", "incorrect api key", "api key not valid", "invalid x-api-key",
                              "authentication_error", "401")):
        return f"{provider} 的 API Key 無效、已過期或被撤銷，請重新建立並更新 secrets.toml。\n原始錯誤：{msg[:300]}"
    if "model_not_found" in low or ("404" in low and "model" in low) or "not_found_error" in low:
        return f"找不到這個模型 ID，或你的帳號沒有使用權限。請按「列出可用模型」挑選，或確認拼字。\n原始錯誤：{msg[:300]}"
    return msg

