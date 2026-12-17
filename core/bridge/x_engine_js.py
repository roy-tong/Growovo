"""DOM evaluation JavaScript snippets for Growovo X WebBridge engine."""

OPEN_REPLY = r"""(async () => {
  const PATH = %s;
  const SID = %s;
  const t0 = Date.now();
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const vis = e => e && e.getBoundingClientRect().height > 0;
  if (location.pathname !== PATH) {
    history.pushState({}, '', PATH);
    window.dispatchEvent(new PopStateEvent('popstate', {state: {}}));
  }
  let art = null;
  while (Date.now() - t0 < 8000) {
    art = Array.from(document.querySelectorAll('article')).find(a => (a.innerHTML || '').includes(SID));
    if (art) break;
    await sleep(50);
  }
  if (!art) return {ok: false, err: 'article not rendered', path: location.pathname};
  const artMs = Date.now() - t0;
  let clicks = 0, err = null;
  while (Date.now() - t0 < 15000) {
    const rb = Array.from(art.querySelectorAll('[data-testid="reply"]')).find(vis);
    if (!rb) { await sleep(60); continue; }
    rb.scrollIntoView({block: 'center'});
    await sleep(40);
    rb.click();
    clicks++;
    const tC = Date.now();
    while (Date.now() - tC < 3000) {
      if (Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"]')).find(vis)) {
        return {ok: true, artMs: artMs, totalMs: Date.now() - t0, clicks: clicks};
      }
      await sleep(40);
    }
    err = 'composer not open after click';
  }
  return {ok: false, err: err || 'no reply button in article', artMs: artMs, clicks: clicks};
})()"""

OPEN_COMPOSER = r"""(async () => {
  const t0 = Date.now();
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const vis = e => e && e.getBoundingClientRect().height > 0;
  const composer = () => Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"]')).find(vis);
  if (composer()) return {ok: true, already: true};
  for (let attempt = 0; attempt < 3; attempt++) {
    if (location.pathname !== '/home') {
      history.pushState({}, '', '/home');
      window.dispatchEvent(new PopStateEvent('popstate', {state: {}}));
    }
    const tA = Date.now();
    while (Date.now() - tA < 4000) {
      const b = document.querySelector('[data-testid="SideNav_NewTweet_Button"]');
      if (b) {
        b.click();
        const tC = Date.now();
        while (Date.now() - tC < 2500) {
          if (composer()) return {ok: true, openMs: Date.now() - t0, attempt: attempt + 1};
          await sleep(40);
        }
        break;
      }
      await sleep(50);
    }
    await sleep(500);
  }
  return {ok: false, err: 'compose modal did not open', ms: Date.now() - t0};
})()"""

READBACK = r"""(async () => {
  const PREFIXES = %s;
  const flat = s => (s || '').replace(/\s+/g, ' ').trim();
  const out = {};
  for (let round = 0; round < 4; round++) {
    for (const a of Array.from(document.querySelectorAll('article'))) {
      const link = a.querySelector('a[href*="/status/"]');
      if (!link) continue;
      const m = link.getAttribute('href').match(/\/status\/(\d+)/);
      if (!m) continue;
      const txt = flat(a.innerText);
      for (const p of PREFIXES) {
        if (!out[p.key] && txt.includes(flat(p.prefix))) out[p.key] = m[1];
      }
    }
    if (Object.keys(out).length >= PREFIXES.length) break;
    window.scrollBy(0, 1400);
    await new Promise(r => setTimeout(r, 400));
  }
  return {found: out, scanned: document.querySelectorAll('article').length};
})()"""

ROUTE = r"""(() => {
  const p = %s;
  if (location.pathname !== p) {
    history.pushState({}, '', p);
    window.dispatchEvent(new PopStateEvent('popstate', {state: {}}));
  }
  return location.pathname;
})()"""

