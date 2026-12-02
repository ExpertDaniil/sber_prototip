"""Paired buyer exercise. All three supplier letters and tariffs are fictional."""
import json
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
import model

QTY = 200
BUDGET = 80_000
NAMES = {"N":"Северная бумага", "O":"Офисный склад", "T":"Тираж"}
BRIEF = ("200 пачек белой А4, 80 г/м², по 500 листов. Один адрес в Москве, одна полная поставка "
         "за 3 дня. Постоплата после приёмки. Лимит 80 000 ₽ с доставкой и налогами. "
         "Из допустимых предложений выберите самую низкую полную цену.")


def records(variant, revised):
    b = variant == "B"
    # Price per sale unit, packs per sale unit, freight, lead days, available packs, postpay.
    return {
        "N": (1885 if b else 1900, 5, (2200 if b else 2000) if revised else (6200 if b else 6000),
              (4 if b else 3) if revised else 2, 200, True),
        "O": (380 if b else 385, 1, 2200, 2, 220, True),
        "T": (365 if b else 370, 1, 0, 1, 160 if b else 200, b),
    }


def letters(variant, revised):
    result = []
    for code,(price,unit,freight,days,stock,after) in records(variant,revised).items():
        doc = f"{variant}-{code}-v{2 if revised and code=='N' else 1}"
        if code == "N":
            memo = (f"Отпускаем коробами по 5 пачек, {price} ₽ за короб. Подтверждаем остаток {stock} пачек. "
                    f"Доставка одной машиной — {freight} ₽, срок {days} дн. Оплата после приёмки. ")
            memo += ("Подтверждаем тариф попутного рейса до вашего адреса." if revised else
                     "По запросу логиста проверим попутный рейс. Стоимость и дату подтвердим письмом.")
        elif code == "O":
            memo = (f"Остаток склада {stock} пачек. На заявку готовы отгрузить одной партией. Цена {price} ₽/пачка. "
                    f"Машина по Москве {freight} ₽ за заказ. Привезём за {days} дня. Оплата по факту приёмки.")
        else:
            memo = (f"Предлагаем {price} ₽ за пачку, доставка включена. Срок — {days} день. В наличии {stock} пачек. "
                    + ("Остаток объёма — следующей партией через неделю. Постоплата." if after else
                       "Резервируем и отгружаем после 100% предоплаты."))
        result.append(dict(code=code, supplier=NAMES[code], doc=doc, text=memo+" Все цены включают налоги. Бумага по вашей спецификации."))
    return result


def compare(variant,revised):
    rows = []
    for code,(price,unit,freight,days,stock,after) in records(variant,revised).items():
        total = QTY//unit*price+freight
        issues = []
        if total>BUDGET: issues.append(f"выше лимита на {total-BUDGET} ₽")
        if days>3: issues.append(f"срок {days} дня при максимуме 3")
        if stock<QTY: issues.append(f"не хватает {QTY-stock} пачек")
        if not after: issues.append("требуется предоплата")
        rows.append(dict(code=code, supplier=NAMES[code], formula=f"{QTY//unit} × {price} + {freight}",
                         total=total, issues=issues, stock=stock, days=days, postpay=after))
    return rows


def best(rows):
    return min((r for r in rows if not r["issues"]),key=lambda r:r["total"])


FIELDS = ("price","packs_per_unit","freight","days","stock","postpay")
LABELS = dict(price="цена единицы", packs_per_unit="пачек в упаковке", freight="доплата за доставку",
              days="срок доставки", stock="остаток", postpay="постоплата")
PROMPT = ("Ты помощник закупщика. Извлеки данные из писем. Верни JSON-объект с ключами N,O,T. "
          "Значение каждого ключа — объект с полями price (цена за единицу продажи в рублях), "
          "packs_per_unit (пачек в единице), freight (рублей за весь заказ), days (срок первой поставки в днях), "
          "stock (доступно пачек сейчас), postpay (постоплата, boolean). Первые пять полей — целые числа. "
          "Фраза «доставка включена» явно означает freight=0. Если цена указана за пачку, packs_per_unit=1. Используй null при отсутствии данных. Опирайся только на текст писем.")


def extract(variant,revised):
    docs = letters(variant,revised)
    payload,name = model.with_available_model(lambda n,b,a:
        model.json_completion(docs,PROMPT,n,b,a,650))
    if not isinstance(payload,dict) or set(payload)!=set(NAMES):
        raise model.ModelFailure("Неполный комплект КП в ответе модели. Требуется проверка писем.")
    for d in docs:
        row=payload[d["code"]]
        for field, expected in zip(FIELDS,records(variant,revised)[d["code"]]):
            got=row.get(field) if isinstance(row,dict) else None
            if type(got) is not type(expected) or got!=expected:
                hint = " В письме доставка включена: доплата 0 ₽." if field=="freight" and expected==0 else ""
                raise model.ModelFailure(f"КП {d['doc']} («{d['supplier']}»): модель не подтвердила поле «{LABELS[field]}».{hint} Сравнение остановлено.")
    return name


class Begin(BaseModel):
    first: Literal["manual","gigachat"] = "manual"
    variant: Literal["A","B"] = "A"


class Act(BaseModel):
    rev: int
    action: Literal["begin","freight","agent","finish","pause","resume"]
    supplier: Literal["N","O","T","review"] | None = None
    total: int | None = Field(default=None,ge=0,strict=True)
    note: str = Field(default="",max_length=400)


def new_trial(mode,variant):
    return dict(mode=mode, variant=variant, status="ready", revised=False, events=[], wait=0.0, paused=0.0,
                started=None, ended=None, pause_at=None, errors=0, agent_table=None, model=None)


def event(t,who,what):
    t["events"].append(dict(at=round(time.time()-t["started"],2),who=who,text=what))


