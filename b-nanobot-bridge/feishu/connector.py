import requests
import json
import os
import time

class FeishuConnector:
    def __init__(self, app_id, app_secret):
        self.app_id = app_id
        self.app_secret = app_secret
        self.tenant_access_token = ""
        self.token_expire_time = 0

    def get_tenant_access_token(self):
        """获取飞书 Tenant Access Token"""
        if time.time() < self.token_expire_time:
            return self.tenant_access_token

        url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        headers = {"Content-Type": "application/json; charset=utf-8"}
        payload = {
            "app_id": self.app_id,
            "app_secret": self.app_secret
        }
        
        try:
            response = requests.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
            
            if data.get("code") == 0:
                self.tenant_access_token = data["tenant_access_token"]
                self.token_expire_time = time.time() + data["expire"] - 60  # 提前60秒过期
                return self.tenant_access_token
            else:
                print(f"[Error] Get Token Failed: {data}")
                return None
        except Exception as e:
            print(f"[Error] Connection Failed: {e}")
            return None

    def send_text(self, receive_id, content, receive_id_type="chat_id"):
        """发送文本消息"""
        token = self.get_tenant_access_token()
        if not token:
            return

        url = f"https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type={receive_id_type}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8"
        }
        payload = {
            "receive_id": receive_id,
            "msg_type": "text",
            "content": json.dumps({"text": content})
        }

        try:
            response = requests.post(url, headers=headers, json=payload)
            # print(response.json()) # Debug
            return response.json()
        except Exception as e:
            print(f"[Error] Send Message Failed: {e}")
            return None

# Usage Example:
# bot = FeishuConnector("cli_xxx", "xxx")
# bot.send_text("oc_xxx", "Hello from B-nanobot!")