STALE_MODAL = r"""(() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.height > 0 && r.width > 0; };
  const comp = () => Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"]')).filter(vis).length;
  const dialogs = Array.from(document.querySelectorAll('[role="dialog"]')).filter(vis);
  const st = {dialogs: dialogs.length, path: location.pathname, composer: comp()};
  if (st.dialogs && !st.composer) {
    const b = Array.from(document.querySelectorAll('[data-testid="app-bar-close"], [aria-label="Close"], [aria-label="关闭"]')).filter(vis);
    if (b.length) { b[0].click(); st.closed = true; }
  }
  if (location.pathname === '/compose/post' && !comp()) {
    history.pushState({}, '', '/home');
    window.dispatchEvent(new PopStateEvent('popstate', {state: {}}));
    st.routed = true;
  }
  return st;
})()"""

RELOAD_PAGE = "(() => { location.reload(); return {ok: true}; })()"

CLEAR_COMPOSER_DRY = r"""(() => {
  const tas = Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"]'))
    .filter(t => (t.innerText || '').trim().length > 0);
  for (const e of tas) { e.focus(); document.execCommand('selectAll'); document.execCommand('delete'); e.innerHTML = ''; }
  return tas.length;
})()"""

SCROLL_TIMELINE = "(() => { window.scrollBy(0, 1400); return {ok: true}; })()"

DISMISS_STRAY_DIALOG = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const confirm = document.querySelector('[data-testid="confirmationSheetConfirm"]');
  if (confirm && vis(confirm)) { confirm.click(); return {closed: 1, discarded: 1}; }
  const dlg = Array.from(document.querySelectorAll('[role="dialog"]')).filter(vis);
  if (!dlg.length) return {closed: 0};
  const x = Array.from(document.querySelectorAll('[data-testid="app-bar-close"],[aria-label="Close"],[aria-label="\u5173\u95ed"]')).filter(vis)[0];
  if (x) { x.click(); return {closed: 1}; }
  return {closed: 0};
})()"""

CLICK_REPLY_BTN = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const valOf = e => (!e ? '' : ((e.tagName === 'TEXTAREA' || e.tagName === 'INPUT') ? (e.value || '') : (e.innerText || '')));
  const boxes = Array.from(document.querySelectorAll(
    '[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]'
  )).filter(vis);
  if (boxes.length) {
    const b = boxes[boxes.length - 1];
    return {ok: true, pending: false, len: valOf(b).length};
  }
  const m = location.pathname.match(/\/status\/(\d+)/);
  const sid = m ? m[1] : '';
  const arts = Array.from(document.querySelectorAll('article'));
  let art = sid ? arts.find(a => (a.innerHTML || '').includes(sid)) : null;
  if (!art) art = document.querySelector('article[tabindex="-1"]') || arts[0];
  if (!art) return {ok: false, err: 'article not rendered'};
  const rb = Array.from(art.querySelectorAll('[data-testid="reply"]')).filter(vis)[0]
    || Array.from(art.querySelectorAll('button[aria-label]')).filter(vis).find(b => {
         const l = b.getAttribute('aria-label') || '';
         return (/\bReply\b/i.test(l) || /回复/.test(l)) && !/排序|Sort/i.test(l);
       });
  if (!rb) return {ok: false, err: 'no reply button'};
  rb.scrollIntoView({block: 'center'});
  rb.click();
  return {ok: true, pending: true, clicked: 1, len: 0};
})()"""

