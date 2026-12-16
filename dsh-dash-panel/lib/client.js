window.__ModuleLoader__.load({
  id: "dsh-dash-panel",
  factory: require => {
    const React = require("react")
    const h = React.createElement
    const kind = "dash-panel-board"
    const title = "实验数据辅助分析"

    async function api(op,sessionId,requestId) {
      const response = await fetch("/dash-panel/api", {
        method:"POST", headers:{"Content-Type":"application/json","X-Dash-Panel":"1"},
        body:JSON.stringify({op,sessionId,requestId})
      })
      const result = await response.json()
      if (!response.ok) throw Error(result.error || "服务连接失败")
      return result
    }

    function View({sessionId}) {
      const [state,setState] = React.useState({})
      const [version,retry] = React.useState(0)
      React.useEffect(() => {
        let stopped = false, timer
        async function connect() {
          try {
            const {url} = await api("connect",sessionId)
            if (stopped) return
            setState({sessionId,url})
            timer = setTimeout(connect,30000)
          } catch (err) {
            if (!stopped) setState({sessionId,error:err.message})
          }
        }
        if (sessionId) connect()
        return () => { stopped = true; clearTimeout(timer) }
      }, [sessionId,version])
      if (state.sessionId === sessionId && state.url) {
        return h("iframe",{key:state.url,src:state.url,title,referrerPolicy:"no-referrer",
          style:{border:0,width:"100%",height:"100%",minHeight:300,display:"block",flex:"1 1 auto"}})
      }
      const error = state.sessionId === sessionId && state.error
      return h("div",{style:{padding:24,fontSize:14,lineHeight:1.8,overflowWrap:"anywhere"}},
        !sessionId ? "请先选择一个会话。" : error || "正在启动本地分析服务，首次打开会解压离线环境…",
        error && h("button",{onClick:()=>{setState({});retry(x=>x+1)}},"重试"))
    }

    function apply(ctx) {
      let sidebar
      ctx.inject(["sidebarRight"],sub => {
        sidebar = sub.sidebarRight
        sub.effect(()=>()=>{sidebar = null},"dash-panel: detach sidebar")
      })
      ctx.inject(["sidebarRightTabs"],sub => {
        sub.effect(()=>sub.sidebarRightTabs.register({id:kind,kind,title:()=>title,keepMounted:true}),
          "dash-panel: tab type")
      })
      ctx.slots.inject("sidebar.right.pane.tab",()=>ctx.slots.register({
        name:"sidebar.right.pane.tab",key:kind,inject:sessionId=>({sessionId})
      },View))

      ctx.effect(()=>{
        const css = document.createElement("style")
        css.textContent = `
          .dash-panel-button {
            flex:0 0 auto;align-self:flex-start;display:inline-flex;align-items:center;
            height:26px;margin:-5px 0 0 6px;padding:0 10px;border:1px solid transparent;
            border-radius:7px;background:transparent;color:var(--dsw-alias-label-secondary,#646a73);
            font:inherit;font-size:13px;line-height:16px;white-space:nowrap;cursor:pointer
          }
          .dash-panel-button:hover{background:var(--dsw-alias-bg-layer-3,#f2f3f5);color:var(--dsw-alias-label-primary,#1f2329)}
          .dash-panel-button:focus-visible{outline:2px solid var(--dsw-alias-brand-primary,#4d6bfe)}
        `
        document.head.append(css)
        function open() {
          if (!sidebar) return false
          sidebar.openTab(kind,{params:{}})
          return true
        }
        const previous = window.__dshOpenDashPanel
        window.__dshOpenDashPanel = open
        function sync() {
          for (const row of document.querySelectorAll("[data-conversation-tabs]")) {
            const panel = row.querySelector(".dp-tab-btn")
            let button = row.querySelector(".dash-panel-button")
            if (!button) {
              button = document.createElement("button")
              button.type = "button"
              button.className = "dash-panel-button"
              button.textContent = title
              button.onclick = event => {
                event.preventDefault()
                event.stopPropagation()
                if (!open()) window.alert("右侧栏尚未就绪，请稍后重试。")
              }
              row.append(button)
            }
            if (panel && panel.nextElementSibling !== button) panel.after(button)
          }
        }
        let timer, stopped = false, frame
        function active() {
          return sidebar?.mounted?.getSnapshot?.() || ctx.get("betterSidebar")?.getSnapshot?.()?.sessionId
        }
        async function poll() {
          try {
            const id = active()
            if (!sidebar || !id) return
            const pending = await api("poll",id)
            if (pending.open && !stopped && active() === id && open()) {
              await api("ack",id,pending.requestId)
            }
          } catch { /* Better Sidebar can mount later than the tab. */ }
          finally { if (!stopped) timer = setTimeout(poll,1500) }
        }
        const observer = new MutationObserver(()=>{
          if (!frame) frame = requestAnimationFrame(()=>{frame = null;sync()})
        })
        observer.observe(document.body,{childList:true,subtree:true})
        sync()
        poll()
        return ()=>{
          stopped = true
          clearTimeout(timer)
          cancelAnimationFrame(frame)
          observer.disconnect()
          css.remove()
          document.querySelectorAll(".dash-panel-button").forEach(el=>el.remove())
          if (window.__dshOpenDashPanel === open) {
            if (previous) window.__dshOpenDashPanel = previous
            else delete window.__dshOpenDashPanel
          }
        }
      },"dash-panel: conversation button")
    }
    return {apply,inject:["slots"]}
  }
})
