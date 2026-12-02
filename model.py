"""Server-side adapter. The model may suggest only an action."""
import json
import os
import ssl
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
    try:
        context = ssl.create_default_context()
        if path := os.getenv("GIGACHAT_CA_FILE"):
            context.load_verify_locations(cafile=path)
        opener = request.build_opener(NoRedirect(), request.HTTPSHandler(context=context))
        req = request.Request(url, data=payload, headers={"Accept": "application/json", **headers})
        with opener.open(req, timeout=30) as reply:
            return json.load(reply)
    except error.HTTPError as exc:
        raise ModelFailure(f"GigaChat HTTP {exc.code}. Проверьте доступ, модель и scope.") from exc
    except (OSError, ValueError) as exc:
        raise ModelFailure("Нет корректного ответа GigaChat. Проверьте сеть и доверенные сертификаты.") from exc


def token():
    global _cached
    key = os.getenv("GIGACHAT_CREDENTIALS", "").strip()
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
        expiry = float(result["expires_at"])
        if expiry > 10**11:
            expiry /= 1000
        _cached = result["access_token"], expiry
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
        value = json.loads(result["choices"][0]["message"]["content"])
        if not isinstance(value, dict) or set(value) != {"action"} or value["action"] not in (
                "cheaper", "refresh", "recommend", "review"):
            raise ValueError("schema")
        return value["action"]
    except (KeyError, IndexError, AttributeError, ValueError, TypeError) as exc:
        raise ModelFailure("Ответ не прошёл проверку формата. Требуется ручное решение.") from exc
