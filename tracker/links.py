"""Связь с Nova AI — через её локальный сервер моделей Ollama (127.0.0.1:11434), без интернета."""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.request

# ------------------------------------------------------------------ Nova AI (Ollama)

OLLAMA = "http://127.0.0.1:11434"
PREFERRED_TEXT = ["qwen3.5:9b", "gpt-oss:20b", "qwen3.6:35b"]
PREFERRED_VISION = ["qwen3.5:9b", "qwen3.6:35b"]


class NovaError(Exception):
    pass


def _post(path: str, payload: dict, timeout: int = 600) -> dict:
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.URLError as e:
        raise NovaError("Nova AI is not responding. Start Nova AI (Ollama) and try again.") from e


def nova_models() -> list[dict]:
    try:
        with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=4) as r:
            return json.loads(r.read().decode("utf-8")).get("models", [])
    except (urllib.error.URLError, TimeoutError, OSError):
        return []


def pick_model(models: list[dict], vision: bool = False, wanted: str = "") -> str:
    names = [m["name"] for m in models]
    if wanted and wanted in names:
        return wanted
    for n in (PREFERRED_VISION if vision else PREFERRED_TEXT):
        if n in names:
            return n
    if vision:
        for m in models:
            if "vision" in m.get("capabilities", []):
                return m["name"]
        return ""
    return names[0] if names else ""


def nova_chat(model: str, system: str, user: str, images: list[bytes] | None = None,
              json_mode: bool = False) -> str:
    msg = {"role": "user", "content": user}
    if images:
        msg["images"] = [base64.b64encode(b).decode() for b in images]
    payload = {"model": model, "stream": False, "messages": [{"role": "system", "content": system}, msg],
               "options": {"temperature": 0.1, "num_ctx": 16384}, "think": False}
    if json_mode:
        payload["format"] = "json"
    res = _post("/api/chat", payload)
    text = (res.get("message") or {}).get("content", "")
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


VISION_PROMPT = """Ты извлекаешь данные из скриншота. Верни ТОЛЬКО JSON без пояснений.
Если это таблица сделок с ценными бумагами (декларация), верни:
{"kind":"bonds","filer":"имя владельца если видно иначе пусто","rows":[{"row_no":"","owner":"","asset":"полное название как в документе","tx_type":"purchase|sale|sale (partial)|exchange","tx_date":"ГГГГ-ММ-ДД","notified":"Yes|No|","amount_text":"$100,001 - $250,000"}]}
Если это покупка/перевод криптовалюты, верни:
{"kind":"crypto","network":"Ethereum/BNB/Base/... или пусто","tx_hash":"0x... или пусто","addresses":["0x..."],"token":"символ","token_contract":"0x... или пусто","amount":число или null,"usd":число или null,"datetime":"ГГГГ-ММ-ДД ЧЧ:ММ:СС или пусто","timezone":"как указано или пусто"}
Ничего не придумывай: если поля не видно — пустая строка или null. Хеши и адреса переписывай посимвольно."""


def nova_read_image(model: str, image: bytes) -> dict:
    text = nova_chat(model, VISION_PROMPT, "Extract the data from this screenshot.", [image], json_mode=True)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            return json.loads(m.group(0))
        raise NovaError("Nova AI returned a reply that is not JSON")


ANALYST_SYSTEM = (
    "You are an analyst. You get a table of trades (bonds from public disclosures or token transfers). "
    "Answer in English, briefly and to the point, using ONLY the data in the table. "
    "Amounts in disclosures are ranges — never invent exact figures. Do not give investment advice.")


def nova_analyze(model: str, question: str, table_text: str) -> str:
    return nova_chat(model, ANALYST_SYSTEM, f"Data:\n{table_text}\n\nQuestion: {question}")
