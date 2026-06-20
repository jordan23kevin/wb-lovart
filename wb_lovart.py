# ===== WB-Lovart 全自动生图 v1.0.0 =====
# 更新日期: 2026-06-15
# 核心功能: Playwright CDP + 异步线性流程 + 三重积分防护
# 与 Lovart 项目的区别:
#   - 源图目录: D:\Semems\2印花\ai\WB\
#   - 输出目录: D:\Semems\2印花\ai\WB\Lovart\
#   - 原名保存: 下载时用源图原名（不改日期序号命名）
#   - 即时下载: 每张图生成完成后立即下载（不攒批）
# =========================================
import json, re, time, sys, base64, hashlib, os, asyncio
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
from datetime import datetime
from collections import defaultdict
from playwright.async_api import async_playwright

# ===== 自防护：启动时杀掉其他 wb_lovart 进程 =====
import psutil
_my_pid = os.getpid()
_ancestors = {_my_pid}
try:
    for p in psutil.Process(_my_pid).parents():
        _ancestors.add(p.pid)
except:
    pass
for p in psutil.process_iter(['pid', 'name', 'cmdline']):
    try:
        if p.info['pid'] in _ancestors or p.info['pid'] == _my_pid:
            continue
        cmd = " ".join(p.info['cmdline'] or [])
        if 'wb_lovart.py' in cmd:
            print(f"[自防护] 杀残留脚本 PID={p.pid}", flush=True)
            p.kill()
            time.sleep(0.5)
    except:
        pass

# ===== 配置 =====
PROMPT_PATH = Path(r"E:\Hermes\项目\WB-Lovart\prompt.md")
SRC = Path(r"D:\Semems\2印花\ai\WB")
OUT = Path(r"D:\Semems\2印花\ai\WB\Lovart")
ARCHIVE = SRC / "归档"
TRACK = SRC / ".lovart_track.json"
OUTPUT_TRACK = SRC / ".lovart_output_track.json"
CDP_URL = "http://127.0.0.1:9222"
HEARTBEAT_INTERVAL = 5  # 秒
LOVART_URL = "https://www.lovart.ai/zh/home"

CREDITS_PER_IMAGE = 3
MIN_CREDITS = 3
GENERATION_TIMEOUT = 120
UPLOAD_RETRIES = 3

# 最多生成的图片数，0=无限（默认），>0=处理N张后自动退出
MAX_IMAGES = 0

# ===== 读取并清理 prompt =====
pt = PROMPT_PATH.read_text(encoding="utf-8")
pt = re.sub(r"^#{1,6}\s+", "", pt, flags=re.MULTILINE)
pt = re.sub(r"\*{1,2}(.+?)\*{1,2}", r"\1", pt)
pt = re.sub(r"`(.+?)`", r"\1", pt)
pt = pt.strip()
OUT.mkdir(parents=True, exist_ok=True)
ARCHIVE.mkdir(parents=True, exist_ok=True)

# ===== 工具函数（同步，无需 Playwright） =====
def md5(p):
    return hashlib.md5(Path(p).read_bytes()).hexdigest()

def natural_key(s):
    return [int(text) if text.isdigit() else text.lower()
            for text in re.split(r'(\d+)', s)]

# ===== 异步工具函数（Playwright 操作） =====

async def aget_c(page):
    """读取用户当前积分余额。返回整数，失败返回 -1。"""
    try:
        t = await page.locator("[data-testid='user-profile-trigger']").first.text_content()
        return int(''.join(c for c in t if c.isdigit()))
    except:
        return -1

async def aget_cost(page):
    """读取 submit 按钮上的预计消耗积分。返回 0/3/N，失败返回 0。"""
    try:
        t = await page.locator("[data-testid='agent-image-generator-submit-button']").first.text_content()
        n = int(''.join(c for c in t if c.isdigit()))
        return n if 0 < n < 100 else 0
    except:
        return 0

