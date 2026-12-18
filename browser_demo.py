"""Optional headless UI check with a loopback API and disposable ticket databases."""

import argparse
import os
import socket
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright


def run(folder, channel, screenshot):
    os.environ["DESK_DB"] = str(folder / "demo.db")
    os.environ["DESK_LLM"] = "0"
    from app import app
    from delivery import dispatch
    from worker import DemoDesk

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            if not server.started:
                raise RuntimeError("API did not start")
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel=channel, headless=True)
                page = browser.new_page(viewport={"width": 1200, "height": 970})
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(f"http://127.0.0.1:{port}/")

                def click(label):
                    page.get_by_role("button", name=label, exact=True).click(
                        timeout=5000
                    )

                click("投影仪无法连接")
                click("填入示例信息")
                expect(page.locator("#refs")).to_contain_text("AV-01")
                click("记住设备与故障标签")
                click("记为有效")
                expect(page.locator("#feed")).to_contain_text("已记录本次有效方案")
                click("清除记忆")
                expect(page.locator("#feedback")).to_be_hidden()
                click("仍未解决，转人工")
                click("修改字段")
                page.get_by_label("会议室", exact=True).fill("B602")
                click("更新草稿")
                expect(page.locator("#ticket")).to_contain_text("B602")
                click("确认提交")
                expect(page.locator("#receipt")).to_contain_text("等待本地投递")
                if (
                    dispatch(folder / "demo.db", DemoDesk(folder / "receiver.db"))
                    != "delivered"
                ):
                    raise RuntimeError("No receipt")
                click("刷新回执")
                expect(page.locator("#receipt")).to_contain_text("DEMO-000001")
                if screenshot:
                    page.screenshot(path=screenshot, full_page=True)
                click("新对话")
                expect(page.locator("#receipt")).to_be_hidden()
                expect(page.locator("#query")).to_be_visible()
                page.set_viewport_size({"width": 390, "height": 844})
                click("申请软件")
                click("填入示例信息")
                click("取消")
                expect(page.locator("#ticket")).to_have_text("尚未生成")
                click("新对话")
                page.set_viewport_size({"width": 1200, "height": 960})
                click("试用多项报修")
                expect(page.locator("#refs")).to_contain_text("AV-01")
                page.locator("#team button").nth(1).click()
                click("填入示例信息")
                expect(page.locator("#refs")).to_contain_text("PR-01")
                page.locator("#team button").nth(2).click()
                expect(page.locator("#ticket")).to_contain_text("Visio")
                if screenshot:
                    page.screenshot(
                        path=screenshot.with_name("team-demo.png"), full_page=True
                    )
                click("确认提交")
                expect(page.locator("#receipt")).to_contain_text("等待本地投递")
                page.locator("#team button").first.click()
                expect(page.locator("#refs")).to_contain_text("AV-01")
                expect(page.locator("#receipt")).to_be_hidden()
                page.locator("#team button").nth(2).click()
                expect(page.locator("#receipt")).to_contain_text("等待本地投递")
                page.set_viewport_size({"width": 390, "height": 844})
                page.locator("#team button").nth(1).click()
                expect(page.locator("#refs")).to_contain_text("PR-01")
                click("新对话")
                page.locator("#multi").check()
                page.locator("#query").fill(
                    "投影仪黑屏且打印机离线；申请安装 Visio 用途=绘图"
                )
                click("发送")
                expect(page.locator("#repair")).to_be_visible()
                page.locator("#team button").nth(1).click()
                expect(page.locator("#ticket")).to_contain_text("Visio")
                page.locator("#team button").first.click()
                page.locator("#query").fill("会议室外接屏幕不亮；文件卡在队列里")
                click("重新分派")
                expect(page.locator("#team button")).to_have_count(3)
                click("填入示例信息")
                expect(page.locator("#refs")).to_contain_text("AV-01")
                page.locator("#team button").nth(1).click()
                click("填入示例信息")
                expect(page.locator("#refs")).to_contain_text("PR-01")
                page.locator("#team button").nth(2).click()
                click("确认提交")
                expect(page.locator("#receipt")).to_contain_text("等待本地投递")
                if errors:
                    raise RuntimeError(errors)
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", help="Installed Chromium channel such as msedge")
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as td:
        run(Path(td), args.channel, args.screenshot)
    print("Desktop confirmation, receipt refresh and mobile cancellation passed.")
