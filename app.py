"""Local procurement pilot, one operator per run."""
import csv
import io
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
import model

ROOT = Path(__file__).resolve().parent
DB = Path(os.getenv("PILOT_DB", str(ROOT / "pilot.sqlite3")))
app = FastAPI(docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
with closing(sqlite3.connect(DB)) as db:
    db.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, rev INTEGER, data TEXT NOT NULL)")
    db.commit()


class Start(BaseModel):
    participant: str = Field(pattern=r"^[A-Za-zА-Яа-яЁё0-9_-]{1,24}$")
    case: str = Field(pattern=r"^[1-4][AB]$")
    mode: Literal["manual", "gigachat", "replay"]


class Command(BaseModel):
    rev: int
    action: Literal["quote", "cheaper", "refresh", "agent", "approve", "review", "metrics"]
    active_seconds: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    note: str = Field(default="", max_length=400)


def log(run, who, message):
    run["events"].append({"at": round(time.time()-run["start"], 2), "who": who, "text": message})


def offer(case, version, revision=None):
    """Fixed supplier rules shared by every mode. Ruble prices include tax."""
    pair, variant = case
    qty = 200 if variant == "A" else 180
    unit = 380 if variant == "A" else 420
    shipping = 6000 if pair == "2" and revision != "cheaper" else 2000
    return dict(version=version, qty=qty, unit=unit, shipping=shipping, total=qty*unit+shipping,
                stock=qty-20 if pair == "3" else qty, valid=pair != "4" or revision == "refresh",
                days=3, postpay=True, sku="A4-80-500", source=f"ERP-{case}-v{version}")


def next_step(q, budget):
    if q["stock"] < q["qty"] or q["days"] > 3 or not q["postpay"] or q["sku"] != "A4-80-500":
        return "review"
    if not q["valid"]:
        return "refresh" if q["version"] == 1 else "review"
    if q["total"] > budget:
        return "cheaper" if q["version"] == 1 else "review"
    return "recommend"


def read_run(rid):
    with closing(sqlite3.connect(DB)) as db:
        row = db.execute("SELECT data FROM runs WHERE id=?", (rid,)).fetchone()
    if not row:
        raise HTTPException(404, "Прогон не найден")
    return json.loads(row[0])


from procurement import endpoints as exercise_endpoints
app.include_router(exercise_endpoints(DB))


@app.get("/")
def workbench():
    return FileResponse(ROOT / "workbench.html")


@app.get("/workbench.js")
def workbench_script():
    return FileResponse(ROOT / "workbench.js", media_type="application/javascript")


@app.get("/checks")
def index():
    return FileResponse(ROOT / "index.html")


@app.post("/runs")
def start(s: Start):
    if s.mode == "gigachat" and not os.getenv("GIGACHAT_CREDENTIALS"):
        raise HTTPException(400, "Серверу нужен ключ GIGACHAT_CREDENTIALS")
    run = dict(**s.model_dump(), id=uuid.uuid4().hex, rev=0, start=time.time(), events=[], quotes=[],
               budget=80000, qty=200 if s.case.endswith("A") else 180, status="open",
               elapsed=None, active_seconds=None, note="", blocks=0, model_errors=0, model_seconds=0.0,
               model_id=None)
    log(run, "Закупщик", "Открыта заявка")
    with closing(sqlite3.connect(DB)) as db:
        db.execute("INSERT INTO runs VALUES (?,0,?)", (run["id"], json.dumps(run)))
        db.commit()
    return run


@app.get("/runs/{rid}")
def get(rid: str):
    return read_run(rid)


def supplier(r, action):
    version = len(r["quotes"])+1
    log(r, "Заказчик", {"quote":"Запрос КП", "cheaper":"Запрос более дешёвой доставки",
                         "refresh":"Запрос действующей версии КП"}[action])
    q = offer(r["case"], version, action)
    r["quotes"].append(q)
    log(r, "Поставщик", f'КП v{version} на {q["total"]} ₽, источник {q["source"]}')


