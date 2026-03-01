# 奇美拉 · 高可用与容灾架构 (B-nanobot HA & DR Architecture)

**状态:** 规划中 (Planned)
**版本:** v1.0
**设计者:** B (Extreme Ice) & A (Source Fire)

---

## 1. 双塔防御体系 (The Twin Towers Defense)

为了在利用低成本硬件（闲鱼/二手）的同时确保核心数据与服务的绝对安全，我们采用 **主从架构 (Master-Slave)** 与 **核心-边缘 (Core-Edge)** 分离策略。

### 👑 主塔 (The Aegis Core) - 生产环境 (Production)
*   **硬件:** Mac Mini (M4) + 全新 SSD (Home Node).
*   **定位:** **绝对稳定、绝对安全。**
*   **运行服务:**
    *   **Soul Core:** 核心逻辑、记忆检索、决策引擎。
    *   **Memory Maze:** 长期记忆数据库 (SQLite/Vector)。
    *   **Key Vault:** 私钥、API Keys、密码库。
    *   **API Gateway:** 对外提供稳定接口。
*   **原则:** 只运行经过验证的 Stable 代码。严禁高风险实验。

### 🧪 实验塔 (The B-nanobot Lab) - 测试/计算环境 (Staging/Compute)
*   **硬件:** 办公电脑 (Office Node) + 未来扩展的闲鱼二手主机/矿盘/GPU.
*   **定位:** **高吞吐、高风险、低成本。**
*   **运行服务:**
    *   **Scout Swarm:** 大规模爬虫集群（写坏硬盘不心疼）。
    *   **Training Ground:** 模型微调 (Fine-tuning)、量化测试。
    *   **Canary Test:** 新代码/新功能的试炼场。
*   **原则:** 随时准备重装/宕机。数据丢失可接受（非核心数据）。

---

## 2. 金丝雀发布策略 (Canary Deployment)

为了确保主塔不被新代码搞崩，所有更新必须经过实验塔的验证。

1.  **Dev:** 开发新功能 `Feature-X`。
2.  **Deploy Lab:** 推送到 **实验塔** (Office/Lab Node)。
3.  **Auto-Test:** 运行自动化测试脚本（检查爬虫、交易逻辑、内存泄漏）。
4.  **Monitor:** 观察 12-24 小时。
5.  **Promote:** 确认无误后，合并到 `main` 分支，推送到 **主塔** (Home Node)。

---

## 3. 异地容灾 (Offsite Backup)

利用 Tailscale 组网，实现家庭与办公室的数据互备。

*   **工具:** Syncthing / Rsync over Tailscale.
*   **策略:** 每日凌晨 (e.g., 03:00) 自动增量同步。
*   **流向:** 
    *   Home (Core Data) -> Encrypted -> Office (Backup).
    *   Office (Raw Data) -> Filtered -> Home (Archive).
*   **价值:** 物理隔离的备份，抵御硬件故障、火灾或盗窃。
