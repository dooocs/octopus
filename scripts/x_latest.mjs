// Runs via ego-browser nodejs. Only visible X pages, no session export or network interception.
// The launcher supplies JOB and SPACE as JSON values. User takeover always stops collection.
const existing = (await listTaskSpaces()).find(s => s.name === SPACE);
if (existing && ["user","agentDelegatedToUser"].includes(existing.ownership)) throw Error("space not available");
const task = existing ? await useTaskSpace(SPACE) : await createTaskSpace(SPACE);
const page = task.page("p1");
const start = Date.parse(JOB.start_at);
const end = Date.parse(JOB.end_at);
const allowed = JOB.targets.map(a => a.toLowerCase().replace(/^@/, ""));
const daily = JOB.kind !== "feed";
const byKeyword = JOB.kind === "keyword";
const expiry = Date.now() + JOB.seconds * 1000;
const stop = msg => { throw Error(msg); };
const deadline = () => { if (Date.now() > expiry) stop("time budget"); };

async function guard() {
  const fault = await page.evaluate(() => {
    if (location.hostname !== "x.com") return "unexpected host";
    if (location.pathname.startsWith("/i/flow/") || location.pathname.startsWith("/account/"))
      return "manual check";
    const text = document.body?.innerText || "";
    const dialogs = [...document.querySelectorAll('[role=dialog]')];
    const blockingDialog = dialogs.some(d => !/You.?re in control[\s\S]*Ads on X/i.test(d.innerText || ""));
    if (blockingDialog ||
        /rate limit exceeded|you are rate limited|verify you are human|unusual activity|超出频率|已达上限|请验证|验证你的身份|登录到 X/i.test(text))
      return "manual check";
    if (/something went wrong|try reloading|出错了|请重新加载/i.test(text)) return "page failure";
    if (!document.querySelector('a[href="/home"]')) {
      const loginUi = !!document.querySelector('a[href="/login"], a[href="/i/flow/login"], [data-testid="loginButton"], [data-testid="login"]') ||
        /sign in to x|log in to x|don.?t miss what.?s happening/i.test(text);
      return loginUi ? "signed out" : "page failure";
    }
    return "";
  });
  if (fault) stop(fault);
}

async function openAndGuard(url, waitFn, waitArg, timeout) {
  for (let attempt = 0; attempt < 2; attempt++) {
    deadline();
    await page.goto(url);
    await page.waitForFunction(waitFn, waitArg, {timeout}).catch(() => {});
    try {
      await guard();
      return;
    } catch (err) {
      if (err.message !== "page failure" || attempt === 1) throw err;
      await new Promise(resolve => setTimeout(resolve, 1500));
    }
  }
}

