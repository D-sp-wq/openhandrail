"""Run with Python Playwright and Chromium installed."""
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def check(browser, width, height):
    page = browser.new_page(viewport={"width": width, "height": height}, has_touch=True)
    page.set_default_timeout(5000)
    page.goto(Path(__file__).with_name("index.html").resolve().as_uri())

    def tap(name):
        page.get_by_role("button", name=name, exact=name != "发送到电脑").tap()

    content = page.locator("#content")
    page.get_by_label("任务指令").fill("输入" + "甲" * 298)
    tap("发送到电脑")
    tap("批准一次")
    tap("切换网络")
    tap("设备")
    button = page.get_by_role("button", name="解除模拟配对")
    expect(button).to_be_disabled()
    expect(page.locator("#paper")).to_have_text("甲" * 298)
    expect(button).to_be_disabled()
    tap("历史")
    expect(content).not_to_contain_text("已完成")
    tap("切换网络")
    expect(content).to_contain_text("已完成")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    tap("设备")
    tap("解除模拟配对")
    tap("模拟扫码配对")
    expect(page.get_by_label("任务指令")).to_have_value("")
    tap("历史")
    expect(content).to_contain_text("暂无任务")
    page.close()
    print(width, height, "PASS")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        with playwright.chromium.launch() as browser:
            for size in [(360, 800), (390, 844), (768, 1024), (1440, 900)]:
                check(browser, *size)