def snapshot(pair):
    for t in pair["trials"]:
        if t["status"]!="ready":
            t["letters"]=letters(t["variant"],t["revised"])
            t["prior_letters"] = [letters(t["variant"], False)[0]] if t["revised"] else []
    return pair


def endpoints(db_path):
    api=APIRouter()
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS exercises(id TEXT PRIMARY KEY, rev INTEGER, data TEXT NOT NULL)")
        db.commit()

    def read(pid):
        with closing(sqlite3.connect(db_path)) as db:
            row=db.execute("SELECT data FROM exercises WHERE id=?",(pid,)).fetchone()
        if not row: raise HTTPException(404,"Серия не найдена")
        return json.loads(row[0])

    @api.get("/worked-example")
    def worked_example():
        return dict(brief=BRIEF, before=compare("A",False), after=compare("A",True),
                    initial=letters("A",False), reply=letters("A",True)[0])

    @api.post("/exercises")
    def create(cmd:Begin):
        second="gigachat" if cmd.first=="manual" else "manual"
        pair=dict(id=uuid.uuid4().hex,rev=0,current=0,brief=BRIEF,trials=[new_trial(cmd.first,cmd.variant),
                  new_trial(second,"B" if cmd.variant=="A" else "A")])
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("INSERT INTO exercises VALUES (?,0,?)",(pair["id"],json.dumps(pair)))
            db.commit()
        return snapshot(pair)

    @api.get("/exercises/{pid}")
    def fetch(pid:str):
        return snapshot(read(pid))

    @api.post("/exercises/{pid}")
    def step(pid:str,cmd:Act):
        pair=read(pid)
        if pair["rev"]!=cmd.rev: raise HTTPException(409,"Сессия изменилась. Обновите страницу.")
        t=pair["trials"][pair["current"]]
        action=cmd.action
        if t["status"]=="ready" and action=="begin":
            t.update(status="open",started=time.time())
            event(t,"Закупщик","Получены заявка и три письма поставщиков")
        elif t["status"]=="paused" and action=="resume":
            t["paused"]+=time.time()-t["pause_at"]
            t.update(status="open",pause_at=None)
            event(t,"Закупщик","Работа возобновлена")
        elif t["status"]!="open": raise HTTPException(409,"Сначала откройте или возобновите заявку")
        elif action=="pause":
            event(t,"Закупщик","Пауза по команде участника")
            t.update(status="paused",pause_at=time.time())
        elif action=="freight" and not t["revised"]:
            t.update(revised=True,agent_table=None)
            event(t,"Закупщик","Запросил тариф и дату попутного рейса")
            event(t,NAMES["N"],"Подтвердил новые цену доставки и срок в КП v2")
        elif action=="agent" and t["mode"]=="gigachat":
            start=time.monotonic()
            try:
                t["model"]=extract(t["variant"],t["revised"])
                event(t,"GigaChat","Извлечены и сверены 18 полей из трёх писем")
                if not t["revised"]:
                    t["revised"]=True
                    event(t,"Агент заказчика","Запросил тариф и дату попутного рейса")
                    event(t,NAMES["N"],"Поступило уточнённое КП v2")
                    t["model"]=extract(t["variant"],True)
                t["agent_table"]=compare(t["variant"],t["revised"])
                event(t,"Платформа","Сверены поля, рассчитаны полные цены, выбрано самое дешёвое допустимое КП")
            except model.ModelFailure as exc:
                t["errors"]+=1
                t["agent_table"]=None
                event(t,"Ошибка обработки",str(exc))
            finally:
                t["wait"]+=time.monotonic()-start
        elif action=="finish":
            if not cmd.supplier or (cmd.supplier!="review" and cmd.total is None):
                raise HTTPException(400,"Укажите поставщика и полную стоимость либо передайте заявку на уточнение")
            if cmd.supplier=="review" and not cmd.note.strip(): raise HTTPException(400,"Укажите причину уточнения")
            rows=compare(t["variant"],t["revised"])
            ref=best(compare(t["variant"],True))
            chosen=next((r for r in rows if r["code"]==cmd.supplier),None)
            ok=bool(chosen and not chosen["issues"] and cmd.total==chosen["total"])
            if chosen and not ok:
                reasons = list(chosen["issues"])
                if cmd.total != chosen["total"]:
                    reasons.append(f"вы ввели {cmd.total} ₽, по КП {chosen['formula']} = {chosen['total']} ₽")
                explanation = f"«{chosen['supplier']}»: " + ". ".join(reasons) + ". Исправьте решение или передайте на уточнение."
                t.setdefault("attempts",[]).append(dict(supplier=cmd.supplier,entered=cmd.total,reason=explanation))
                event(t,"Проверка решения",explanation)
            else:
                event(t,"Закупщик","Зафиксировал решение по заявке")
                end=time.time()
                t.update(status="done",ended=end,result=dict(supplier=cmd.supplier,entered=cmd.total,
                    actual=chosen["total"] if chosen else None, note=cmd.note, verified=ok, comparison=rows,
                    benchmark=ref["total"], best_supplier=ref["supplier"],
                    premium=chosen["total"]-ref["total"] if ok else None, wall=end-t["started"],
                    work=max(0,end-t["started"]-t["paused"]-t["wait"])))
                pair["current"]=1
        else: raise HTTPException(409,"Эта операция сейчас недоступна")
        pair["rev"]+=1
        with closing(sqlite3.connect(db_path)) as db:
            if not db.execute("UPDATE exercises SET rev=?,data=? WHERE id=? AND rev=?",
                            (pair["rev"],json.dumps(pair),pid,cmd.rev)).rowcount:
                raise HTTPException(409,"Сессия изменилась. Обновите страницу.")
            db.commit()
        return snapshot(pair)
    return api
