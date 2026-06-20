# WB-Lovart 全自动生图 — 架构文档

> **版本: v1.0.0** | 核心脚本: `wb_lovart.py` | 异步 CDP + 三重积分防护
> **更新日期: 2026-06-15**

---

## 与 Lovart 项目的区别

| 项目 | Lovart | **WB-Lovart** |
|:----|:------|:-------------|
| **源图目录** | `D:\Semems\2印花\ai\` | `D:\Semems\2印花\ai\WB\` |
| **输出目录** | `D:\Semems\2印花\ai\Lovart\raw\` | `D:\Semems\2印花\ai\WB\Lovart\` |
| **归档目录** | `D:\Semems\2印花\ai\归档\` | `D:\Semems\2印花\ai\WB\归档\` |
| **Track 文件** | `ai\.lovart_track.json` | `ai\WB\.lovart_track.json` |
| **Output Track** | `ai\.lovart_output_track.json` | `ai\WB\.lovart_output_track.json` |
| **下载方式** | 统一下载（攒批后一起下） | **即时下载**（每张生成完立刻下） |
| **文件名** | `YYMMDD_序号.png` | **原名保存**（`temu_001.png`） |
| **项目位置** | `E:\Hermes\项目\Lovart\` | `E:\Hermes\项目\WB-Lovart\` |

## 设计思想

### 状态驱动，而非点击驱动
每个操作前必先验证 DOM 状态，不盲点。例如上传前必须确认面板已打开、无残留图。

### 异步线性流程
每张图严格串行处理，不上并发。使用 Playwright Async API + `asyncio.run()`。

```
归档源图→上传→验证cost==3→设质量参数→发prompt→等积分减3→立即下载（原名）→下一张
全部完成或积分<3 → 等待充值
```

### 三重积分防护（核心安全机制）
1. **上传前**: `aensure_no_generating()` — 确保页面没有正在生成的任务（每3秒查积分，积分30秒不动=假状态→刷新）
2. **上传后**: `acheck_cost_after_upload()` — submit 按钮的 cost 必须 == 3
3. **生成后**: `pre - cur == 3` — 积分减少必须精确等于3，不是3就 `sys.exit(1)`

---

## 版本历史

### v1.0.0（2026-06-15）— 初始版本：WB目录 + 原名保存

**与 Lovart 项目代码分离的独立版本。** 不修改任何 Lovart 原脚本。

**核心改动：**
1. **新数据目录** — 源图 `WB\`，输出 `WB\Lovart\`，归档 `WB\归档\`
2. **原名保存** — 生成后立即下载，用源图原名（如 `temu_001.jpg` → `temu_001.png`）
3. **即时下载** — 每张图生成后立即调用 `adownload_one()`，不攒批
4. **同名防覆盖** — 输出目录已有同名文件时加时间戳后缀
5. **独立项目** — 放在 `E:\Hermes\项目\WB-Lovart\`，不影响原 Lovart 项目

---

## 主循环流程（v1.0.0）

```
┌─ 自防护：杀残留 wb_lovart 进程（需用 launcher.py 包装启动）
│
├─ asyncio.run(cdp_session())
│
│   ┌─ async def cdp_session():
│   │   playwright = await async_playwright().start()
│   │   browser = await playwright.chromium.connect_over_cdp(CDP_URL)
│   │   page = 找到 canvas 页面（url 含 "canvas"）
│   │
│   │   while True:
│   │   ├─ 心跳: await page.title()
│   │   │
│   │   ├─ 读取 track 文件（已完成 md5 列表）
│   │   │
│   │   ├─ 归档已被 track 但仍留在源目录的文件（安全网）
│   │   │
│   │   ├─ 扫描 WB 目录 → 自然排序 → 过滤 todo（md5 not in done）
│   │   │
│   │   ├─ 没有新图 → sleep(10) → continue
│   │   │
│   │   ├─ 积分不足 (<3) → sleep(30) → continue
│   │   │
│   │   ├─ 对每张图 (for img in todo):
│   │   │   ├─ ⚠️ 上传前先归档（防同名覆盖：检测存在则加时间戳）
│   │   │   │
│   │   │   ├─ aensure_no_generating() — JS搜"Generating" + 每3秒积分探针
│   │   │   │
│   │   │   ├─ aupload_file_with_reset():
│   │   │   │   ├─ 关弹窗
│   │   │   │   ├─ 检查面板残留(cost>1? → areload_and_reset_params)
│   │   │   │   ├─ aensure_ref_panel_open() → 打开参考图面板
│   │   │   │   ├─ 上传: 优先 set_input_files → fallback file_chooser
│   │   │   │   └─ acheck_cost_after_upload() → 必须==3
│   │   │   │
│   │   │   ├─ 检查/设置质量参数（点空白处关面板）
│   │   │   │
│   │   │   ├─ 发 prompt: textarea.fill(pt) + Enter
│   │   │   │
│   │   │   ├─ 等待生成 (120秒超时):
│   │   │   │   ├─ 每5秒 check_chat_error（模型临时错误→重传重发）
│   │   │   │   ├─ pre - cur == 3 → ✅ 生成完成
│   │   │   │   │   ├─ done.append(h) + 保存 track
│   │   │   │   │   ├─ ═══ 即时下载（原名保存）═══
│   │   │   │   │   └─ gen_done = True, break
│   │   │   │   ├─ cur != pre → ❌ 积分异常 → sys.exit(1)
│   │   │   │   └─ 超时 → restart_batch = True
│   │   │   │
│   │   │   ├─ 超时 → 整批重来
│   │   │   └─ 积分不足 → break
│   │   │
│   │   └─ 兜底下载（output_track 防重复）
│   │
│   └─ except → finally 清理 → run_forever 重连
```

---

## 关键函数

| 函数 | 作用 | 关键细节 |
|------|------|----------|
| `aget_c(p)` | 读取用户积分余额 | 从 `[data-testid=user-profile-trigger]` 提取数字，失败返回 -1 |
| `aget_cost(p)` | 读取 submit 按钮预计消耗 | 从 `[data-testid=agent-image-generator-submit-button]` 提取 |
| `acheck_chat_error(p)` | 聊天区错误检测 | 只检测"模型发生临时错误"/"不消耗积分"/"temporary error" |
| `aensure_no_generating(p)` | 确保无生成任务 | JS 搜 "Generating" + **每3秒积分探针**，积分30秒不动=刷新 |
| `aensure_ref_panel_open(p)` | 打开参考图面板 | Escape→点击"参考图"→验证可见，不可见重试 |
| `areload_and_reset_params(p)` | 刷新后重置参数 | 模型 GPT Image 2 + 质量低 + size auto + 点空白关面板 |
| `aupload_file_with_reset(p, ref)` | 上传文件 | 关弹窗→清残留→开面板→set_input_files→file_chooser |
| `acheck_cost_after_upload(p)` | 上传后验证 cost | 等至多 5 秒让 cost 稳定，返回最终值 |
| **`adownload_one(p, orig_stem)`** | **WB版：即时下载原名保存** | 收集canvas图片→md5去重→`{orig_stem}.png`→同名防覆盖→记output_track |

---

## 原名保存机制（核心特色）

### 逻辑
```python
# 源图 temu_001.jpg → 输出 temu_001.png
out_name = f"{orig_stem}.png"
out_path = OUT / out_name

