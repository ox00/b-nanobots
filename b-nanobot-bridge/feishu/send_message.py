import requests
import json
import os
from dotenv import load_dotenv

# Load env
load_dotenv()
APP_ID = os.getenv("APP_ID")
APP_SECRET = os.getenv("APP_SECRET")
CHAT_ID = os.getenv("FEISHU_CHAT_ID")

def get_tenant_access_token():
    url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    headers = {"Content-Type": "application/json; charset=utf-8"}
    payload = {
        "app_id": APP_ID,
        "app_secret": APP_SECRET
    }
    response = requests.post(url, headers=headers, json=payload)
    if response.status_code == 200:
        return response.json().get("tenant_access_token")
    else:
        print(f"Error getting token: {response.text}")
        return None

def send_message(token, chat_id, text):
    url = "https://open.feishu.cn/open-apis/im/v1/messages"
    params = {"receive_id_type": "chat_id"}
    headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json; charset=utf-8"
    }
    payload = {
        "receive_id": chat_id,
        "msg_type": "text",
        "content": json.dumps({"text": text})
    }
    response = requests.post(url, params=params, headers=headers, json=payload)
    return response.json()

if __name__ == "__main__":
    print(f"Getting token for App ID: {APP_ID}...")
    token = get_tenant_access_token()
    if token:
        print(f"Token acquired. Sending message to Chat ID: {CHAT_ID}...")
        # Use single line for string to avoid syntax error in Python
        msg = "🚀 [System Online] B-nanobot Scout is ready to serve! 报告船长，飞书通讯链路已打通！"
        resp = send_message(token, CHAT_ID, msg)
        print(f"Response: {resp}")
    else:
        print("Failed to get token.")
