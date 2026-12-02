"""Start the local web app. Optional private credential prompt."""
import argparse
import getpass
import os

import uvicorn

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="А4 · Локальный пилот")
    parser.add_argument("--gigachat", action="store_true", help="Запросить ключ авторизации, если он ещё не задан")
    args = parser.parse_args()
    if args.gigachat and not os.getenv("GIGACHAT_CREDENTIALS"):
        key = getpass.getpass("Ключ авторизации GigaChat (ввод скрыт): ").strip()
        if not key:
            parser.error("Нужен ключ авторизации")
        os.environ["GIGACHAT_CREDENTIALS"] = key
    uvicorn.run("app:app", host="127.0.0.1", port=8000, access_log=False)