# 同名防覆盖
if out_path.exists():
    out_path = OUT / f"{orig_stem}_{int(time.time())}.png"

# MD5 去重（查 output_track）
output_done = json.loads(OUTPUT_TRACK.read_text()) if OUTPUT_TRACK.exists() else []
if img_md5 in output_done:
    # 跳过，已在 output_track 中
    continue
```

### 为什么用原名
- WB 目录的图片已有唯一文件名（如 `26.06.15_001.jpg`）
- 原名便于对应源图和生成结果
- 同名防覆盖：加时间戳后缀 `{stem}_{timestamp}.png`

### 为什么即时下载
- 每张图生成后立即下载，不攒批
- 防止中途中断丢失已生成的结果
- output_track 去重保证不会重复下载相同内容

---

## 积分检测（核心安全机制）

```
预读积分: pre = aget_c(p)
           |
    ┌──────┴──────┐
    │  循环等待    │  (for sec in range(120), await asyncio.sleep(1))
    │              │
    │  cur = aget_c(p)
    │              │
    │  if cur < 0: │  ← 读数失败，跳过本次循环
    │    continue  │
    │              │
    │  每5秒查错误  │  ← 模型临时错误? 重传重发
    │              │
    │  pre-cur==3? │──→ ✅ 生成完成 → 记录track → 即时下载
    │              │
    │  cur != pre? │──→ ❌ 积分异常 → sys.exit(1)
    └──────┬──────┘
           │
      (超时120s) → restart_batch = True → 整批重来
```

### 关键规则
- **积分减少必须是恰好 3**。减5/6说明面板有多张图或参数不对
- **`if aget_c(p) < pre` 是错误写法**：`aget_c()` 返回 -1 时永远成立。必须先验证 `cur >= 0`
- **`gen_done` 后必须 break 退出 retry 循环**

---

## 文件上传方案

### connect_over_cdp 下文件上传的正确方法
```python
# ✅ 正确：await fc_info.value 拿到 FileChooser 对象
async with page.expect_file_chooser(timeout=15000) as fc_info:
    await page.locator('text="从本地上传图片"').first.click()