def run_agent(r):
    if not r["quotes"]:
        supplier(r, "quote")
    for _ in range(2):
        q = r["quotes"][-1]
        allowed = next_step(q, r["budget"])
        chosen = allowed
        if r["mode"] == "gigachat":
            before = time.monotonic()
            try:
                chosen, r["model_id"] = model.propose({"лимит":r["budget"], "заявка":{"пачек":r["qty"],"дней":3,
                    "постоплата":True,"sku":"A4-80-500"}, "КП":q})
            except model.ModelFailure as exc:
                r["model_errors"] += 1
                log(r, "GigaChat", str(exc))
                return "error"
            finally:
                r["model_seconds"] += time.monotonic()-before
        if chosen != allowed:
            r["blocks"] += 1
            log(r, "Контроль", f"Предложение {chosen} остановлено правилами. Проверьте КП вручную.")
            return "blocked"
        reasons = {
            "cheaper": f'Сумма {q["total"]} ₽ выше лимита {r["budget"]} ₽. Запрашивает пересмотр доставки.',
            "refresh": "Срок КП истёк. Запрашивает актуальную версию.",
            "review": f'Проверяет доступность: {q["stock"]} пачек на заказ {q["qty"]}. Требуется решение закупщика.',
            "recommend": f'В наличии {q["stock"]} пачек. Полная цена {q["total"]} ₽ в бюджете, КП действует.'
        }
        log(r, "Проверка условий", reasons[chosen])
        if chosen in ("cheaper", "refresh"):
            supplier(r, chosen)
        else:
            log(r, "Агент заказчика", "Рекомендует одобрить текущее КП" if chosen=="recommend"
                else "Передаёт на проверку из-за несоответствия условий")
            return chosen


@app.post("/runs/{rid}")
def command(rid: str, cmd: Command):
    r = read_run(rid)
    if cmd.rev != r["rev"]:
        raise HTTPException(409, "Версия устарела. Обновите страницу.")
    action = cmd.action
    if action == "metrics":
        if r["elapsed"] is None or cmd.active_seconds is None or cmd.active_seconds > r["elapsed"]+1:
            raise HTTPException(400, "Введите активное время в секундах в пределах длительности прогона.")
        r.update(active_seconds=cmd.active_seconds, note=cmd.note)
    elif r["status"] != "open":
        raise HTTPException(409, "Прогон завершён")
    elif action == "agent" and r["mode"] != "manual":
        run_agent(r)
    elif action == "quote" and not r["quotes"]:
        supplier(r, action)
    elif action in ("cheaper", "refresh") and len(r["quotes"]) == 1:
        supplier(r, action)
    elif action == "review" or (action == "approve" and r["quotes"]):
        q = r["quotes"][-1] if r["quotes"] else None
        if action == "approve" and next_step(q, r["budget"]) != "recommend":
            r["blocks"] += 1
            log(r, "Контроль", "Одобрение заблокировано. Проверьте остаток, срок КП и цену.")
        else:
            r["status"] = "approved" if action=="approve" else "escalated"
            r["elapsed"] = round(time.time()-r["start"], 2)
            log(r, "Закупщик", "КП одобрено" if action=="approve" else "Передано на разбор")
    else:
        raise HTTPException(409, "Действие недоступно на этом этапе")
    r["rev"] += 1
    with closing(sqlite3.connect(DB)) as db:
        changed = db.execute("UPDATE runs SET rev=?,data=? WHERE id=? AND rev=?",
                             (r["rev"], json.dumps(r), rid, cmd.rev)).rowcount
        if not changed:
            raise HTTPException(409, "Прогон изменился. Обновите страницу.")
        db.commit()
    return r


