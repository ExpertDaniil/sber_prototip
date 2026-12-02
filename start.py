"""Start the local web app. Optional private credential prompt."""
import argparse
import base64
import getpass
import os

import uvicorn

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="А4 · Локальный пилот")
    parser.add_argument("--gigachat", action="store_true", help="Запросить ключ авторизации, если он ещё не задан")
    parser.add_argument("--client-id", help="Client ID из кабинета. Client Secret будет запрошен скрыто")
    parser.add_argument("--scope", choices=["GIGACHAT_API_PERS","GIGACHAT_API_B2B","GIGACHAT_API_CORP"])
    parser.add_argument("--doctor", action="store_true", help="Проверить авторизацию и генерацию, затем выйти")
    args = parser.parse_args()
    if args.scope:
        os.environ["GIGACHAT_SCOPE"] = args.scope
    if args.client_id:
        secret = getpass.getpass("Client Secret (ввод скрыт): ").strip()
        if not secret:
            parser.error("Нужен Client Secret")
        os.environ["GIGACHAT_CREDENTIALS"] = base64.b64encode(
            f"{args.client_id}:{secret}".encode()).decode("ascii")
    if (args.gigachat or args.doctor) and not os.getenv("GIGACHAT_CREDENTIALS"):
        key = getpass.getpass("Ключ авторизации GigaChat (ввод скрыт): ").strip()
        if not key:
            parser.error("Нужен ключ авторизации")
        os.environ["GIGACHAT_CREDENTIALS"] = key
    if args.doctor:
        import model
        try:
            choice = model.propose({"лимит":80000, "заявка":{"пачек":200, "дней":3, "постоплата":True,
                                    "sku":"A4-80-500"}, "КП":{"stock":200, "qty":200, "valid":True,
                                    "days":3, "postpay":True, "sku":"A4-80-500","total":78000,"version":1}},
                                   os.getenv("GIGACHAT_MODEL", "GigaChat"))
        except model.ModelFailure as exc:
            print(exc)
            raise SystemExit(1)
        print(f"OAuth и генерация работают. Ответ модели: {choice}")
        raise SystemExit(0)
    uvicorn.run("app:app", host="127.0.0.1", port=8000, access_log=False)