PAGE_SNAPSHOT = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const valOf = e => (!e ? '' : ((e.tagName === 'TEXTAREA' || e.tagName === 'INPUT') ? (e.value || '') : (e.innerText || '')));
  const bodyTxt = (document.body && document.body.innerText) || '';
  const col = document.querySelector('[data-testid="primaryColumn"], main');
  const colTxt = ((col || document.body) && (col || document.body).innerText) || '';
  const protectedView = /These posts are protected|This account is protected|approved followers|\u8fd9\u4e9b\u5e16\u5b50\u53d7\u5230\u4fdd\u62a4|\u6b64\u8d26\u53f7\u53d7\u5230\u4fdd\u62a4|\u6279\u51c6\u7684\u5173\u6ce8\u8005|\u7ecf\u6279\u51c6\u7684\u5173\u6ce8\u8005|\u82e5\u8981\u7533\u8bf7\u8bbf\u95ee\uff0c\u70b9\u51fb\u5173\u6ce8/i.test(bodyTxt);
  const gone = /This post is unavailable|This page doesn.t exist|Hmm\.\.\.this page|\u8be5\u5e16\u5b50\u4e0d\u53ef\u7528|\u6b64\u5e16\u4e0d\u53ef\u7528|Post unavailable/i.test(colTxt.slice(0, 1200));
  const box = Array.from(document.querySelectorAll(
    '[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]'
  )).filter(vis).slice(-1)[0];
  const toast = document.querySelector('[data-testid="toast"], [role="alert"]');
  const toastLink = toast ? toast.querySelector('a[href*="/status/"]') : null;
  const articles = Array.from(document.querySelectorAll('article')).slice(0, 40).map(a => {
    const links = Array.from(a.querySelectorAll('a[href*="/status/"]'));
    const link = links[0] || null;
    const href = link ? (link.getAttribute('href') || '') : '';
    const m = href.match(/\/status\/(\d+)/);
    const sids = Array.from(new Set(links.map(l => {
      const mm = (l.getAttribute('href') || '').match(/\/status\/(\d+)/);
      return mm ? mm[1] : '';
    }).filter(Boolean)));
    return {
      sid: m ? m[1] : '',
      sids: sids,
      href: href,
      fullHref: link ? link.href : '',
      text: (a.innerText || '').slice(0, 700),
      hasSidLink: sids.length > 0,
    };
  });
  return {
    pathname: location.pathname,
    origin: location.origin,
    protectedView: protectedView,
    gone: gone,
    primaryHead: colTxt.slice(0, 120),
    boxFound: !!box,
    boxLen: box ? valOf(box).length : 0,
    toastText: toast ? (toast.innerText || '').slice(0, 120) : '',
    toastHref: toastLink ? (toastLink.getAttribute('href') || '') : '',
    toastFullHref: toastLink ? toastLink.href : '',
    articles: articles,
  };
})()"""

READBACK_ONE = r"""(() => {
  const PREFIXES = %s;
  const flat = s => (s || '').replace(/\s+/g, ' ').trim();
  const out = {};
  for (const a of Array.from(document.querySelectorAll('article'))) {
    const link = a.querySelector('a[href*="/status/"]');
    if (!link) continue;
    const m = link.getAttribute('href').match(/\/status\/(\d+)/);
    if (!m) continue;
    const txt = flat(a.innerText);
    for (const p of PREFIXES) if (!out[p.key] && txt.includes(flat(p.prefix))) out[p.key] = m[1];
  }
  return {found: out, scanned: document.querySelectorAll('article').length};
})()"""

REPLY_FAST = r"""(async () => {
  const PATH = %s, SID = %s, TEXT = %s, DUPE = %s, DRY = %s;
  const t0 = Date.now();
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const flat = s => (s || '').replace(/\\s+/g, ' ').trim();
  const boxes = () => Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]')).filter(vis);
  const valOf = e => (!e ? '' : ((e.tagName === 'TEXTAREA' || e.tagName === 'INPUT') ? (e.value || '') : (e.innerText || '')));
  const log = {steps: []};

  // 1. dismiss a stray compose shell left by an earlier run
  const dlg = Array.from(document.querySelectorAll('[role="dialog"]')).filter(vis);
  if (dlg.length) {
    const filled = boxes().some(b => (b.innerText || '').trim().length > 0);
    if (!filled) {
      const x = Array.from(document.querySelectorAll('[data-testid="app-bar-close"], [aria-label="Close"], [aria-label="\\u5173\\u95ed"]')).filter(vis)[0];
      if (x) { x.click(); log.steps.push('closed-stray'); await sleep(350); }
    }
  }

  // 2. route to the target (client-side; full nav is the caller's fallback)
  if (location.pathname !== PATH) {
    history.pushState({}, '', PATH);
    window.dispatchEvent(new PopStateEvent('popstate', {state: {}}));
  }
  let art = null;
  while (Date.now() - t0 < 8000) {
    art = Array.from(document.querySelectorAll('article')).find(a => (a.innerHTML || '').includes(SID));
    if (art) break;
    await sleep(50);
  }
  if (!art) return {ok: false, err: 'article not rendered', path: location.pathname};
  log.artMs = Date.now() - t0;

  // 3. dupe guard inside the thread
  if (DUPE) {
    const key = flat(DUPE).slice(0, 60);
    for (const a of Array.from(document.querySelectorAll('article'))) {
      if (flat(a.innerText).includes(key)) return {ok: false, err: 'dupe_in_thread', dupe: key};
    }
  }

  // 4. open, fill, send -- retry as a unit so a collapsed box is reopened
  let lastErr = null;
  for (let attempt = 1; attempt <= 3; attempt++) {
    let ta = boxes().slice(-1)[0];
    if (!ta) {
      const rb = Array.from(art.querySelectorAll('[data-testid="reply"]')).filter(vis)[0];
      if (!rb) { await sleep(200); lastErr = 'no reply button'; continue; }
      rb.scrollIntoView({block: 'center'});
      rb.click();
      log.steps.push('click' + attempt);
      const tC = Date.now();
      while (Date.now() - tC < 1500) {
        ta = boxes().slice(-1)[0];
        if (ta) break;
        await sleep(40);
      }
    }
    if (!ta) { lastErr = 'no composer after click'; continue; }

    ta.focus();
    const sel = window.getSelection();
    const rg = document.createRange();
    rg.selectNodeContents(ta);
    sel.removeAllRanges(); sel.addRange(rg);
    document.execCommand('delete');
    const dt = new DataTransfer();
    dt.setData('text/plain', TEXT);
    ta.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
    let got = 0;
    const tP = Date.now();
    while (Date.now() - tP < 2500) {
      got = (ta.innerText || '').length;
      if (got >= Math.min(TEXT.length, TEXT.length * 0.85)) break;
      await sleep(50);
    }
    if (!got) { lastErr = 'paste did not land'; await sleep(200); continue; }

    let btn = null, n = ta;
    for (let d = 0; d < 30 && n; d++) {
      const b = n.querySelector('[data-testid="tweetButtonInline"], [data-testid="tweetButton"]');
      if (b) { btn = b; break; }
      n = n.parentElement;
    }
    if (!btn) { lastErr = 'no send button'; await sleep(200); continue; }
    if (btn.getAttribute('aria-disabled') === 'true' || btn.disabled === true) {
      await sleep(250);
      if (btn.getAttribute('aria-disabled') === 'true' || btn.disabled === true) {
        lastErr = 'send button disabled'; continue;
      }
    }
    if (DRY) { ta.innerHTML = ''; return {ok: true, dry: true, len: got, attempt: attempt, log: log}; }
    btn.click();
    log.clickMs = Date.now() - t0;
    let cleared = false;
    const tS = Date.now();
    while (Date.now() - tS < 6000) {
      if (!document.body.contains(ta) || !(ta.innerText || '').length) { cleared = true; break; }
      await sleep(50);
    }
    return {ok: cleared, cleared: cleared, len: got, attempt: attempt, log: log};
  }
  return {ok: false, err: lastErr, log: log};
})()"""

OPEN_REPLY_NATIVE = r"""(async () => {
  const PATH = %s, SID = %s, DUPE = %s;
  const t0 = Date.now();
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const flat = s => (s || '').replace(/\s+/g, ' ').trim();
  const boxes = () => Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]')).filter(vis);
  const valOf = e => (!e ? '' : ((e.tagName === 'TEXTAREA' || e.tagName === 'INPUT') ? (e.value || '') : (e.innerText || '')));
  const log = {};
  const protectedView = /These posts are protected|This account is protected|approved followers|这些帖子受到保护|此账号受到保护|批准的关注者|经批准的关注者|若要申请访问，点击关注/i.test(document.body.innerText || '');
  if (protectedView) return {ok: false, err: 'protected_account', path: location.pathname, log};

  const dlg = Array.from(document.querySelectorAll('[role="dialog"]')).filter(vis);
  if (dlg.length) {
    const x = Array.from(document.querySelectorAll('[data-testid="app-bar-close"],[aria-label="Close"],[aria-label="\u5173\u95ed"]')).filter(vis)[0];
    if (x) { x.click(); log.stray = 1; await sleep(300); }
  }

  const here = SID && (document.body.innerText || '').includes(SID);
  if (location.pathname !== PATH || !here) {
    history.pushState({}, '', PATH);
    window.dispatchEvent(new PopStateEvent('popstate', {state: {}}));
  }
  const gone = () => {
    const col = document.querySelector('[data-testid="primaryColumn"]');
    const t = ((col || document.body).innerText || '').slice(0, 1200);
    return /This post is unavailable|This page doesn.t exist|Hmm\\.\\.\\.this page|该帖子不可用|此帖不可用|Post unavailable/i.test(t);
  };
  let art = null;
  while (Date.now() - t0 < 12000) {
    art = Array.from(document.querySelectorAll('article')).find(a => (a.innerHTML || '').includes(SID));
    if (art) break;
    if (Date.now() - t0 > 1500 && gone()) {
      return {ok: false, err: 'post gone', path: location.pathname, log};
    }
    await sleep(50);
  }
  if (!art) return {ok: false, err: 'article not rendered', path: location.pathname, log};
  log.artMs = Date.now() - t0;

  if (DUPE) {
    const key = flat(DUPE).slice(0, 60);
    for (const a of Array.from(document.querySelectorAll('article'))) {
      if (flat(a.innerText).includes(key)) return {ok: false, err: 'dupe_in_thread', dupe: key};
    }
  }

  // A hidden tab throttles setTimeout hard, so no in-page wait for the box:
  // click Reply and hand the wait to the Python caller, which polls BOX.
  const box = boxes().slice(-1)[0];
  if (!box) {
    const rb = Array.from(art.querySelectorAll('[data-testid="reply"]')).filter(vis)[0]
      || Array.from(art.querySelectorAll('button[aria-label]')).filter(vis).find(b => {
           const l = b.getAttribute('aria-label') || '';
           return (/\bReply\b/i.test(l) || /回复/.test(l)) && !/排序|Sort/i.test(l);
         });
    if (!rb) return {ok: false, err: 'no reply button', log};
    rb.scrollIntoView({block: 'center'});
    rb.click();
    log.clicked = 1;
  }
  log.boxMs = Date.now() - t0;
  log.replyTo = (document.querySelector('[data-testid="primaryColumn"], main') || document.body).innerText.slice(0, 120);
  return {ok: true, log: log, pending: !box, len: box ? valOf(box).length : 0};
})()"""

BOX = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const flat = s => (s || '').replace(/\s+/g, ' ').trim();
  const valOf = e => (!e ? '' : ((e.tagName === 'TEXTAREA' || e.tagName === 'INPUT') ? (e.value || '') : (e.innerText || '')));
  const b = Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]')).filter(vis).slice(-1)[0];
  return b ? {found: true, inDialog: !!b.closest('[role="dialog"]'), tag: b.tagName, len: valOf(b).length, flatLen: flat(valOf(b)).length} : {found: false};
})()"""