async def acheck_chat_error(page):
    """检查 Lovart 聊天区是否有真正的错误提示（模型临时错误等）。"""
    try:
        err_text = await page.evaluate("""() => {
            const agents = document.querySelectorAll('[data-testid="agent-message"]');
            for (let i = agents.length - 1; i >= Math.max(0, agents.length - 3); i--) {
                const text = agents[i].textContent || '';
                if (text.includes('模型发生临时错误') || text.includes('不消耗积分') ||
                    text.includes('temporary error') || text.includes('please try again')) {
                    return text.substring(0, 200);
                }
            }
            return null;
        }""")
        if err_text:
            return err_text
        for sel in ['[role="alert"]', '[data-state="error"]', '.text-red-500']:
            el = page.locator(sel).first
            if await el.count() > 0 and await el.is_visible():
                return (await el.text_content() or "unknown error")[:200]
    except:
        pass
    return None

async def aensure_no_generating(page):
    """确保页面没有任何生成任务。搜 'Generating' + 每3秒查积分防假状态。"""
    # 先快速检测一次，没生成直接返回
    try:
        if not await page.evaluate("() => document.body.innerText.includes('Generating')"):
            ph = page.locator("[data-testid='agent-image-loading-placeholder']")
            if await ph.count() == 0 or not await ph.first.is_visible():
                return True
    except:
        pass
    max_wait = 180
    waited = 0
    initial_credits = await aget_c(page)
    stable_seconds = 0
    while waited < max_wait:
        has_gen = False
        try:
            result = await page.evaluate("() => document.body.innerText.includes('Generating')")
            if result:
                has_gen = True
        except:
            pass
        if not has_gen:
            try:
                ph = page.locator("[data-testid='agent-image-loading-placeholder']")
                if await ph.count() > 0 and await ph.first.is_visible():
                    has_gen = True
            except:
                pass
        if has_gen:
            if waited == 0:
                print("  ⏳ 正在生成中，等完成再传图...", flush=True)
            if waited > 0 and waited % 3 == 0:
                cur = await aget_c(page)
                if cur >= 0 and cur != initial_credits:
                    stable_seconds = 0
                    initial_credits = cur
                elif cur >= 0:
                    stable_seconds += 3
                    if stable_seconds >= 30:
                        print(f"  ⚠️ Generating 挂起{waited}秒积分未变，刷新页面清除假状态", flush=True)
                        await page.reload()
                        await page.wait_for_timeout(3000)
                        return True
            await asyncio.sleep(2)
            waited += 2
            continue
        if waited > 0:
            print("  ✅ 生成完成确认中...", flush=True)
        await asyncio.sleep(5)
        waited += 5
        try:
            if await page.evaluate("() => document.body.innerText.includes('Generating')"):
                continue
        except:
            pass
        try:
            ph = page.locator("[data-testid='agent-image-loading-placeholder']")
            if await ph.count() > 0 and await ph.first.is_visible():
                continue
        except:
            pass
        return True
    return False

async def aensure_ref_panel_open(page):
    """确保参考图面板已打开。"""
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(500)
    btn = page.locator('span:has-text("参考图")').first
    await btn.click()
    await page.wait_for_timeout(500)
    panel_btn = page.locator('span:has-text("从本地上传图片")').first
    if await panel_btn.count() > 0 and await panel_btn.is_visible():
        return True
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(500)
    await btn.click()
    await page.wait_for_timeout(500)
    return True