async function read(id) {
  return page.evaluate(target => {
    const upgradePhoto = src => src.replace(/([?&]name=)(?:small|360x360|240x240)\b/, "$1large");
    const rows = [];
    for (const card of document.querySelectorAll("article")) {
      if (card.parentElement.closest("article")) continue;
      const times = [...card.querySelectorAll("a time")].filter(t => t.closest("article") === card);
      const time = times.find(t => {
        const parts = t.closest("a").pathname.split("/");
        return parts[2] === "status" && (!target || parts[3] === target);
      });
      if (!time) continue;
      const [, handle,, id] = time.closest("a").pathname.split("/");
      const own = node => !node.closest('div[role="link"]') && node.closest("article") === card;
      const body = [...card.querySelectorAll('[data-testid="tweetText"]')].find(own);
      let text = body?.innerText ?? "";
      for (const a of body?.querySelectorAll("a") || []) {
        if (a.innerText && a.href.startsWith("https://")) {
          const label = a.innerText.replaceAll("\n", "");
          text = text.replace(a.innerText, label.startsWith("https://") && !label.includes("…") ? label : a.href);
        }
      }
      const counts = [...card.querySelectorAll('[role=group]')].filter(own)
        .map(n => n.getAttribute("aria-label") || "").join(" ");
      const metric = pattern => Number((counts.match(pattern)?.[1] || "0").replaceAll(",", ""));
      const photos = [...new Set([...card.querySelectorAll('img[src^="https://pbs.twimg.com/media/"]')]
        .filter(own).map(img => upgradePhoto(img.src)))];
      const videoPosters = new Set();
      for (const v of [...card.querySelectorAll('video[poster^="https://pbs.twimg.com/"]')].filter(own)) {
        if (v.poster) videoPosters.add(v.poster);
      }
      for (const img of [...card.querySelectorAll('[data-testid="videoPlayer"] img[src^="https://pbs.twimg.com/"], [data-testid="videoComponent"] img[src^="https://pbs.twimg.com/"]')].filter(own)) {
        if (img.src) videoPosters.add(img.src);
      }
      const videos = [...videoPosters];
      const avatar = card.querySelector('img[src^="https://pbs.twimg.com/profile_images/"]')?.src || "";
      const quote = !!card.querySelector('article,div[role="link"] time') ||
        [...(body?.querySelectorAll('a') || [])].some(l => /https?:\/\/(x|twitter)\.com\/\w+\/status\//.test(l.innerText));
      rows.push({id, handle, at: time.dateTime, text, lang: body?.lang || "", avatar, photos, videos,
        name: card.querySelector('[data-testid="User-Name"]')?.innerText.split("\n")[0] || handle,
        kind: quote ? "quote" : "original",
        truncated: [...card.querySelectorAll('[data-testid="tweet-text-show-more-link"]')].some(own),
        video: [...card.querySelectorAll('video,[data-testid="videoPlayer"]')].some(own),
        like: metric(/([\d,]+)\s*(?:likes?\b|次喜欢|个赞|次点赞)/i),
        reply: metric(/([\d,]+)\s*(?:repl(?:y|ies)\b|条回复)/i),
        retweet: metric(/([\d,]+)\s*(?:reposts?\b|次转帖|次转发)/i),
        view: metric(/([\d,]+)\s*(?:views?\b|次查看|次浏览)/i),
        countsKnown: !!counts && /likes?|replies|views?|赞|喜欢|浏览|查看/i.test(counts),
        advertised: !!card.querySelector('[data-testid="placementTracking"]')});
    }
    return rows;
  }, id);
}

async function search(query) {
  deadline();
  const url = "https://x.com/search?q=" + encodeURIComponent(query) + "&src=typed_query&f=live";
  await openAndGuard(
    url,
    () => !!document.querySelector("article time, [role=dialog]") ||
      /No results for|未找到.*结果|rate limit|something went wrong/i.test(document.body.innerText),
    undefined,
    12000
  );
  const current = await page.evaluate(() => ({
    latest: [...document.querySelectorAll('[role=tab][aria-selected=true]')].some(tab =>
      /^(Latest|最新)$/.test(tab.innerText.trim())),
    query: new URL(location.href).searchParams.get("q")
  }));
  if (!current.latest || current.query !== query) stop("wrong search");
  const found = new Map();
  let previous = Infinity;
  const seen = new Set();
  for (let turn=0; turn<JOB.max_pages; turn++) {
    deadline();
    await guard();
    const rows = await read(null);
    if (!rows.length) {
      // Only a signed-in Latest search with an explicit empty state can certify zero results.
      if (!turn && await page.evaluate(() => /No results for|未找到.*结果/i.test(document.body.innerText))) return [];
      stop("no verifiable time boundary");
    }
    let crossed = false;
    for (const row of rows) {
      if (row.advertised || seen.has(row.id)) continue;
      seen.add(row.id);
      const when = Date.parse(row.at);
      if (!Number.isFinite(when) || when > previous + 180000) stop("unordered results");
      if (!byKeyword && !allowed.includes(row.handle.toLowerCase())) stop("wrong account");
      previous = Math.min(previous, when);
      if (when < start) { crossed = true; continue; }
      if (when < end) found.set(row.id, row);
    }
    if (crossed) return [...found.values()];
    const last = rows.at(-1).id;
    await page.mouse.move(380, 430, {label:"Read next search results"});
    await page.mouse.wheel(0, 1400, {label:"Read next search results"});
    // Never infer exhaustion from an unchanging or detached virtual list.
    await page.waitForFunction(id => {
      const t = [...document.querySelectorAll("article a time")].at(-1);
      return t && t.closest("a").pathname.split("/")[3] !== id;
    }, last, {timeout:1800}).catch(() => {});
  }
  stop("page cap");
}

async function detail(row, thread) {
  deadline();
  if (!/^\w{1,15}$/.test(row.handle) || !/^\d+$/.test(row.id)) stop("invalid permalink");
  await openAndGuard(
    "https://x.com/" + row.handle + "/status/" + row.id,
    id => [...document.querySelectorAll("article a time")]
      .some(t => t.closest("a").pathname.split("/")[3] === id),
    row.id,
    10000
  );
  const full = (await read(row.id)).find(r=>r.id === row.id);
  if (!full || full.handle !== row.handle || full.truncated || full.at !== row.at) stop("incomplete detail");
  if (thread) {
    const chain = (await read(null)).map(r=>({id:r.id,handle:r.handle}));
    const before = chain.slice(0, chain.findIndex(r=>r.id===row.id));
    if (!before.length || before.some(t=>t.handle.toLowerCase() !== row.handle.toLowerCase())) stop("unresolved thread");
    full.kind="thread_reply";
    full.parent=before.at(-1).id;
    full.root=before[0].id;
  }
  return full;
}

async function collect() {
  const output = new Map();
  const failed = new Set();
  for (const [index, query] of JOB.queries.entries()) {
    const rows = await search(query);
    for (let row of rows) {
      if (!daily && row.kind === "quote") continue;
      if (failed.has(row.handle.toLowerCase())) continue;
      try {
        if (row.truncated || index === 1) row=await detail(row, index===1);
        const hasMedia = (row.photos && row.photos.length) || (row.videos && row.videos.length);
        if (row.truncated || (!row.text && !hasMedia)) stop("missing body");
        if (daily && !row.countsKnown) stop("missing engagement");
      } catch (e) {
        if (byKeyword || !["incomplete detail","unresolved thread","missing body","missing engagement"]
            .includes(e.message)) throw e;
        failed.add(row.handle.toLowerCase());
        continue;
      }
      output.set(row.id,row);
    }
  }
  return {failed:[...failed], items:[...output.values()].filter(r=>!failed.has(r.handle.toLowerCase()))};
}
try {
  const result=await collect();
  console.log("OCTP_RESULT " + JSON.stringify({complete:true,...result}));
} catch (error) {
  const manual = ["manual check","signed out","unexpected host"].includes(error.message);
  if (manual) await task.handOff();
  console.log("OCTP_RESULT " + JSON.stringify({complete:false,manual,reason:
    ["page failure","wrong search","no verifiable time boundary","page cap","unordered results",
     "missing engagement","missing body","incomplete detail",
     "time budget","unresolved thread","wrong account"].includes(error.message) ? error.message : "browser unavailable",
    detail: String(error && error.message || "").slice(0, 120)}));
}