AFTER_SEND = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const flat = s => (s || '').replace(/\s+/g, ' ').trim();
  const valOf = e => (!e ? '' : ((e.tagName === 'TEXTAREA' || e.tagName === 'INPUT') ? (e.value || '') : (e.innerText || '')));
  const b = Array.from(document.querySelectorAll('[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]')).filter(vis).slice(-1)[0];
  const arts = Array.from(document.querySelectorAll('article'));
  const head = flat(%s);
  const hit = arts.filter(a => flat(a.innerText).includes(head)).length;
  return {box: !!b, len: b ? valOf(b).length : 0,
          articles: arts.length, hit: hit,
          toast: ((document.querySelector('[data-testid="toast"], [role="alert"]') || {}).innerText || '').slice(0, 80)};
})()"""

CLICK_SEND = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const valOf = e => (!e ? '' : ((e.tagName === 'TEXTAREA' || e.tagName === 'INPUT') ? (e.value || '') : (e.innerText || '')));
  const scope = Array.from(document.querySelectorAll('[role="dialog"]')).filter(vis).slice(-1)[0] || document;
  const btn = Array.from(scope.querySelectorAll('[data-testid="tweetButton"],[data-testid="tweetButtonInline"]')).filter(vis).slice(-1)[0]
    || Array.from(scope.querySelectorAll('button')).filter(vis).filter(b => /^(Reply|Post|回复|发帖)$/i.test((b.innerText || '').trim())).slice(-1)[0];
  if (!btn) return {ok: false, err: 'no send button'};
  if (btn.getAttribute('aria-disabled') === 'true' || btn.disabled === true) return {ok: false, err: 'send disabled'};
  const box = Array.from(scope.querySelectorAll('[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]')).filter(vis).slice(-1)[0]
    || document.querySelector('[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]');
  const len = box ? valOf(box).length : 0;
  btn.click();
  return {ok: true, len: len, clickedAt: Date.now()};
})()"""

