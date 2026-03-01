import os
import time
import json
from huggingface_hub import list_datasets, list_models
from datetime import datetime, timedelta

# 配置
# 实际上我们应该从 .env 读取，这里先做个简单的
Target_Keywords = ["finance", "dialogue", "reasoning", "cot", "stock", "crypto"]
Lookback_Days = 7

def scan_huggingface():
    print(f"[{datetime.now()}] Starting Hugging Face Scan...")
    
    # 1. 扫描热门数据集
    print("Scanning Datasets...")
    datasets = list_datasets(sort="likes", direction=-1, limit=50)
    found_datasets = []
    
    for ds in datasets:
        # 简单过滤：最近更新 + 关键词
        # 注意: list_datasets 返回的对象属性可能需要根据版本调整
        try:
            last_modified = ds.lastModified
            if last_modified:
                # 简化处理，只看关键词
                pass
            
            tags = ds.tags if ds.tags else []
            name = ds.id
            
            # 检查关键词
            if any(k in name.lower() for k in Target_Keywords) or \
               any(k in str(tags).lower() for k in Target_Keywords):
                found_datasets.append({
                    "id": name,
                    "likes": ds.likes,
                    "tags": tags,
                    "url": f"https://huggingface.co/datasets/{name}"
                })
        except Exception as e:
            continue

    # 2. 扫描热门模型 (GGUF)
    print("Scanning Models (GGUF)...")
    models = list_models(filter="gguf", sort="likes", direction=-1, limit=20)
    found_models = []
    
    for md in models:
        found_models.append({
            "id": md.id,
            "likes": md.likes,
            "url": f"https://huggingface.co/{md.id}"
        })

    # 3. 生成报告
    report = {
        "timestamp": str(datetime.now()),
        "datasets_found": len(found_datasets),
        "models_found": len(found_models),
        "top_datasets": found_datasets[:5],
        "top_models": found_models[:5]
    }
    
    # 4. 保存报告
    os.makedirs("reports", exist_ok=True)
    filename = f"reports/hf_scan_{datetime.now().strftime('%Y%m%d')}.json"
    with open(filename, "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
        
    print(f"Scan complete. Report saved to {filename}")
    
    # TODO: 这里可以加一步：如果发现了特别好的 (likes > 1000)，直接发飞书通知

if __name__ == "__main__":
    scan_huggingface()
