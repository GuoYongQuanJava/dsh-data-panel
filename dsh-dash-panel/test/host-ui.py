"""Smoke test against a local DSH web profile with a conversation open."""
import sys
from test_bridge import SAMPLE
import os
from playwright.sync_api import sync_playwright, expect

with sync_playwright() as pw:
    browser = pw.chromium.launch(channel='msedge', headless=True)
    page = browser.new_page(viewport={'width':1600,'height':900})
    page.on("pageerror", lambda error: print("page error",str(error)[:240]))
    polls = []
    page.on("request",lambda r: polls.append(r.post_data_json) if r.url.endswith('/dash-panel/api') else None)
    page.goto(os.environ["TEST_URL"])
    if "--smoke" in sys.argv:
        page.get_by_text("未分组",exact=True).first.wait_for(timeout=12000)
        page.get_by_text("开始使用",exact=True).first.wait_for(timeout=8000)
        page.keyboard.press("Escape")
        if not page.get_by_text("DSH Dash UI smoke test",exact=True).first.is_visible():
            page.get_by_text("未分组",exact=True).first.click(timeout=3000)
        page.get_by_text("DSH Dash UI smoke test",exact=True).first.click(timeout=3000)
    button = page.get_by_role("button",name="实验数据辅助分析",exact=True)
    expect(button).to_have_count(1,timeout=15000)
    if page.locator('.dp-tab-btn').count():
        expect(page.locator('.dp-tab-btn + .dash-panel-button')).to_have_count(1)
    button.click()
    frame = page.frame_locator('iframe[title="实验数据辅助分析"]')
    expect(frame.locator('#upload')).to_be_visible(timeout=60000)
    button.click()
    expect(page.locator('iframe[title="实验数据辅助分析"]')).to_have_count(1)
    if "--smoke" in sys.argv:
        host = next(f for f in page.frames if f.parent_frame)
        assert host.evaluate("""async raw => {
          const r = await fetch("analysis",{method:"POST",headers:{"X-Filename":"smoke.acmi"},body:raw})
          return (await r.text()).includes("history_id")
        }""",SAMPLE.decode())
        expect(frame.locator('#report')).to_be_visible(timeout=10000)
        expect(frame.locator('#chart .js-plotly-plot')).to_be_visible(timeout=10000)
        frame.locator('#history-toggle').click()
        expect(frame.locator('#history-list')).to_contain_text("smoke.acmi")
        frame.locator('.history-row button').first.click()
        expect(frame.locator('#percentage')).to_have_text("100%")
        print("frame", page.locator('iframe[title="实验数据辅助分析"]').bounding_box())
        assert any(r.get('op')=='poll' for r in polls), 'No active session polling for chat actions'
    print('Harness sidebar OK')
    browser.close()