STATUS_IDS = r"""(() => Array.from(document.querySelectorAll('article a[href*="/status/"]'))
  .map(a => { const m = (a.getAttribute('href') || '').match(/\/status\/(\d+)/); return m ? m[1] : ''; })
  .filter(Boolean).slice(0, 40))()"""

STATUS_AFTER_SEND = r"""(() => {
  const EXCLUDE = %s;
  const PREFIX = %s;
  const flat = s => (s || '').replace(/\s+/g, ' ').trim();
  const sid = href => {
    const m = String(href || '').match(/\/status\/(\d+)/);
    return m ? m[1] : '';
  };
  const fresh = id => !!id && EXCLUDE.indexOf(id) < 0;
  const here = sid(location.pathname);
  if (fresh(here)) return {id: here, url: location.origin + location.pathname, source: 'location'};
  const toast = document.querySelector('[data-testid="toast"]');
  if (toast) {
    const link = toast.querySelector('a[href*="/status/"]');
    const id = sid(link ? link.getAttribute('href') : '');
    if (fresh(id)) return {id: id, url: link.href, source: 'toast'};
  }
  const head = flat(PREFIX).slice(0, 60);
  if (head) {
    for (const a of Array.from(document.querySelectorAll('article'))) {
      if (!flat(a.innerText).includes(head)) continue;
      const link = a.querySelector('a[href*="/status/"]');
      const id = sid(link ? link.getAttribute('href') : '');
      if (fresh(id)) return {id: id, url: link.href, source: 'article'};
    }
  }
  return {id: '', url: '', source: ''};
})()"""

