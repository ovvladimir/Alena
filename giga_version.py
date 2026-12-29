import uuid
import urllib3
import requests
from key import GIGACHAT_AUTH_KEY

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

OAUTH_URL = "".join(["https://", "ngw.devices.", "sberbank.ru:9443", "/api/v2/oauth"])
BASE_URL = "".join(["https://", "api.giga.", "chat", "/v1"])


def get_available_models():
    auth_res = requests.post(
        OAUTH_URL,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "RqUID": str(uuid.uuid4()),
            "Authorization": f"Basic {GIGACHAT_AUTH_KEY}",
        },
        data={"scope": "GIGACHAT_API_PERS"},
        verify=False,
        timeout=(5, 8),
    )
    auth_res.raise_for_status()
    token = auth_res.json()["access_token"]
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}

    models_res = requests.get(f"{BASE_URL}/models", headers=headers, verify=False, timeout=(4, 5))
    models_res.raise_for_status()

    print("Доступные модели:")
    for model in models_res.json().get("data", []):
        print("-", model.get("id"))

    print("\nОстаток токенов:")
    bal_res = requests.get(f"{BASE_URL}/balance", headers=headers, verify=False, timeout=(4, 5))
    if bal_res.ok:
        for item in bal_res.json().get("balance", []):
            print(f"- {item.get('usage')}: {item.get('value'):,}".replace(",", " "))
    else:
        print(f"Баланс недоступен (код {bal_res.status_code}): {bal_res.text[:200]}")


if __name__ == "__main__":
    get_available_models()