async def areload_and_reset_params(page):
    """刷新页面后重置参数：模型选 GPT Image 2，质量低，size auto。"""
    await page.reload()
    try:
        await page.wait_for_selector("[data-testid='canvas']", timeout=15000)
    except:
        pass
    await page.wait_for_timeout(3000)
    # 选模型
    try:
        model_btn = page.locator("[data-testid='generator-model-button']").first
        if await model_btn.count() > 0:
            await model_btn.click()
            await page.wait_for_timeout(1500)
            gpt2 = page.locator("[data-testid='generator-model-option-openai/gpt-image-2']").first
            if await gpt2.count() > 0:
                await gpt2.click()
                await page.wait_for_timeout(1000)
                print("  模型已选: GPT Image 2", flush=True)
    except:
        pass
    # 参数面板
    try:
        params_btn = page.locator("[data-testid='agent-image-generator-multi-params-button']").first
        if await params_btn.count() > 0:
            await params_btn.click()
            await page.wait_for_timeout(2000)
            low_btn = page.locator('button:has-text("低")').first
            if await low_btn.count() > 0:
                await low_btn.click()
                await page.wait_for_timeout(500)
            auto_btn = page.locator('button:has-text("auto")').first
            if await auto_btn.count() > 0:
                await auto_btn.click()
                await page.wait_for_timeout(500)
            # 点空白处关面板
            try:
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(300)
                canvas = page.locator("[data-testid='canvas']").first
                if await canvas.count() > 0:
                    bx = await canvas.bounding_box()
                    if bx:
                        await page.mouse.click(bx.x + bx.width/2, bx.y + bx.height/2)
                        await page.wait_for_timeout(500)
            except:
                await page.locator("body").click()
                await page.wait_for_timeout(500)
            print("  参数已重置: 低 · auto · 1 img", flush=True)
    except:
        pass

async def aupload_file_with_reset(page, ref_path, fc_ref=None):
    """上传文件：关弹窗→清残留→打开面板→上传。"""
    try:
        for sel in ['button:has-text("跳过")', 'button:has-text("暂时跳过")', '[role="dialog"] button[aria-label="Close"]',
                     '[role="dialog"] button:last-child']:
            btn = page.locator(sel).first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click()
                await page.wait_for_timeout(500)
        existing = await aget_cost(page)
        if existing > 1:
            print(f"  Existing ref images (cost={existing}), need cleanup...", flush=True)
            await areload_and_reset_params(page)
        await aensure_ref_panel_open(page)

        # 先用 set_input_files 试试
        fi = page.locator('input[type="file"]').first
        if await fi.count() > 0:
            await fi.set_input_files(ref_path)
            await page.wait_for_timeout(2000)
            cost = await aget_cost(page)
            if cost >= 3:
                print(f"  Uploaded via set_input_files! cost={cost}", flush=True)
                return True

        # 用 file_chooser 上传
        async with page.expect_file_chooser(timeout=15000) as fc_info:
            await page.locator('text="从本地上传图片"').first.click()
        fc = await fc_info.value
        await fc.set_files(ref_path)
        for _ in range(30):
            await asyncio.sleep(1)
            cost = await aget_cost(page)
            if cost >= 3:
                print(f"  Uploaded via file_chooser! cost={cost}", flush=True)
                return True
        print("  Upload: cost never reached 3", flush=True)
        return False
    except Exception as e:
        print(f"  Upload error: {e}", flush=True)
        return False

async def acheck_cost_after_upload(page):
    """上传后检查积分消耗值：正常=3。"""
    init_cost = await aget_cost(page)
    for _ in range(5):
        await asyncio.sleep(1)
        cost = await aget_cost(page)
        if cost != init_cost and cost == CREDITS_PER_IMAGE:
            return cost
    return await aget_cost(page)

# ===== 新增函数：用原名保存单张图 =====
async def acollect_canvas_md5s(page):
    """收集 canvas 上所有图片的 md5（用于生成前后对比）。"""
    md5s = set()
    for im in await page.locator("[data-testid='canvas'] img").all():
        try:
            s = await im.get_attribute("src")
            if s:
                s = s.split("?")[0]
                data = await page.evaluate("""async(u)=>{
                    const r=await fetch(u);const b=await r.blob();
                    return await new Promise((rs,rj)=>{
                        const rd=new FileReader();
                        rd.onload=()=>rs(rd.result.split(',')[1]);
                        rd.onerror=rj;rd.readAsDataURL(b)
                    })
                }""", s)
                md5s.add(hashlib.md5(base64.b64decode(data)).hexdigest())
        except:
            pass
    return md5s