CLEAR_BOX = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const selAll = '[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]';
  const b = Array.from(document.querySelectorAll(selAll)).filter(vis).slice(-1)[0]
         || document.querySelector(selAll);
  if (!b) return {ok: false, err: 'no box'};
  b.focus();
  if (b.tagName === 'TEXTAREA' || b.tagName === 'INPUT') {
    if ((b.value || '').length > 0) {
      b.setSelectionRange(0, b.value.length);
      document.execCommand('delete');
    }
    return {ok: true, len: (b.value || '').length};
  }
  const sel = window.getSelection();
  const rg = document.createRange();
  rg.selectNodeContents(b);
  sel.removeAllRanges();
  sel.addRange(rg);
  document.execCommand('delete');
  return {ok: true, len: (b.innerText || '').length};
})()"""

FOCUS_COMPOSER = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const dlgSel = '[role="dialog"] [data-testid="tweetTextarea_0"], [role="dialog"] [role="textbox"][contenteditable="true"], [role="dialog"] textarea[aria-multiline="true"], [role="dialog"] textarea[placeholder]';
  const anySel = '[data-testid="tweetTextarea_0"], [role="textbox"][contenteditable="true"], textarea[aria-multiline="true"], textarea[placeholder]';
  const dlg = Array.from(document.querySelectorAll(dlgSel)).filter(vis).slice(-1)[0];
  const b = dlg || Array.from(document.querySelectorAll(anySel)).filter(vis).slice(-1)[0]
         || document.querySelector(anySel);
  if (!b) return {ok: false, err: 'no box'};
  b.scrollIntoView({block: 'center'});
  b.click();
  b.focus();
  if (b.tagName === 'TEXTAREA' || b.tagName === 'INPUT') {
    if ((b.value || '').length > 0) {
      b.setSelectionRange(0, b.value.length);
      document.execCommand('delete');
    }
    return {
      ok: true,
      focused: document.activeElement === b,
      inDialog: !!b.closest('[role="dialog"]'),
      len: (b.value || '').length,
    };
  }
  const sel = window.getSelection();
  const rg = document.createRange();
  rg.selectNodeContents(b);
  sel.removeAllRanges();
  sel.addRange(rg);
  document.execCommand('delete');
  return {
    ok: true,
    focused: document.activeElement === b || b.contains(document.activeElement),
    inDialog: !!b.closest('[role="dialog"]'),
    len: (b.innerText || '').length,
  };
})()"""

