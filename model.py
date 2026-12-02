"""Server-side adapter. The model may suggest only an action."""
import json
import os
import socket
import re
import ssl
from pathlib import Path
import time
import uuid
from urllib import error, parse, request
from threading import Lock


class ModelFailure(Exception):
    pass


_lock = Lock()
_cached = ("", 0.0)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class NotFound(ModelFailure):
    pass


def request_json(url, payload, headers):
    stage = "OAuth" if "/oauth" in url else ("Список моделей" if payload is None else "Генерация")
    host = parse.urlsplit(url).netloc
    context = ssl.create_default_context()
    try:
        context.load_verify_locations(cafile=str(Path(__file__).with_name("gigachat-root.pem")))
        if path := os.getenv("GIGACHAT_CA_FILE"):
            context.load_verify_locations(cafile=path)
    except (OSError, ValueError) as exc:
        raise ModelFailure(f"{stage} · CA_FILE. Проверьте путь и PEM-формат файла сертификатов.") from exc
    opener = request.build_opener(NoRedirect(), request.HTTPSHandler(context=context))
    req = request.Request(url, data=payload, headers={"Accept": "application/json", **headers})
    try:
        with opener.open(req, timeout=30) as reply:
            return json.load(reply)
    except error.HTTPError as exc:
        if exc.code == 404:
            raise NotFound(f"{stage} · HTTP 404 · {url}") from exc
        hints = {400:"Проверьте scope проекта и параметры запроса.",
                 401:"Проверьте ключ авторизации и scope проекта.",
                 402:"Проверьте баланс проекта.", 403:"У проекта нет доступа к операции.",
                 422:"Проверьте модель и формат запроса.", 429:"Достигнут лимит. Повторите позже."}
        raise ModelFailure(f"{stage} · HTTP {exc.code} · {host}. {hints.get(exc.code,'Проверьте доступность сервиса.')}") from exc
    except (OSError, error.URLError) as exc:
        cause = getattr(exc, "reason", exc)
        if isinstance(cause, ssl.SSLCertVerificationError):
            hint = f"TLS · {cause.verify_message}. Проверьте дату компьютера. Для корпоративного прокси укажите его CA в GIGACHAT_CA_FILE."
        elif isinstance(cause, socket.gaierror):
            hint = "DNS. Проверьте разрешение имени сервера и настройки сети."
        elif isinstance(cause, TimeoutError):
            hint = "TIMEOUT. Проверьте доступ к этому хосту и порту."
        else:
            hint = f"NETWORK ({type(cause).__name__}). Проверьте прокси и разрешение исходящего соединения."
        raise ModelFailure(f"{stage} · {host} · {hint}") from exc
    except ValueError as exc:
        raise ModelFailure(f"{stage} · {host} · Ответ сервера не в формате JSON. Проверьте прокси.") from exc


def token():
    global _cached
    key = os.getenv("GIGACHAT_CREDENTIALS", "").strip()
    key = re.sub(r"^Basic\s+", "", key, flags=re.I).strip()
    if not key:
        raise ModelFailure("Для GigaChat задайте GIGACHAT_CREDENTIALS перед запуском.")
    with _lock:
        if _cached[1] > time.time() + 60:
            return _cached[0]
        scope = os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
        result = request_json("https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
                      parse.urlencode({"scope": scope}).encode(),
                      {"Authorization": "Basic " + key, "RqUID": str(uuid.uuid4()),
                       "Content-Type": "application/x-www-form-urlencoded"})
        try:
            access = result["access_token"]
            expiry = float(result["expires_at"])
            if not isinstance(access, str) or not access:
                raise ValueError("token")
        except (ValueError, KeyError, TypeError) as exc:
            raise ModelFailure("OAuth · Некорректный формат ответа с токеном.") from exc
        if expiry > 10**11:
            expiry /= 1000
        _cached = access, expiry
        return _cached[0]


def generate(facts, model, base, access):
    system = ('Ты агент покупателя. Верни только JSON с единственным полем action. '
              'Значения: recommend, если КП соответствует заявке; cheaper, если превышен бюджет '
              'и возможен один пересмотр доставки; refresh, если КП просрочено и возможно обновление; '
              'review, если запаса недостаточно, условия не подходят или нужен человек. '
              'Сначала проверь наличие, затем актуальность, затем полную стоимость.')
    value = json_completion(facts, system, model, base, access, 64)
    try:
        if not isinstance(value, dict) or set(value) != {"action"} or value["action"] not in (
                "cheaper", "refresh", "recommend", "review"):
            raise ValueError("schema")
        return value["action"]
    except (KeyError, IndexError, AttributeError, ValueError, TypeError) as exc:
        raise ModelFailure("Ответ не прошёл проверку формата. Требуется ручное решение.") from exc

def json_completion(facts, system, model, base, access, max_tokens):
    try:
        body = {"model": model, "messages": [{"role": "system", "content": system},
                {"role": "user", "content": json.dumps(facts, ensure_ascii=False)}],
                "temperature": 0.1, "max_tokens": max_tokens}
        result = request_json(base + "/chat/completions",
                      json.dumps(body, ensure_ascii=False).encode(),
                      {"Authorization": "Bearer " + access, "Content-Type": "application/json"})
        content = result["choices"][0]["message"]["content"].strip()
        fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL | re.I)
        value = json.loads(fence.group(1) if fence else content)
        return value
    except (KeyError, IndexError, AttributeError, ValueError, TypeError) as exc:
        raise ModelFailure("Ответ модели не прошёл проверку формата JSON.") from exc


# Only official GigaChat hosts receive the bearer token. Older projects can use the legacy host.
API_BASES = ("https://api.giga.chat/v1", "https://gigachat.devices.sberbank.ru/api/v1")


def chat_models(catalog):
    if not isinstance(catalog, dict) or not isinstance(catalog.get("data"), list):
        raise ModelFailure("Список моделей · Сервер вернул неизвестный формат каталога.")
    names = []
    for item in catalog["data"]:
        if not isinstance(item, dict):
            continue
        name = item.get("id")
        if not isinstance(name, str) or not name.strip():
            continue
        if item.get("type") == "chat" or (not item.get("type") and name.lower().startswith("gigachat")):
            if name not in names:
                names.append(name)
    return names


def with_available_model(invoke):
    """Return a validated action and the exact model ID used for this generation."""
    access = token()
    override = os.getenv("GIGACHAT_MODEL", "").strip()
    failures = []
    for base in API_BASES:
        try:
            catalog = request_json(base + "/models", None, {"Authorization": "Bearer " + access})
        except NotFound as exc:
            failures.append(str(exc))
            continue
        names = chat_models(catalog)
        if not names:
            raise ModelFailure("В каталоге этого проекта нет чат-моделей. Проверьте доступ к генерации в кабинете GigaChat.")
        if override and override not in names:
            raise ModelFailure(f"Заданная вручную модель {override} отсутствует в каталоге. "
                               f"Уберите GIGACHAT_MODEL для автовыбора. Доступны: {', '.join(names)}.")
        # Prefer the base tier when available. Preserve provider order for other IDs.
        candidates = [override] if override else sorted(names, key=lambda n: {"GigaChat-2":0, "GigaChat":1}.get(n,2))
        for name in candidates:
            try:
                return invoke(name, base, access), name
            except NotFound as exc:
                failures.append(f"{exc} · модель {name}")
    raise ModelFailure("API вернул HTTP 404. " + " | ".join(failures))


def propose(facts):
    return with_available_model(lambda name, base, access: generate(facts, name, base, access))
