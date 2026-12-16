"""Exercise the actual Cordis tool handler and its Dash frame, without a model account."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
from playwright.sync_api import sync_playwright, expect
from test_bridge import SAMPLE

driver = """
import { apply } from './lib/index.js'
import { Readable } from 'node:stream'
import { createInterface } from 'node:readline'
const session = {id:'demo',header:{cwd:process.env.DSH_HOME}}
const close = []
let tool, api
apply({sessions:{get:()=>session},tools:{register:t=>tool=t},effect:f=>close.push(f()),
       webServer:{register:r=>{api=r.handler}}})
for await (const line of createInterface({input:process.stdin})) {
  const args = JSON.parse(line)
  if (args.op) {
    const req = Object.assign(Readable.from([line]),{method:'POST',headers:{'x-dash-panel':'1'}})
    await api(req,{setHeader(){},end:x=>console.log(x)})
  } else console.log(await tool.execute(args,{agent:{session}}))
}
for(const f of close) f?.()
"""
with TemporaryDirectory() as folder, sync_playwright() as pw:
    (Path(folder)/"chat.acmi").write_bytes(SAMPLE)
    proc = subprocess.Popen(["node","--input-type=module","-e",driver],cwd=Path(__file__).resolve().parents[1],
                            env=dict(os.environ,DSH_HOME=folder),stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE,text=True,encoding="utf-8")
    def send(**cmd):
        print(json.dumps(cmd),file=proc.stdin,flush=True)
        return json.loads(proc.stdout.readline())
    try:
        item = send(action='load',path='chat.acmi')
        assert send(op='poll',sessionId='wrong')['open'] is False
        first = send(op='poll',sessionId='demo')
        assert first['open'] and send(op='poll',sessionId='demo')['open'], 'Lost request before sidebar opened'
        send(op='ack',sessionId='demo',requestId=first['requestId'])
        assert not send(op='poll',sessionId='demo')['open']
        assert send(action='summary')['points']==3
        browser = pw.chromium.launch(channel='msedge',headless=True)
        page = browser.new_page(viewport={'width':510,'height':820})
        page.goto(send(op='connect',sessionId='demo')['url'])
        expect(page.locator('#report')).to_be_visible(timeout=15000)
        send(action='chart',group='A01',metric='高度 (m)',view='bar',start=1,end=2)
        expect(page.locator('#reset-time')).to_be_visible(timeout=8000)
        page.wait_for_function("""() => {
           const series=document.querySelector('#chart .js-plotly-plot')?.data?.[0]
           return series?.type==='bar' && series.y.length===2
        }""",timeout=8000)
        page.locator('#reset-time').click()
        page.wait_for_function("() => document.querySelector('#chart .js-plotly-plot').data[0].y.length===3")
        assert send(action='restore',id=item['history_id'])['points']==3
        with page.expect_file_chooser(timeout=3000) as picker:
            page.locator('#upload').click()
        picker.value.set_files(str(Path(folder)/'chat.acmi'))
        expect(page.locator('#filename')).to_have_text('chat.acmi')
        page.locator('#cancel').click()
        send(action='request_delete',id=item['history_id'])
        dialog = page.get_by_role('dialog')
        expect(dialog).to_contain_text('原文件保留')
        page.keyboard.press('Escape')
        expect(dialog).to_have_count(0)
        assert len(send(action='history'))==1
        page.locator('#history-toggle').click()
        page.locator('.history-delete').first.click()
        dialog.get_by_text('确认删除').click()
        expect(page.locator('#history-status')).to_have_text('暂无历史数据')
        assert (Path(folder)/'chat.acmi').read_bytes()==SAMPLE
        with page.expect_file_chooser(timeout=3000):
            page.locator('#choose-file').click()
        browser.close()
        print("Tool → file → open → summary → chart → time range → reset → restore OK")
    finally:
        proc.stdin.close()
        assert proc.wait(timeout=8) == 0
