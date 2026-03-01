import os
import requests
import json
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

APP_ID = os.getenv("APP_ID")
APP_SECRET = os.getenv("APP_SECRET")

def get_tenant_access_token():
    url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    headers = {"Content-Type": "application/json; charset=utf-8"}
    payload = {
        "app_id": APP_ID,
        "app_secret": APP_SECRET
    }
    response = requests.post(url, headers=headers, data=json.dumps(payload))
    if response.status_code == 200:
        return response.json().get("tenant_access_token")
    else:
        print(f"Error getting token: {response.text}")
        return None

def list_chats(token):
    url = "https://open.feishu.cn/open-apis/im/v1/chats"
    headers = {
        "Authorization": f"Bearer {token}"
    }
    # Pagination might be needed if many chats, but for now just get first page
    response = requests.get(url, headers=headers)
    
    if response.status_code == 200:
        data = response.json()
        if data["code"] == 0:
            items = data["data"]["items"]
            print(f"Found {len(items)} chats:")
            for item in items:
                print(f"- Name: {item['name']}, ID: {item['chat_id']}")
            return items
        else:
            print(f"API Error: {data['msg']}")
    else:
        print(f"HTTP Error: {response.text}")
    return []

if __name__ == "__main__":
    if not APP_ID or not APP_SECRET:
        print("Please set APP_ID and APP_SECRET in .env file")
        exit(1)
        
    print("Getting access token...")
    token = get_tenant_access_token()
    
    if token:
        print("Listing chats...")
        list_chats(token)
