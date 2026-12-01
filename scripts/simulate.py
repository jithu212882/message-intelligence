from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx

BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1:3000")
DELAY_SECONDS = float(os.getenv("DELAY_SECONDS", "2.0"))


def run() -> None:
    dataset_path = Path(__file__).resolve().parent.parent / "data" / "test_messages.json"
    messages = json.loads(dataset_path.read_text(encoding="utf-8"))
    total = len(messages)
    print(f"Simulating {total} incoming messages to {BASE_URL}/messages ...")

    for idx, item in enumerate(messages, start=1):
        try:
            resp = httpx.post(
                f"{BASE_URL}/messages",
                json={
                    "name": item["name"],
                    "email": item["email"],
                    "message": item["message"],
                },
                timeout=10.0,
            )
            data = resp.json()
            print(f"[{idx}/{total}] Sent id={data.get('id')} ({item['name']}) status={resp.status_code}")
        except Exception as exc:
            print(f"[{idx}/{total}] Failed for {item['name']}: {exc}")

        if idx < total and DELAY_SECONDS > 0:
            time.sleep(DELAY_SECONDS)

    print("Simulation complete.")


if __name__ == "__main__":
    run()
