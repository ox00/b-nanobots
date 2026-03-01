import os
import requests
from dotenv import load_dotenv

# Load env
load_dotenv()

APP_ID = os.getenv("APP_ID")
APP_SECRET = os.getenv("APP_SECRET")

print(f"Testing Feishu Connection for App ID: {APP_ID}...")

url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
headers = {
    "Content-Type": "application/json; charset=utf-8"
}
payload = {
    "app_id": APP_ID,
    "app_secret": APP_SECRET
}

try:
    response = requests.post(url, headers=headers, json=payload)
    data = response.json()
    
    if data.get("code") == 0:
        print("✅ SUCCESS! Tenant Access Token acquired.")
        print(f"Token (truncated): {data['tenant_access_token'][:10]}...")
        print("Backend connection is healthy.")
    else:
        print("❌ FAILED.")
        print(f"Error Code: {data.get('code')}")
        print(f"Error Msg: {data.get('msg')}")

except Exception as e:
    print(f"❌ EXCEPTION: {e}")
