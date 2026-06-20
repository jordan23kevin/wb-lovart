# ===== 下载当前 Lovart Canvas 所有图片 =====
import json, time, sys, base64, hashlib, asyncio
from pathlib import Path
from playwright.async_api import async_playwright

OUT = Path(r"D:\Semems\2印花\ai\WB\Lovart")
OUTPUT_TRACK = Path(r"D:\Semems\2印花\ai\WB\.lovart_output_track.json")
CDP_URL = "http://127.0.0.1:9222"
OUT.mkdir(parents=True, exist_ok=True)

async def main():
    playwright = await async_playwright().start()
    browser = await playwright.chromium.connect_over_cdp(CDP_URL)
    
    # 找 canvas 页面
    page = None
    for ctx in browser.contexts:
        for p in ctx.pages:
            if "canvas" in p.url:
                page = p
                break
        if page: break
    if not page:
        for p in browser.pages:
            if "canvas" in p.url:
                page = p
                break
    
    if not page:
        print("❌ 没有 canvas 页面")
        return
    
    print(f"✅ 已连接: {page.url[:60]}...")
    
    # 收集 canvas 上所有 img src
    srcs = []
    for im in await page.locator("[data-testid='canvas'] img").all():
        try:
            s = await im.get_attribute("src")
            if s:
                srcs.append(s.split("?")[0])
        except:
            pass
    
    if not srcs:
        print("❌ Canvas 上没有图片")
        return
    
    print(f"📸 找到 {len(srcs)} 张图片")
    
    # 读取 output_track
    output_done = json.loads(OUTPUT_TRACK.read_text()) if OUTPUT_TRACK.exists() else []
    
    downloaded = 0
    skipped = 0
    # 4位递增序号：扫描目录已有文件，从最大序号+1开始
    max_n = 0
    for f in OUT.iterdir():
        if f.suffix == ".png" and len(f.stem) > 5 and f.stem[:4].isdigit() and f.stem[4:5] == "_":
            n = int(f.stem[:4])
            if n > max_n:
                max_n = n
    seq = max_n

    for i, s in enumerate(srcs):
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
            
            if img_md5 in output_done:
                print(f"  ⏭️  [{i+1}/{len(srcs)}] 已存在（跳过）")
                skipped += 1
                continue
            
            # 4位递增序号：从 max_n+1 开始顺序递增
            seq += 1
            out_name = f"{seq:04d}_{i+1:02d}.png"
            out_path = OUT / out_name
            out_path.write_bytes(raw_bytes)
            
            output_done.append(img_md5)
            OUTPUT_TRACK.write_text(json.dumps(output_done, indent=2))
            
            print(f"  ✅ [{i+1}/{len(srcs)}] {out_name} ({(len(raw_bytes)/1024):.0f}KB)")
            downloaded += 1
        except Exception as e:
            print(f"  ❌ [{i+1}/{len(srcs)}] 下载失败: {e}")
    
    print(f"\n📊 下载完成: {downloaded} 张新图, {skipped} 张已跳过")
    
    await browser.close()
    await playwright.stop()

asyncio.run(main())
