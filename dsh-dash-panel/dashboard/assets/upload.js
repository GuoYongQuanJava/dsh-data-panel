// Keep the chosen File in the browser until the user confirms.
(() => {
    const el = id => document.getElementById(id);
    let file = null;
    let active = null;
    let currentId = null;
    let menuVersion = 0;

    function menu(open) {
        ++menuVersion;
        el("history-panel").hidden = !open;
        el("history-toggle").setAttribute("aria-expanded", String(open));
        if (open) refreshHistory(menuVersion);
    }

    async function refreshHistory(version) {
        const list = el("history-list"), note = el("history-status");
        list.replaceChildren();
        note.textContent = "正在读取…";
        try {
            const response = await fetch("history", {cache:"no-store"});
            const entries = await response.json();
            if (version !== menuVersion) return;
            if (!response.ok) throw new Error(entries.error);
            note.textContent = entries.length ? "共 " + entries.length + " 条 · 仅保存在本机" : "暂无历史数据";
            for (const entry of entries) {
                const row = document.createElement("div");
                row.className = "history-row";
                row.classList.toggle("current", entry.id === currentId);
                const open = document.createElement("button");
                const name = document.createElement("span"), time = document.createElement("time");
                name.textContent = entry.filename;
                name.title = entry.filename;
                time.dateTime = entry.uploaded_at;
                time.textContent = new Date(entry.uploaded_at).toLocaleString("sv-SE");
                open.append(name, time);
                open.onclick = () => {
                    if (active) return;
                    menu(false);
                    reset();
                    el("filename").textContent = entry.filename;
                    el("filesize").textContent = "上传于 " + time.textContent;
                    el("transfer").hidden = false;
                    el("cancel").textContent = "取消";
                    start(entry.id);
                };
                const remove = document.createElement("button");
                remove.className = "history-delete";
                remove.textContent = "删除";
                remove.setAttribute("aria-label","删除 " + entry.filename + " " + time.textContent);
                remove.onclick = async () => {
                    if (active) return;
                    row.inert = true;
                    try {
                        const reply = await fetch("history/" + entry.id, {method:"DELETE"});
                        const result = await reply.json();
                        if (!reply.ok) throw new Error(result.error);
                        row.inert = false;
                        if (!result.deleted) return;
                        if (currentId === entry.id) {
                            currentId = null;
                            if (!file && !active) reset();
                            window.dash_clientside.set_props("imported", {data:{clear:true}});
                        }
                        if (!el("history-panel").hidden) menu(true);
                    } catch (error) {
                        row.inert = false;
                        note.textContent = error.message || "删除失败，请重试。";
                    }
                };
                row.append(open, remove);
                list.append(row);
            }
        } catch {
            if (version === menuVersion) note.textContent = "历史数据读取失败，请重新打开。";
        }
    }

    function reset() {
        active?.abort();
        active = null;
        el("history-toggle").disabled = false;
        file = null;
        el("transfer").hidden = true;
    }

    function status(text, percent = null, failed = false) {
        el("stage").textContent = text;
        el("stage").classList.toggle("failed", failed);
        el("percentage").textContent = percent === null ? "" : percent + "%";
        el("progress").hidden = percent === null;
        el("progress").value = percent ?? 0;
    }

    function choose(next) {
        if (!next) return;
        reset();
        file = next;
        el("filename").textContent = file.name;
        el("filesize").textContent = file.size < 1024 ? file.size + " B" :
            (file.size / 1024).toLocaleString("zh-CN", {maximumFractionDigits:1}) + " KB";
        el("transfer").hidden = false;
        el("replace").hidden = false;
        el("cancel").textContent = "取消";
        const error = !/\.acmi$/i.test(file.name) ? "请选择 .acmi 文件。" :
            file.size === 0 || file.size > 32 * 1024 ** 2 ? "文件为空或超过 32 MiB。" : "";
        el("start").hidden = Boolean(error);
        status(error || (file.ticket ? "点击开始分析后保存历史，删除时将提示回收原文件。" : "开始分析时请在弹窗中选择拖入的原件以关联路径。取消选择将只保存副本。"), null, Boolean(error));
    }

    async function start(historyId = null) {
        if ((!file && !historyId) || active) return;
        menu(false);
        el("history-toggle").disabled = true;
        const job = new AbortController();
        active = job;
        el("start").hidden = true;
        el("replace").hidden = true;
        status(historyId ? "正在读取历史数据" : "正在上传文件", 0);
        try {
            const response = historyId ? await fetch("history/" + historyId, {
                method:"POST", signal:job.signal
            }) : file.ticket ? await fetch("selected", {
                method:"POST", signal:job.signal, headers:{"Content-Type":"application/json"},
                body:JSON.stringify({ticket:file.ticket})
            }) : await fetch("analysis", {
                method: "POST", body: file, signal: job.signal,
                headers: {"X-Link-Original":"yes", "X-Filename": encodeURIComponent(file.name), "Content-Type":"application/octet-stream"}
            });
            if (!response.ok) throw new Error((await response.json()).error || "无法加载，请重新选择文件。");
            const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
            let pending = "";
            while (true) {
                const {done, value} = await reader.read();
                if (active !== job) return;
                if (done) throw new Error("分析连接已中断，请重试。");
                const lines = (pending + value).split("\n");
                pending = lines.pop();
                for (const line of lines) {
                    const event = JSON.parse(line);
                    if (event.error) throw new Error(event.error);
                    status(event.stage, event.percent);
                    if (event.key) {
                        currentId = event.history_id;
                        activeKey = event.key;
                        interval(null);
                        window.dash_clientside.set_props("imported", {data:{key:event.key}});
                        file = null;
                        active = null;
                        el("cancel").textContent = "关闭";
                        return;
                    }
                }
            }
        } catch (error) {
            if (active !== job) return;
            active = null;
            status("分析失败 · " + error.message, null, true);
            el("start").hidden = Boolean(historyId);
            el("replace").hidden = false;
        } finally {
            if (!active) el("history-toggle").disabled = false;
        }
    }


    document.addEventListener("click", e => {
        if (!el("history-panel")) return;
        if (!e.target.closest("#history-menu")) menu(false);
        const button = e.target.closest("button");
        if (!button) return;
        if (button.id === "history-toggle") menu(el("history-panel").hidden);
        if (["upload", "replace", "choose-file"].includes(button.id)) pick();
        if (button.id === "start") start();
        if (button.id === "cancel") reset();
    });
    document.addEventListener("keydown", e => {
        if (e.key === "Escape" && el("history-panel") && !el("history-panel").hidden) {
            menu(false);
            el("history-toggle").focus();
        }
    });
    for (const type of ["dragover","drop"]) {
        document.addEventListener(type, e => {
            if (!e.target.closest("#upload, #transfer, #welcome")) return;
            e.preventDefault();
            if (type === "drop") choose(e.dataTransfer.files[0]);
        });
    }

    let activeKey = null, revision = -1, picking = false;
    async function pick() {
        if (picking || active) return;
        picking = true;
        try {
            const result = await (await fetch("pick",{method:"POST"})).json();
            if (result.error) throw new Error(result.error);
            if (result.ticket) choose(result);
        } catch (error) {
            alert("选择文件失败 · " + error.message);
        } finally { picking = false; }
    }

    function set(id, props) {
        window.dash_clientside.set_props(id, props);
    }
    function interval(bounds) {
        set("interval", {data:bounds});
        el("reset-time").hidden = !bounds;
        if (bounds) el("reset-time").textContent = bounds.join(" – ") + " 秒 · 恢复全部时间";
    }
    document.addEventListener("click", event => {
        if (event.target.id === "reset-time") interval(null);
    });

    // Only apply each model change once. Manual selections stay live between commands.
    async function sync() {
        try {
            if (active || !el("history-panel") || !window.dash_clientside?.set_props) return;
            const state = await (await fetch("state")).json();
            if (active) return;
            if (state.pending) {
                const resp = await fetch("history/"+state.pending,{method:"DELETE"});
                const result = await resp.json();
                if (!resp.ok) alert(result.error || "删除失败");
                if (!el("history-panel").hidden) menu(true);
                return;
            }
            if (state.revision === revision) return;
            if (state.key !== activeKey) {
                currentId = state.history_id;
                activeKey = state.key;
                interval(null);
                set("imported", {data:activeKey ? {key:activeKey} : {clear:true}});
                if (activeKey) return;
            }
            if (activeKey && document.querySelector("[data-report-key]")?.dataset.reportKey !== activeKey) return;
            const chart = state.chart;
            if (activeKey && Object.keys(chart).length) {
                for (const id of ["group","metric","view"]) {
                    if (id in chart) set(id,{value:chart[id]});
                }
                interval(chart.interval || null);
                el("chart-title").scrollIntoView({block:"start"});
            }
            revision = state.revision;
        } catch {
            // The embedding component reconnects when the service is replaced.
        } finally {
            setTimeout(sync, 900);
        }
    }
    sync();
})();

