// electron render.cjs <in.json> <out folder>: each window as a picture and as the list a helper would read.
const { app, BrowserWindow } = require("electron"), fs = require("node:fs"), path = require("node:path");
const read = () => {
  const out = [], ids = new Map(), W = innerWidth, H = innerHeight;
  const roles = { BUTTON: "AXButton", INPUT: "AXTextField", TEXTAREA: "AXTextArea", H2: "AXHeading", H3: "AXHeading", TABLE: "AXTable", TR: "AXRow", TD: "AXCell", TH: "AXCell" };
  const add = (role, box, over, parent) => { const id = `e${out.length}`; out.push({ id, role, label: null, value: null, enabled: true, secure: false, clipped: false, parent,
    frame: { x: Math.round(box.x), y: Math.round(box.y), width: Math.round(box.width), height: Math.round(box.height) }, ...over }); return id; };
  const root = add("AXWindow", { x: 0, y: 0, width: W, height: H }, { label: document.title }, null), targets = {};
  const walk = (node, parent) => { for (const child of node.childNodes) {
    if (child.nodeType === 3) { const text = child.textContent.replace(/\s+/g, " ").trim(); if (!text) continue;
      const range = document.createRange(); range.selectNodeContents(child); add("AXStaticText", range.getBoundingClientRect(), { value: text }, parent); continue; }
    if (child.nodeType !== 1 || ["STYLE", "svg", "SCRIPT"].includes(child.tagName)) continue;
    const role = roles[child.tagName]; let own = parent;
    if (role) { const isField = role.startsWith("AXText"); own = add(role, child.getBoundingClientRect(),
      isField ? { label: child.placeholder || null, value: child.value } : { label: role === "AXButton" ? child.innerText.trim() || null : null }, parent);
      if (child.dataset.t) targets[child.dataset.t] = own; if (isField || role === "AXButton") continue; }
    walk(child, own); } };
  walk(document.body, root); return { elements: out, targets };
};
app.disableHardwareAcceleration();
app.whenReady().then(async () => {
  const [input, folder] = process.argv.slice(-2), windows = JSON.parse(fs.readFileSync(input, "utf8"));
  const view = new BrowserWindow({ width: 1000, height: 700, show: false, useContentSize: true, webPreferences: { offscreen: true } });
  for (const { id, title, html, targets } of windows) {
    const file = path.join(folder, `${id}.html`); fs.writeFileSync(file, `<!doctype html><meta charset="utf-8"><title>${title}</title>${html}`);
    await view.loadFile(file); const seen = await view.webContents.executeJavaScript(`(${read})()`);
    fs.writeFileSync(path.join(folder, `${id}.json`), JSON.stringify(seen));
    for (const target of targets) {
      const isKey = target.startsWith("key:"), name = target.replace("key:", "");
      // Only the control is marked; for a key the field has the cursor and nothing is marked.
      await view.webContents.executeJavaScript(`(()=>{document.querySelector('#ring')?.remove();const e=document.querySelector('[data-t="${name}"]');document.activeElement?.blur();
        if(${isKey}){e.focus();e.style.outline='2px solid #4a90ff';return;}e.style.outline='';const b=e.getBoundingClientRect(),r=document.createElement('div');r.id='ring';
        r.style.cssText='position:absolute;pointer-events:none;border:3px solid #f0f;border-radius:10px;left:'+(b.x-6)+'px;top:'+(b.y-6)+'px;width:'+(b.width+12)+'px;height:'+(b.height+12)+'px';document.body.append(r);})()`);
      await new Promise(done => setTimeout(done, 120));
      fs.writeFileSync(path.join(folder, `${id}-${target.replace(":", "_")}.png`), (await view.webContents.capturePage()).resize({ width: 1000 }).toPNG());
      await view.webContents.executeJavaScript(`document.querySelector('[data-t="${name}"]').style.outline=''`);
    }
  }
  app.exit(0);
});