MEDIA_STATE = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const scope = Array.from(document.querySelectorAll('[role="dialog"]')).filter(vis).slice(-1)[0] || document;
  const removeBtns = Array.from(scope.querySelectorAll('[data-testid="removeMediaButton"], [aria-label="Remove media"], [aria-label="移除媒体"]')).filter(vis);
  const imgs = Array.from(scope.querySelectorAll('[data-testid="attachments"] img, [data-testid="tweetPhoto"] img')).filter(vis);
  const videos = Array.from(scope.querySelectorAll('[data-testid="attachments"] video, [data-testid="videoComponent"]')).filter(vis);
  const progress = Array.from(scope.querySelectorAll('[data-testid="attachments"] [role="progressbar"], [aria-label*="Uploading"], [aria-label*="正在上传"]')).filter(vis);
  const fileInput = scope.querySelector('input[data-testid="fileInput"]') || document.querySelector('input[data-testid="fileInput"]');
  const toast = document.querySelector('[data-testid="toast"]');
  return {
    attachedCount: Math.max(removeBtns.length, imgs.length + videos.length),
    images: imgs.length,
    videos: videos.length,
    uploading: progress.length > 0,
    hasFileInput: !!fileInput,
    toast: toast ? (toast.innerText || '').slice(0, 120) : '',
  };
})()"""

FOLLOW_STATE = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const follow = Array.from(document.querySelectorAll('button[data-testid$="-follow"]')).filter(vis)[0];
  const unfollow = Array.from(document.querySelectorAll('button[data-testid$="-unfollow"]')).filter(vis)[0];
  return {
    pathname: location.pathname,
    canFollow: !!follow,
    following: !!unfollow,
    login: /\/login|\/i\/flow\/login/i.test(location.pathname),
  };
})()"""