async def adownload_one(page, orig_stem, dir_num, pre_canvas_md5s=None):
    """生成完成后立即下载，用原名保存。

    收集 canvas 上所有 img src → 按 output_track md5 去重 →
    跳过 pre_canvas_md5s 中的旧图 → 下载不在 track 中的最新一张 →
    按分组规则保存到 OUT/{dir_num}/ 目录。
    返回 True 表示下载成功，False 表示没有新图可下载。
    """
    # 收集 canvas 上所有图片 src
    srcs = []
    for im in await page.locator("[data-testid='canvas'] img").all():
        try:
            s = await im.get_attribute("src")
            if s:
                srcs.append(s.split("?")[0])
        except:
            pass

    if not srcs:
        print(f"  [WB] Canvas 上没有图片可下载", flush=True)
        return False

    # 读取 output_track
    output_done = json.loads(OUTPUT_TRACK.read_text()) if OUTPUT_TRACK.exists() else []

    downloaded = 0
    for s in srcs:
        try:
            data = await page.evaluate("""async(u)=>{
                const r=await fetch(u);const b=await r.blob();
                return await new Promise((rs,rj)=>{
                    const rd=new FileReader();
                    rd.onload=()=>rs(rd.result.split(',')[1]);
                    rd.onerror=rj;rd.readAsDataURL(b)
                })
            }""", s)
            raw_bytes = base64.b64decode(data)
            img_md5 = hashlib.md5(raw_bytes).hexdigest()

            # MD5 去重：跳过已在 output_track 中的
            if img_md5 in output_done:
                print(f"  [WB] Skipped (already in output track): md5={img_md5[:12]}...", flush=True)
                continue

            # 跳过生成前 canvas 已有的旧图
            if pre_canvas_md5s and img_md5 in pre_canvas_md5s:
                print(f"  [WB] Skipped (old canvas image): md5={img_md5[:12]}...", flush=True)
                continue

            # 按分组目录+英文大写保存：1w.png → OUT/1/1W.png
            out_dir = OUT / str(dir_num)
            out_dir.mkdir(parents=True, exist_ok=True)
            m = re.match(r"^(\d+)([a-zA-Z]*)$", orig_stem)
            if m:
                # 有英文字母：数字不变，英文转大写
                num_part = m.group(1)
                letter_part = m.group(2).upper()
                out_name = f"{num_part}{letter_part}.png"
            else:
                # 纯数字：文件名直接用原名
                out_name = f"{orig_stem}.png"
            out_path = out_dir / out_name

            out_path.write_bytes(raw_bytes)
            print(f"  [WB] ✅ 已保存: {out_path.name}", flush=True)

            # 记录到 output_track
            output_done.append(img_md5)
            OUTPUT_TRACK.write_text(json.dumps(output_done, indent=2))
            downloaded += 1
        except Exception as e:
            print(f"  [WB] 下载失败: {e}", flush=True)

    return downloaded > 0