fc = await fc_info.value  # ⚠️ 必须先 await
await fc.set_files(ref_path)
```

### 已知限制（connect_over_cdp）
| 方法 | 结果 |
|:----|:----:|
| `fi.set_input_files(ref_path)` | ❌ files.length=0 |
| `DataTransfer + files 属性注入` | ❌ 只读属性 |
| `file_chooser.set_files()` | ✅ **有效**，不弹对话框 |

---

## 面板关闭方案

### 点空白处关面板
```python
# 1次 Escape 确保焦点
await page.keyboard.press("Escape")
await page.wait_for_timeout(300)

# 点 canvas 空白处关面板
canvas = page.locator("[data-testid='canvas']").first
bx = await canvas.bounding_box()
if bx:
    await page.mouse.click(bx.x + bx.width/2, bx.y + bx.height/2)
    await page.wait_for_timeout(500)
```

### 为什么点空白处比 Escape 好
Escape 可能只关一层子面板（多层嵌套时效率低），点 canvas 空白区域让浏览器自动关闭整个面板组件，即使有多层子面板也能一次性关闭。

---

## 自防护机制

启动时自动扫描所有 python.exe 进程，杀掉其他 `wb_lovart.py` 残留进程。

### ⚠️ 已知问题：background 模式下自防护误杀
通过 `terminal(background=true)` 直接启动 `wb_lovart.py` 时，Hermes 的 shell 包装可能导致 cmdline 含 "wb_lovart"，自防护误杀自身。

**解法：使用 `launcher.py` 包装启动**
```python
# launcher.py — subprocess 包装，父进程 cmdline 不含 "wb_lovart"
import subprocess, sys
p = subprocess.Popen(
    [sys.executable, '-u', 'wb_lovart.py'],
    stdout=sys.stdout, stderr=sys.stderr,
    cwd=r'E:\Hermes\项目\WB-Lovart'
)
try: p.wait()
except KeyboardInterrupt: p.kill()
```
启动命令：`.venv/Scripts/python.exe -u launcher.py`（复用 Lovart 项目的 .venv）

---

## 运行方式

### 前置条件
1. **Chrome CDP 9222 已开** — 与 Lovart 共用同一 Chrome 实例
2. **用户在 Chrome 已登录 Lovart 网站**
3. **WB 目录有源图**

### 启动 Chrome
```bash
taskkill //F //IM chrome.exe
"C:/Program Files/Google/Chrome/Application/chrome.exe" \
    --remote-debugging-port=9222 \
    --remote-allow-origins=* \
    --user-data-dir="C:\\ChromeTempProfile" \
    --no-first-run
```

### 启动脚本
```bash
cd /e/Hermes/项目/WB-Lovart

# 直接运行（前台）
../Lovart/.venv/Scripts/python.exe -u launcher.py

# 后台运行（Hermes 环境）
terminal(background=true, command="cd /e/Hermes/项目/WB-Lovart && ../Lovart/.venv/Scripts/python.exe -u launcher.py")
```

---

## 数据目录

```
D:\Semems\2印花\ai\WB\         ← 源图目录（WB 印花图）
├── Lovart\                    ← 下载结果（原名保存）
├── 归档\                       ← 已处理的源图（同名自动加时间戳防覆盖）
├── .lovart_track.json         ← 已处理图片的 md5 追踪
└── .lovart_output_track.json  ← 输出结果的 md5 追踪（独立于目录）
```

## 项目文件结构

```
E:\Hermes\项目\WB-Lovart\
├── wb_lovart.py       ← v1.0.0 主脚本
├── launcher.py        ← 启动器：subprocess封装，防自防护误杀
├── prompt.md          ← 生成提示词模板（来自 Lovart 项目）
└── ARCHITECTURE.md    ← 本文档
```

## 行为准则（爸爸要求）

1. **🔴 改代码前必须先说明思路获批准** — 最高准则
2. **所有用户可见输出必须用中文**（LOG级别信息除外）
3. **积分/cost 等数字验证必须精确**，不能模糊判断（==3 不是 <=3）
4. **上传前先归档** — 防止中断后重复生图
5. **选完质量面板后点空白处关闭** — 不靠 Escape
6. **下载用原名保存** — `{源文件名}.png`，同名防覆盖
7. **不要死等60秒** — 用 20-30 秒间隔快速轮询
8. **启动前先检查浏览器状态** — 可能 canvas 已经开好了
9. **积分不足先确认账号** — 看到积分不够（如2分），先确认当前 Chrome 页面登录的是不是正确的 Lovart 账号
10. **notify_on_complete 对 while True 脚本无效** — 需主动查状态
