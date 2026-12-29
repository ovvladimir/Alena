import uuid
import urllib3
import requests
from key import GIGACHAT_AUTH_KEY

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

OAUTH_URL = "".join(["https://", "ngw.devices.", "sberbank.ru:9443", "/api/v2/oauth"])
MODELS_URL = "".join(["https://", "api.giga.", "chat", "/v1/models"])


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

    models_res = requests.get(
        MODELS_URL,
        headers={"Authorization": f"Bearer {token}"},
        verify=False,
        timeout=(4, 5),
    )
    models_res.raise_for_status()

    for model in models_res.json().get("data", []):
        print(model.get("id"))


if __name__ == "__main__":
    get_available_models()