FOLLOW_CLICK = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const unfollow = Array.from(document.querySelectorAll('button[data-testid$="-unfollow"]')).filter(vis)[0];
  if (unfollow) return {ok: true, already: true};
  const follow = Array.from(document.querySelectorAll('button[data-testid$="-follow"]')).filter(vis)[0];
  if (!follow) return {ok: false, err: 'follow button not found'};
  follow.scrollIntoView({block: 'center'});
  follow.click();
  return {ok: true, clickedAt: Date.now()};
})()"""

LIKE_STATE = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const like = Array.from(document.querySelectorAll('[data-testid="like"]')).filter(vis)[0];
  const unlike = Array.from(document.querySelectorAll('[data-testid="unlike"]')).filter(vis)[0];
  return {
    pathname: location.pathname,
    canLike: !!like,
    liked: !!unlike,
    login: /\/login|\/i\/flow\/login/i.test(location.pathname),
  };
})()"""

LIKE_CLICK = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const unlike = Array.from(document.querySelectorAll('[data-testid="unlike"]')).filter(vis)[0];
  if (unlike) return {ok: true, already: true};
  const like = Array.from(document.querySelectorAll('[data-testid="like"]')).filter(vis)[0];
  if (!like) return {ok: false, err: 'like button not found'};
  like.scrollIntoView({block: 'center'});
  like.click();
  return {ok: true, clickedAt: Date.now()};
})()"""

CLICK_RETWEET_MENU = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const m = location.pathname.match(/\/status\/(\d+)/);
  const sid = m ? m[1] : '';
  const arts = Array.from(document.querySelectorAll('article'));
  let art = sid ? arts.find(a => (a.innerHTML || '').includes(sid)) : null;
  if (!art) art = document.querySelector('article[tabindex="-1"]') || arts[0];
  if (!art) return {ok: false, err: 'article not rendered'};
  const btn = Array.from(art.querySelectorAll('[data-testid="retweet"], [data-testid="unretweet"]')).filter(vis)[0];
  if (!btn) return {ok: false, err: 'no retweet button'};
  btn.scrollIntoView({block: 'center'});
  btn.click();
  return {ok: true, clicked: 1};
})()"""

CLICK_QUOTE_ITEM = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const menu = document.querySelector('[data-testid="Dropdown"], [role="menu"]');
  if (!menu || !vis(menu)) return {ok: false, err: 'dropdown not open'};
  const link = Array.from(menu.querySelectorAll('a[href="/compose/post"], [role="menuitem"]')).filter(vis).find(el => {
    const href = String(el.getAttribute('href') || '');
    const txt = String(el.innerText || '').trim().toLowerCase();
    return href === '/compose/post' || txt === 'quote' || txt.includes('quote') || txt.includes('引用');
  });
  if (!link) return {ok: false, err: 'quote item not found'};
  link.click();
  return {ok: true, clicked: 1, text: (link.innerText || '').trim().slice(0, 40)};
})()"""

QUOTE_STATE = r"""(() => {
  const vis = e => { const r = e && e.getBoundingClientRect(); return !!r && r.height > 0; };
  const dlg = Array.from(document.querySelectorAll('[role="dialog"]')).filter(vis).slice(-1)[0];
  const scope = dlg || document;
  const box = Array.from(scope.querySelectorAll('[data-testid="tweetTextarea_0"]')).filter(vis).slice(-1)[0];
  const hasQuoteCard = !!(
    scope.querySelector('[data-testid="attachments"] [role="link"]')
    || scope.querySelector('[data-testid="card.wrapper"]')
    || scope.querySelector('[data-testid="tweetPhoto"]')
    || (dlg && dlg.querySelector('a[href*="/status/"]'))
  );
  return {
    boxFound: !!box,
    inDialog: !!dlg,
    hasQuoteCard: hasQuoteCard,
    pathname: location.pathname,
  };
})()"""