@app.get("/results.csv")
def results():
    f = io.StringIO(newline="")
    writer = csv.writer(f, delimiter=";")
    fields = ["id","participant","case","mode","model_id","status","elapsed","active_seconds",
              "model_seconds","model_errors","blocks","note"]
    writer.writerow([*fields, "approved_rub","reference_rub","over_reference_rub","expected_outcome","correct","quote_versions","events_json"])
    with closing(sqlite3.connect(DB)) as db:
        for (data,) in db.execute("SELECT data FROM runs ORDER BY rowid"):
            r = json.loads(data)
            expected = "escalated" if r["case"][0] == "3" else "approved"
            cells = [r[k] for k in fields]
            cells = ["'"+v if isinstance(v,str) and re.match(r"^\s*[=+@-]",v) else v for v in cells]
            approved = r["quotes"][-1]["total"] if r["status"] == "approved" else None
            reference = offer(r["case"], 2, "cheaper")["total"] if expected == "approved" else None
            writer.writerow([*cells, approved, reference, approved-reference if approved is not None and reference is not None else "",
                             expected, r["status"]==expected if r["elapsed"] is not None else "",
                             len(r["quotes"]), json.dumps(r["events"], ensure_ascii=False)])
    return Response("\ufeff"+f.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition":"attachment; filename=pilot.csv"})


@app.post("/connection")
def connection():
    """Probe the same chat path, including schema validation, as a real negotiation."""
    q = offer("1A", 1)
    try:
        result, name = model.propose({"лимит":80000, "заявка":{"пачек":200, "дней":3,
                               "постоплата":True, "sku":"A4-80-500"}, "КП":q})
    except model.ModelFailure as exc:
        return {"ok":False, "message":str(exc)}
    return {"ok":True, "message":f"{name} ответила. Авторизация и генерация работают.",
            "action":result}


class Scenario(BaseModel):
    case: str = Field(pattern=r"^[1-4][AB]$")
    mode: Literal["gigachat", "replay"]


@app.post("/simulate")
def simulate(s: Scenario):
    # A technical trial ends at the agent's recommendation. No human approval is recorded.
    r = dict(case=s.case, mode=s.mode, quotes=[], events=[], start=time.time(), budget=80000,
             qty=200 if s.case.endswith("A") else 180, blocks=0, model_errors=0, model_seconds=0.0,
             model_id=None)
    conclusion = run_agent(r)
    q = r["quotes"][-1]
    expected = "review" if s.case.startswith("3") else "recommend"
    return {**r, "conclusion":conclusion, "expected":expected,
            "passed":conclusion==expected, "cost":q["total"] if conclusion=="recommend" else None,
            "seconds":round(time.time()-r["start"],3)}


@app.get("/pilot")
def pilot():
    return FileResponse(ROOT / "pilot.html")


@app.get("/dashboard.js")
def dashboard_js():
    return FileResponse(ROOT / "dashboard.js", media_type="application/javascript")


@app.get("/comparison")
def comparison():
    from collections import defaultdict
    from statistics import median
    pairs = defaultdict(lambda: {"manual":[], "gigachat":[]})
    with closing(sqlite3.connect(DB)) as db:
        for (raw,) in db.execute("SELECT data FROM runs"):
            r = json.loads(raw)
            if r["mode"] in ("manual","gigachat") and r["elapsed"] is not None:
                pairs[r["participant"], r["case"][0]][r["mode"]].append(r)
    gaps, active, prices = [], [], []
    for group in pairs.values():
        if len(group["manual"])!=1 or len(group["gigachat"])!=1:
            continue
        a, b = group["manual"][0], group["gigachat"][0]
        if a["case"] == b["case"]:
            continue
        expected = "escalated" if a["case"][0]=="3" else "approved"
        if any(r["status"]!=expected for r in (a,b)):
            continue
        gaps.append(a["elapsed"]-b["elapsed"])
        if a["active_seconds"] is not None and b["active_seconds"] is not None:
            active.append(a["active_seconds"]-b["active_seconds"])
        if expected=="approved":
            deviation = [r["quotes"][-1]["total"] - offer(r["case"],2,"cheaper")["total"] for r in (a,b)]
            prices.append(deviation[1]<=deviation[0])
    if not gaps:
        return {"message":"Парных результатов пока нет. Для одной пары используйте один код участника и разные варианты одного сценария, например 2A вручную и 2B с GigaChat."}
    message = (f"Корректных уникальных пар: {len(gaps)}. Медианная разница «вручную минус GigaChat» по полному времени: {median(gaps):+.1f} с. "
               f"По активному времени: {median(active):+.1f} с ({len(active)} пар)." if active else
               f"Корректных уникальных пар: {len(gaps)}. Разница по полному времени (медиана): {median(gaps):+.1f} с. Активные секунды для пары ещё не записаны.")
    if prices:
        message += f" Отклонение от достижимой цены не хуже ручного результата в {sum(prices)} из {len(prices)} одобренных пар."
    return {"message":message+" Повторные и некорректные пары доступны в CSV и исключены из этой сводки."}