# =========================
# 单次 CDP 会话（异步）
# =========================
async def cdp_session(task_id: int):
    playwright = None
    browser = None
    try:
        print(f"[WB {task_id}] 启动 CDP 连接...", flush=True)
        playwright = await async_playwright().start()
        browser = await playwright.chromium.connect_over_cdp(CDP_URL)
        contexts = browser.contexts
        if not contexts:
            raise Exception("没有可用 context")
        # 遍历所有 contexts（包括无痕模式），找 canvas 页面
        canvas_page = None
        for ctx in contexts:
            for p in ctx.pages:
                try:
                    u = p.url
                    if "canvas" in u:
                        canvas_page = p
                        break
                except:
                    pass
            if canvas_page:
                break
        if not canvas_page:
            # 兜底：搜所有 pages（不管 context）
            for p in browser.pages:
                try:
                    u = p.url
                    if "canvas" in u:
                        canvas_page = p
                        break
                except:
                    pass
        if not canvas_page:
            raise Exception("没有 canvas 页面")
        page = canvas_page

        print(f"[WB {task_id}] ✅ 已连接: 积分={await aget_c(page)}", flush=True)

        # =========================
        # 核心业务循环
        # =========================
        last_stem = "batch"
        gen_count = 0  # 本轮已处理的图片数

        while True:
            # 心跳检查
            try:
                await page.title()
            except Exception as e:
                print(f"[WB {task_id}] ⚠️ 页面异常: {e}", flush=True)
                raise e

            # 读取 track 文件
            track = json.loads(TRACK.read_text()) if TRACK.exists() else {"done": [], "credits_start": 0, "credits_end": 0}
            done = track["done"]

            # 归档已被 track 但仍在源目录的文件
            for f in list(SRC.iterdir()):
                if f.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp', '.bmp'} and md5(f) in done:
                    try:
                        f.replace(ARCHIVE / f.name)
                    except:
                        f.replace(ARCHIVE / f'{f.stem}_{int(time.time())}{f.suffix}')

            # 自然排序扫描 WB 目录
            imgs = sorted(
                [f for f in SRC.iterdir() if f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}],
                key=lambda f: natural_key(f.stem)
            )
            todo = [img for img in imgs if md5(img) not in done]

            if not todo:
                # 没有新图，等待再检查
                await asyncio.sleep(10)
                continue

            credits = await aget_c(page)
            if 0 < credits < MIN_CREDITS or credits <= 0:
                print(f"[WB] 积分不足: {credits}分，等待充值...", flush=True)
                print(f"[WB] 已完成 {len(track.get('done', []))} 张", flush=True)
                await asyncio.sleep(30)
                continue

            track["credits_start"] = credits
            TRACK.write_text(json.dumps(track, indent=2))
            print(f"[WB] New: {len(todo)}  Balance: {credits}", flush=True)

            # ═══ 分配输出目录（按数字部分分组）═══
            group_map_path = SRC / ".wb_group_map.json"
            group_map = json.loads(group_map_path.read_text()) if group_map_path.exists() else {"_next": 1, "by_md5": {}}
            # 按数字前缀分组，同批次数字相同的放同个文件夹
            groups = defaultdict(list)
            for img in todo:
                img_h = md5(img)
                if img_h in group_map["by_md5"]:
                    continue  # 已有目录分配
                m = re.match(r"^(\d+)", img.stem)
                gk = m.group(1) if m else img.stem
                groups[gk].append((img, img_h))
            # 为每组分配新目录
            dir_map = {}  # img_path → dir_num
            for gk, items in groups.items():
                dn = group_map["_next"]
                group_map["_next"] += 1
                for img_item, img_h in items:
                    group_map["by_md5"][img_h] = dn
                    dir_map[str(img_item)] = dn
            group_map_path.write_text(json.dumps(group_map, indent=2))
            if dir_map:
                print(f"[WB] 目录分配: {dict((k.split(chr(92))[-1],v) for k,v in dir_map.items())}", flush=True)

            restart_batch = False
            for i, img in enumerate(todo):
                print(f"[WB] [{i+1}/{len(todo)}] {img.name}", flush=True)
                last_stem = img.stem
                # 查找本文件的分组目录号
                this_dir = dir_map.get(str(img), 1)

                # ⚠️ 上传前先归档，防止中断后重复处理
                archive_path = ARCHIVE / img.name
                if archive_path.exists():
                    archive_path = ARCHIVE / f"{img.stem}_{int(time.time())}{img.suffix}"
                try:
                    img.replace(archive_path)
                    ref = str(archive_path)
                    h = md5(archive_path)
                except Exception as _ear:
                    print(f"[WB] 归档失败: {_ear}, 继续使用原文件...", flush=True)
                    archive_path = img
                    ref = str(img)
                    h = md5(img)

                if not await aensure_no_generating(page):
                    print(f"[WB] Previous gen wait timeout, proceeding anyway...", flush=True)

                uploaded = False
                prompt_sent = False
                # 记录生成前 canvas 上的图片 md5，用于下载时过滤旧图
                pre_canvas_md5s = await acollect_canvas_md5s(page)
                print(f"  [WB] Canvas原有 {len(pre_canvas_md5s)} 张图（用于过滤旧图）", flush=True)

                for retry in range(UPLOAD_RETRIES):
                    if not uploaded:
                        if await aupload_file_with_reset(page, ref):
                            uploaded = True
                        else:
                            print("[WB] Upload timeout", flush=True)
                            break

                        cost = await aget_cost(page)
                        if cost < CREDITS_PER_IMAGE:
                            print(f"[WB] Cost {cost} < 3 - no image detected, skip", flush=True)
                            break
                        if cost > CREDITS_PER_IMAGE:
                            print(f"[WB] Cost {cost} > 3, reloading page...", flush=True)
                            await areload_and_reset_params(page)
                            uploaded = False
                            prompt_sent = False
                            continue

                    if not prompt_sent:
                        await asyncio.sleep(1)
                        # 检查质量参数
                        try:
                            params_btn = page.locator("[data-testid='agent-image-generator-multi-params-button']").first
                            if await params_btn.count() > 0 and await params_btn.is_visible():
                                btn_text = (await params_btn.text_content() or "").lower()
                                if "低" not in btn_text:
                                    await params_btn.click()
                                    await page.wait_for_timeout(2000)
                                    low_btn = page.locator('button:has-text("低")').first
                                    if await low_btn.count() > 0:
                                        await low_btn.click()
                                        await page.wait_for_timeout(500)
                                    # 点空白处关面板
                                    try:
                                        await page.keyboard.press("Escape")
                                        await page.wait_for_timeout(300)
                                        canvas = page.locator("[data-testid='canvas']").first
                                        if await canvas.count() > 0:
                                            bx = await canvas.bounding_box()
                                            if bx:
                                                await page.mouse.click(bx.x + bx.width/2, bx.y + bx.height/2)
                                                await page.wait_for_timeout(500)
                                    except:
                                        await page.locator("body").click()
                                        await page.wait_for_timeout(500)
                                    print(f"[WB] Reset quality to low", flush=True)
                        except:
                            pass
                        try:
                            await page.locator("textarea").first.fill(pt)
                            await page.keyboard.press("Enter")
                            prompt_sent = True
                        except:
                            print("[WB] Input fail", flush=True)
                            break
                    else:
                        await asyncio.sleep(1)

                    # 读取生成前积分
                    pre = await aget_c(page)
                    if pre < 0:
                        print(f"[WB] Credit read failed, retrying...", flush=True)
                        for _ in range(10):
                            await asyncio.sleep(2)
                            pre = await aget_c(page)
                            if pre >= 0:
                                break
                        if pre < 0:
                            print(f"[WB] Cannot read credits, skip", flush=True)
                            break

                    print(f"[WB]  Waiting gen (credits={pre})...", flush=True)

                    # 等待生成完成
                    gen_done = False
                    for sec in range(GENERATION_TIMEOUT):
                        await asyncio.sleep(1)
                        if sec % 5 == 0:
                            try:
                                await page.title()
                            except:
                                pass
                            err = await acheck_chat_error(page)
                            if err:
                                print(f"[WB] 模型临时错误，重新提交（等待第{sec}秒）...", flush=True)
                                if await aupload_file_with_reset(page, ref):
                                    print(f"[WB] 重新上传成功，重新发送提示词", flush=True)
                                    await page.locator('[data-testid="agent-message-input"]').click()
                                    await page.keyboard.press('Enter')
                                    pre = await aget_c(page)
                                else:
                                    print(f"[WB] 重新上传失败，跳过", flush=True)
                                    gen_done = True
                                    break
                                continue

                        cur = await aget_c(page)
                        if cur < 0:
                            continue

                        if pre - cur == CREDITS_PER_IMAGE:
                            print(f"[WB] Gen done ({pre}->{cur}, -3)", flush=True)
                            await aensure_no_generating(page)
                            await asyncio.sleep(2)

                            # 模型临时错误检查（积分减3后）
                            err = await acheck_chat_error(page)
                            if err:
                                if '模型发生临时错误' in err or '不消耗积分' in err or 'temporary error' in err:
                                    print(f"[WB] 模型临时错误，重新提交...", flush=True)
                                    if await aupload_file_with_reset(page, ref):
                                        print(f"[WB] 重新上传成功，重新发送提示词", flush=True)
                                        await page.locator('[data-testid="agent-message-input"]').click()
                                        await page.keyboard.press('Enter')
                                        pre = cur
                                    else:
                                        print(f"[WB] 重新上传失败，跳过", flush=True)
                                        break
                                else:
                                    print(f"[WB] 聊天区有错误: {err[:100]}", flush=True)
                                    print(f"[WB] 跳过 - 可能生成失败", flush=True)
                                    break

                            # ✅ 生图成功 — 立即用原名下载
                            done.append(h)
                            track["credits_end"] = cur
                            TRACK.write_text(json.dumps(track, indent=2))
                            gen_done = True

                            # ═══ 立即下载（用原名）═══
                            await adownload_one(page, last_stem, this_dir, pre_canvas_md5s)
                            gen_count += 1  # 记录已处理的图片数

                            break

                        # 积分变了但不是减3
                        if cur != pre:
                            print(f"\n[WB] !!! 积分异常 !!!", flush=True)
                            print(f"[WB]     图片: {img.name}", flush=True)
                            print(f"[WB]     期望消耗: {CREDITS_PER_IMAGE} 积分", flush=True)
                            print(f"[WB]     实际: {pre} -> {cur} (差值={pre-cur})", flush=True)
                            print(f"[WB]     ⛔ 脚本已停止，请检查 Lovart 页面。", flush=True)
                            sys.exit(1)

                    if not gen_done:
                        print(f"[WB] 生成超时 ({GENERATION_TIMEOUT}秒未完成)，重新开始整批...", flush=True)
                        restart_batch = True
                        break
                    break  # 退出 retry 循环
                else:
                    print("[WB] Skip", flush=True)

                if restart_batch:
                    break

                if h in done:
                    credits = await aget_c(page)
                    if 0 < credits < MIN_CREDITS or credits <= 0:
                        print(f"[WB] 积分不足: {credits}分", flush=True)
                        break

            # ═══ 下载阶段（兜底下载，output_track 防重复不会实际下载已有的）═══
            if not restart_batch:
                # 兜底：检查 canvas 上是否还有未下载的图片
                print("[WB] 本轮完成，兜底检查未下载图片...", flush=True)
                # 尝试用第一张图的原名做兜底下载（如果没有新图会被 output_track 跳过）
                await adownload_one(page, last_stem, 1)

                cur_credits = await aget_c(page)
                if cur_credits < MIN_CREDITS:
                    print(f"[WB] 积分不足: {cur_credits}分，已下载所有结果。充好值后会自动继续。", flush=True)
                    print(f"[WB] 已完成 {len(track.get('done', []))} 张", flush=True)
                    await asyncio.sleep(30)
                    continue

                print("[WB] Done, monitoring...", flush=True)
                # 如果设置了 MAX_IMAGES 且已达标，退出本次会话（不重启）
                if MAX_IMAGES > 0 and gen_count >= MAX_IMAGES:
                    print(f"[WB] 已达上限 {MAX_IMAGES} 张，退出", flush=True)
                    return True
                await asyncio.sleep(5)

    except Exception as e:
        print(f"[WB {task_id}] ❌ 会话异常: {e}", flush=True)
        return False
    finally:
        print(f"[WB {task_id}] 清理资源", flush=True)
        try:
            if browser:
                await browser.close()
        except:
            pass
        try:
            if playwright:
                await playwright.stop()
        except:
            pass


# =========================
# 工业级重连循环
# =========================
def run_forever():
    retry = 0
    while True:
        retry += 1
        print(f"\n========== WB-Lovart 第 {retry} 次尝试 ==========", flush=True)
        try:
            ok = asyncio.run(cdp_session(retry))
            if ok:
                print(f"[WB {retry}] 会话正常结束，1秒后重新启动", flush=True)
                time.sleep(1)
            else:
                print(f"[WB {retry}] 会话异常，2秒后重连", flush=True)
                time.sleep(2)
        except Exception as e:
            print(f"[WB {retry}] 外层异常: {e}, 3秒后重连", flush=True)
            time.sleep(3)


if __name__ == "__main__":
    run_forever()
