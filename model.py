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


def post(url, payload, headers):
    stage = "OAuth" if "/oauth" in url else "Генерация"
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
        hints = {400:"Проверьте scope проекта и параметры запроса.",
                 401:"Проверьте ключ авторизации и scope проекта.",
                 402:"Проверьте баланс проекта.", 403:"У проекта нет доступа к операции.",
                 404:"Проверьте имя доступной модели в GIGACHAT_MODEL.",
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
        result = post("https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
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


def propose(facts, model):
    system = ('Ты агент покупателя. Верни только JSON с единственным полем action. '
              'Значения: recommend, если КП соответствует заявке; cheaper, если превышен бюджет '
              'и возможен один пересмотр доставки; refresh, если КП просрочено и возможно обновление; '
              'review, если запаса недостаточно, условия не подходят или нужен человек. '
              'Сначала проверь наличие, затем актуальность, затем полную стоимость.')
    try:
        body = {"model": model, "messages": [{"role": "system", "content": system},
                {"role": "user", "content": json.dumps(facts, ensure_ascii=False)}],
                "temperature": 0.1, "max_tokens": 64}
        result = post("https://api.giga.chat/v1/chat/completions",
                      json.dumps(body, ensure_ascii=False).encode(),
                      {"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
        content = result["choices"][0]["message"]["content"].strip()
        fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL | re.I)
        value = json.loads(fence.group(1) if fence else content)
        if not isinstance(value, dict) or set(value) != {"action"} or value["action"] not in (
                "cheaper", "refresh", "recommend", "review"):
            raise ValueError("schema")
        return value["action"]
    except (KeyError, IndexError, AttributeError, ValueError, TypeError) as exc:
        raise ModelFailure("Ответ не прошёл проверку формата. Требуется ручное решение.") from exc
