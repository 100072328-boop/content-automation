// Creator form selectors follow xpzouying/xiaohongshu-mcp (Apache-2.0).
// This connector uses Ego Lite, the project's approved queue, and a separate public read.
const CREATOR = "https://creator.xiaohongshu.com";
const PUBLIC = "https://www.xiaohongshu.com";
const MANAGER = "/new/note-manager";
const EDITOR = "/publish/publish";
const TITLE = 'input[placeholder*="填写标题"]';
const BODY = '[role="textbox"][contenteditable="true"]';
const PREVIEW = ".img-preview-area .pr";
const AI_LABEL = "笔记含AI合成内容";
const DECLARATION = '[aria-label="内容类型声明"] .d-select-content';
const SCOPE = ".permission-card-wrapper .d-select-content";
const PUBLISH_BUTTON = 'loc=role:button[name="发布"]';
const PUBLISH_CONTROL = 'xhs-publish-btn[is-publish="true"][submit-disabled="false"]:not([submit-loading="true"])';
const CARD = ".note-card__title";
const CARD_STATS = ".note-card__action-btn:has(img.note-card__action-btn-icon)";
const { createHash } = await import("node:crypto");
const fs = await import("node:fs/promises");
const { spawnSync } = await import("node:child_process");
const options = publishOptions;
const digest = (value) => createHash("sha256").update(value).digest("hex");

let task;
let clicked = false;
let phase = "BROWSER_OPEN";

async function account(page, path) {
  await page.waitForFunction(() => location.pathname === "/login"
    || Boolean(document.querySelector(".user-info .name-box")?.textContent.trim()), undefined, { timeout: 9000 });
  const identity = await page.evaluate((path) => {
    if (location.origin !== "https://creator.xiaohongshu.com" || location.pathname !== path) return null;
    const name = document.querySelector(".user-info .name-box")?.textContent.trim();
    const avatar = document.querySelector(".user-info .user_avatar")?.getAttribute("src");
    return name && avatar ? { name, avatar: new URL(avatar, location.href).pathname } : null;
  }, path);
  if (!identity) throw new Error("ACCOUNT_LOGIN_REQUIRED");
  const fingerprint = digest(JSON.stringify(identity));
  if (options.account && fingerprint !== options.account) throw new Error("ACCOUNT_MISMATCH");
  return { name: identity.name, browser_account: fingerprint };
}

async function editor(page, format) {
  await page.goto(CREATOR + EDITOR + "?from=menu&target=" + format, { timeout: 15000 });
  const identity = await account(page, EDITOR);
  const selector = format === "image"
    ? 'input[type="file"][accept*=".png"][multiple]'
    : 'input[type="file"][accept*=".mp4"]:not([multiple])';
  await page.waitForSelector(selector, { state: "attached", timeout: 12000 });
  return { identity, selector };
}

async function manager(page, title, {afterSubmit = false} = {}) {
  if (!afterSubmit) await page.goto(CREATOR + MANAGER, {timeout: 15000});
  await account(page, MANAGER);
  await page.waitForSelector('input[placeholder="搜索已发布的笔记"]', { state: "visible", timeout: 10000 });
  await page.waitForFunction(card => document.querySelector(card)
    || [...document.querySelectorAll(".no-content")].some(node => node.getClientRects().length
      && node.checkVisibility({checkVisibilityCSS: true})), CARD, {timeout: 12000});
  if (afterSubmit) {
    await page.waitForFunction(({card, title}) => [...document.querySelectorAll(card)]
      .some(node => node.innerText.trim() === title), {card: CARD, title}, {timeout: 10000}).catch(() => {});
  }
  return await page.evaluate(({title, card}) => {
    const visible = (node) => Boolean(node.getClientRects().length && node.checkVisibility({checkVisibilityCSS:true}));
    const clean = (value) => String(value || "").trim();
    const found = [...document.querySelectorAll("a[href]")].filter(visible).flatMap((anchor) => {
      const url = new URL(anchor.href);
      const id = /^\/(?:explore|discovery\/item)\/([a-f0-9]{24})$/.exec(url.pathname)?.[1];
      if (url.hostname !== "www.xiaohongshu.com" || !id) return [];
      return [{ id, title: clean(anchor.innerText) === title || clean(anchor.title) === title }];
    });
    const records = [...document.querySelectorAll(card)].filter(node => visible(node) && clean(node.innerText) === title)
      .map(node => {
        const panel = node.closest(".note-card");
        const lines = (panel?.innerText || "").split("\n").map(clean);
        if (lines.some(line => ["审核中", "待审核"].includes(line))) return "IN_REVIEW";
        if (lines.some(line => ["未通过", "审核未通过", "发布失败"].includes(line))) return "FAILED";
        return "ACCEPTED";
      });
    return { seen: [...new Set(found.map((item) => item.id))],
      matches: [...new Set(found.filter((item) => item.title).map((item) => item.id))], records };
  }, {title, card: CARD});
}

function workerSignal(command, value) {
  if (!options.gate) throw new Error("POLICY_GATE_REQUIRED");
  const check = spawnSync(options.gate.python,
    ["-B", "-m", "opsloop.xhs_publish", command, options.jobId, value],
    { cwd: options.gate.cwd, input: options.gate.token, encoding: "utf8", timeout: 20000 });
  if (check.status !== 0) {
    const code = /POLICY_BLOCK=([A-Z_]+)/.exec(check.stderr || "")?.[1];
    throw new Error(code || "POLICY_GATE_UNAVAILABLE");
  }
}

function progress(step) {
  phase = step;
  workerSignal("_progress", step);
}

async function control(page, selectors) {
  await page.waitForFunction((selectors) => [...document.querySelectorAll(selectors)]
    .filter((element) => element.getClientRects().length && element.checkVisibility({checkVisibilityCSS:true})).length === 1,
  selectors, { timeout: 14000 });
  return page.evaluate((selectors) => {
    const nodes = [...document.querySelectorAll(selectors)];
    const index = nodes.findIndex((element) =>
      element.getClientRects().length && element.checkVisibility({checkVisibilityCSS:true}));
    return selectors.split(",").length === 1 ? selectors + " >> nth=" + index
      : "loc=css::is(" + selectors + ") >> nth=" + index;
  }, selectors);
}

async function declareAI(page) {
  const selected = ({labels, expected}) => {
    const visible = [...document.querySelectorAll(labels)].filter(node =>
      node.getClientRects().length && node.checkVisibility({checkVisibilityCSS: true}));
    return visible.length === 1 && visible[0].innerText.trim() === expected;
  };
  const input = {labels: DECLARATION, expected: AI_LABEL};
  const current = await page.evaluate(selected, input);
  if (current) return;
  const optionIndexes = expected => [...document.querySelectorAll(".d-option-content")].flatMap((node, index) =>
    node.getClientRects().length && node.checkVisibility({checkVisibilityCSS: true})
      && node.innerText.trim() === expected ? [index] : []);
  if (!(await page.evaluate(optionIndexes, AI_LABEL)).length) {
    await page.click(await control(page, DECLARATION), { label: "打开内容类型声明" });
  }
  await page.waitForFunction(expected => [...document.querySelectorAll(".d-option-content")]
    .filter(node => node.getClientRects().length && node.checkVisibility({checkVisibilityCSS: true})
      && node.innerText.trim() === expected).length === 1, AI_LABEL, {timeout: 7000});
  const indexes = await page.evaluate(optionIndexes, AI_LABEL);
  if (indexes.length !== 1) throw new Error("SET_DECLARATION_UNCONFIRMED");
  await page.click(".d-option-content >> nth=" + indexes[0], { label: "声明笔记含 AI 内容" });
  await page.waitForFunction(selected, input, {timeout: 7000});
}

async function waitForMedia(page) {
  const state = ({preview, count}) => {
    const cards = [...document.querySelectorAll(preview)];
    if (cards.some(card => card.innerText.includes("上传失败"))) return "MEDIA_UPLOAD_FAILED";
    const ready = cards.length === count && cards.every(card => {
      const image = card.querySelector("img");
      const pending = [...card.querySelectorAll('progress,[role="progressbar"],[aria-busy="true"]')]
        .some(node => node.getClientRects().length && node.checkVisibility({checkVisibilityCSS: true}));
      return image?.complete && image.naturalWidth > 0 && image.naturalHeight > 0
        && !pending && !card.innerText.includes("上传中");
    });
    return ready ? "MEDIA_READY" : "";
  };
  const expected = {preview: PREVIEW, count: options.files.length};
  await page.waitForFunction(state, expected, {timeout: 65000});
  const result = await page.evaluate(state, expected);
  if (result !== "MEDIA_READY") throw new Error(result || "MEDIA_UPLOAD_UNCONFIRMED");
}

async function checkDraftMedia(page, files) {
  await page.waitForFunction(({preview, count}) => document.querySelectorAll(preview + " img").length === count,
    {preview: PREVIEW, count: files.length}, {timeout: 8000});
  for (const [index, name] of files.entries()) {
    const original = await fs.readFile(name, "base64");
    const matches = await page.evaluate(async ({preview, index, original}) => {
      const image = document.querySelectorAll(preview + " img")[index];
      await image.decode();
      const source = await createImageBitmap(new Blob([Uint8Array.from(atob(original), byte => byte.charCodeAt(0))]));
      if (source.width !== image.naturalWidth || source.height !== image.naturalHeight) return false;
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 32;
      const context = canvas.getContext("2d", {willReadFrequently: true});
      const pixels = input => {
        context.clearRect(0, 0, 32, 32);
        context.drawImage(input, 0, 0, 32, 32);
        return context.getImageData(0, 0, 32, 32).data;
      };
      const expected = pixels(source);
      source.close();
      const differences = [...document.querySelectorAll(preview + " img")].map(candidate => {
        const actual = pixels(candidate);
        return expected.reduce((sum, value, offset) => sum + Math.abs(value - actual[offset]), 0) / expected.length;
      });
      // The draft preview re-encodes the upload. Compare the rendered cards in order.
      return differences[index] <= 15 && differences.every((difference, card) =>
        card === index || difference - differences[index] >= 3);
    }, {preview: PREVIEW, index, original});
    if (!matches) throw new Error("DRAFT_MEDIA_MISMATCH");
  }
}

function matchesForm({title, body, expectedTitle, expectedBody, ai, aiLabel, declaration, scope, preview, mediaCount}) {
  const visible = node => node.getClientRects().length && node.checkVisibility({checkVisibilityCSS: true});
  const only = selector => [...document.querySelectorAll(selector)].filter(visible);
  const inputs = only(title), editors = only(body), scopes = only(scope);
  const declarations = only(declaration);
  const markedAI = declarations.length === 1 && declarations[0].innerText.trim() === aiLabel;
  const normalize = text => text.replaceAll("\u00a0", " ").replace(/\s+/gu, " ").trim();
  const cards = only(preview);
  return inputs.length === 1 && inputs[0].value === expectedTitle
    && editors.length === 1 && normalize(editors[0].innerText) === normalize(expectedBody)
    && scopes.length === 1 && scopes[0].innerText.trim() === "公开可见"
    && ai === markedAI && only(".length-error").length === 0
    && cards.length === mediaCount && cards.every(card => {
      const image = card.querySelector("img");
      return image?.complete && image.naturalWidth > 0 && !/上传失败|上传中/.test(card.innerText);
    });
}

function submitOutcome() {
  if (location.origin !== "https://creator.xiaohongshu.com") return "";
  if (location.pathname === "/login") return "ACCOUNT_LOGIN_REQUIRED";
  if (location.pathname === "/new/note-manager") return "CREATOR_RETURNED_TO_MANAGER";
  const notices = [...document.querySelectorAll('div, span, p, [role="alert"]')].filter(node => node.children.length === 0
    && node.getClientRects().length && node.checkVisibility({checkVisibilityCSS: true})
    && !node.closest('[contenteditable="true"]')).map(node => node.textContent.trim());
  if (notices.some(text => /^(?:扫码验证|请完成安全验证|请使用小红书\s*App\s*扫码)/.test(text))) {
    return "PLATFORM_VERIFICATION_REQUIRED";
  }
  if (notices.some(text => /^发布失败(?:[，,。]|$)/.test(text))) return "PLATFORM_PUBLISH_FAILED";
  if (notices.some(text => /^(?:发布成功|提交成功)(?:[！!。]|$)/.test(text))) return "PLATFORM_CONFIRMED_SUBMIT";
  return "";
}

async function submit(page) {
  progress("CHECK_ACCOUNT");
  let previous;
  if (options.resumeDraft) {
    const managerPage = await task.newPage();
    try {
      previous = await manager(managerPage, options.title);
    } finally {
      await managerPage.close();
    }
  } else {
    previous = await manager(page, options.title);
  }
  if (previous.records.length || previous.matches.length) throw new Error("EXISTING_SAME_TITLE");
  progress("CHECK_MEDIA");
  const hashes = await Promise.all(options.files.map(async (name) => digest(await fs.readFile(name))));
  if (hashes.some((hash, i) => hash !== options.mediaHashes[i])) throw new Error("STAGED_MEDIA_CHANGED");
  if (options.resumeDraft) {
    progress("VERIFY_DRAFT");
    await account(page, EDITOR);
    await checkDraftMedia(page, options.files);
  } else {
    progress("OPEN_EDITOR");
    const { selector } = await editor(page, options.format);
    progress("UPLOAD_MEDIA");
    workerSignal("_checkpoint", "media_upload");
    await page.setInputFiles(selector, options.files);
  }
  await waitForMedia(page);
  progress("MEDIA_READY");
  progress("FILL_TITLE");
  const title = await control(page, TITLE);
  await page.fill(title, options.title);
  await page.waitForFunction(({selector, expected}) => document.querySelector(selector)?.value === expected,
    {selector: TITLE, expected: options.title}, {timeout: 8000});
  progress("FILL_BODY");
  const body = await control(page, BODY);
  await page.click(body);
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.paste(options.body);
  await page.waitForFunction(({selector, expected}) => {
    const normalize = text => text.replace(/\s+/gu, " ").trim();
    return normalize(document.querySelector(selector)?.innerText || "") === normalize(expected);
  }, {selector: BODY, expected: options.body}, {timeout: 8000});
  progress("SET_DECLARATION");
  if (options.ai) await declareAI(page);
  progress("REVIEW_FORM");
  await account(page, EDITOR);
  const form = {title: TITLE, body: BODY, expectedTitle: options.title, expectedBody: options.body,
    ai: options.ai, aiLabel: AI_LABEL, declaration: DECLARATION, scope: SCOPE,
    preview: PREVIEW, mediaCount: options.files.length};
  await page.waitForFunction(matchesForm, form, {timeout: 12000});
  await page.waitForSelector(PUBLISH_CONTROL, {state: "visible", timeout: 14000});
  await page.waitForSelector(PUBLISH_BUTTON, {state: "visible", timeout: 14000});
  progress("FORM_READY");
  const output = await fs.open(options.baseline, "wx", 0o600);
  try {
    await output.writeFile(JSON.stringify(previous.seen));
    await output.sync();
  } finally {
    await output.close();
  }
  if (!await page.evaluate(matchesForm, form)) throw new Error("FORM_CHANGED_BEFORE_SUBMIT");
  progress("SUBMIT_ONCE");
  workerSignal("_checkpoint", "publish_submit");
  clicked = true;
  await page.click(PUBLISH_BUTTON, {label: "提交已核准的小红书笔记"});
  progress("WAIT_RESULT");
  await page.waitForFunction(submitOutcome, undefined, {timeout: 25000});
  const outcome = await page.evaluate(submitOutcome);
  if (outcome === "CREATOR_RETURNED_TO_MANAGER") {
    const record = await manager(page, options.title, {afterSubmit: true});
    if (record.records.length !== 1) throw new Error("SUBMIT_RECORD_NOT_FOUND");
    if (record.records[0] === "FAILED") throw new Error("PLATFORM_PUBLISH_FAILED");
    return {status: record.records[0], reason: "CREATOR_CONFIRMED_RECORD"};
  }
  if (outcome === "PLATFORM_CONFIRMED_SUBMIT") return {status: "ACCEPTED", reason: outcome};
  throw new Error(outcome || "SUBMIT_OUTCOME_UNCONFIRMED");
}

async function managerNoteId(page, title) {
  const index = await page.evaluate(({selector, title}) => [...document.querySelectorAll(selector)]
    .findIndex(node => node.closest(".note-card")?.querySelector(".note-card__title")?.innerText.trim() === title),
    {selector: CARD_STATS, title});
  if (index < 0) return null;
  const target = CARD_STATS + " >> nth=" + index;
  await page.hover(target);
  await page.waitForSelector('text="查看数据"', {state: "visible", timeout: 4000});
  const opened = await page.click(target, {label: "读取这篇笔记的管理记录"});
  const popup = opened.popups?.[0]?.label;
  if (!popup) return null;
  const detail = task.page(popup);
  try {
    await detail.waitForFunction(() => location.origin === "https://creator.xiaohongshu.com"
      && location.pathname === "/statistics/note-detail", undefined, {timeout: 9000});
    const id = new URL(await detail.url()).searchParams.get("noteId");
    return /^[a-f0-9]{24}$/.test(id || "") ? id : null;
  } finally {
    await detail.close();
  }
}

async function reconcile(page) {
  const current = await manager(page, options.title);
  const candidates = current.matches.filter((id) => !options.baseline.includes(id));
  if (current.records.length !== 1 || candidates.length > 1) {
    return { status: "UNKNOWN", reason: "MATCHING_MANAGER_RECORD_NOT_FOUND" };
  }
  const status = current.records[0];
  if (status === "IN_REVIEW") return {status, reason: "CREATOR_REVIEW_PENDING"};
  if (status === "FAILED") return {status, reason: "CREATOR_REJECTED_NOTE"};
  const noteId = candidates[0] ?? await managerNoteId(page, options.title).catch(() => null);
  if (!noteId || options.baseline.includes(noteId) || (options.noteId && options.noteId !== noteId)) {
    return {status, reason: "CREATOR_RECORD_ID_UNCONFIRMED"};
  }
  const checked = await verifyPublic(page, noteId, options.title).catch(() => ({
    passed: false, reason: "PUBLIC_PAGE_READ_FAILED", body_similarity: 0,
    author_match: false, title_match: false, body_match: false,
  }));
  if (checked.passed) {
    return {status: "VERIFIED_PUBLIC", note_id: noteId,
      author_match: checked.author_match, title_match: checked.title_match,
      body_match: checked.body_match, body_similarity: checked.body_similarity,
      match_rule: checked.match_rule, published_at: checked.published_at};
  }
  return {status, reason: "PUBLIC_READER_COULD_NOT_VERIFY",
    public_check_reason: checked.reason, author_match: checked.author_match,
    title_match: checked.title_match, body_match: checked.body_match,
    body_similarity: checked.body_similarity, match_rule: checked.match_rule};
}

async function publicPopup(page, noteId, title) {
  const index = await page.evaluate(({selector, title}) => {
    const visible = (node) => Boolean(node.getClientRects().length
      && node.checkVisibility({checkVisibilityCSS: true}));
    return [...document.querySelectorAll(selector)].findIndex((node) => {
      const card = node.closest(".note-card");
      const heading = card?.querySelector(".note-card__title");
      return visible(node) && heading && heading.innerText.trim() === title;
    });
  }, {selector: ".note-card__media", title});
  if (index < 0) return null;
  const opened = await page.click(".note-card__media >> nth=" + index,
    {label: "打开这篇笔记的公开页面"});
  const label = opened.popups?.[0]?.label;
  if (!label) return null;
  const popup = task.page(label);
  try {
    await popup.waitForFunction(({origin, noteId}) => location.origin === origin
      && location.pathname === "/explore/" + noteId
      && Boolean(document.querySelector("#detail-title, #noteContainer .title")?.textContent.trim())
      && Boolean(document.querySelector("#detail-desc, #noteContainer .desc")?.textContent.trim()),
    {origin: PUBLIC, noteId}, {timeout: 12000});
    return await popup.evaluate((origin) => {
      const titleNode = document.querySelector("#detail-title, #noteContainer .title");
      const bodyNode = document.querySelector("#detail-desc, #noteContainer .desc");
      const authorLink = document.querySelector('#noteContainer .author-container a[href*="/user/profile/"], #noteContainer .author-wrapper a[href*="/user/profile/"], .note-detail-mask .author-wrapper a[href*="/user/profile/"]');
      const authorPath = authorLink
        ? new URL(authorLink.getAttribute("href") || "/", origin).pathname : "";
      return {author_path: authorPath, title: titleNode?.textContent || "",
        body: bodyNode?.textContent || "",
        published_at: document.querySelector('meta[property="article:published_time"]')?.getAttribute("content") || null};
    }, PUBLIC);
  } finally {
    await popup.close().catch(() => {});
  }
}

async function publicDirect(page, noteId) {
  const url = PUBLIC + "/explore/" + noteId;
  await page.goto(url, {timeout: 15000});
  return page.evaluate(async ({url, noteId}) => {
    if (location.origin !== "https://www.xiaohongshu.com" || navigator.serviceWorker?.controller) return null;
    const response = await fetch(url, {credentials: "omit", cache: "no-store",
      signal: AbortSignal.timeout(10000)});
    const actual = new URL(response.url);
    if (!response.ok || actual.origin !== location.origin || actual.pathname !== "/explore/" + noteId) return null;
    const doc = new DOMParser().parseFromString(await response.text(), "text/html");
    const titleNode = doc.querySelector("#detail-title, #noteContainer .title");
    const bodyNode = doc.querySelector("#detail-desc, #noteContainer .desc");
    const authorLink = doc.querySelector('#noteContainer .author-container a[href*="/user/profile/"], .note-detail-mask .author-wrapper a[href*="/user/profile/"]');
    const authorPath = authorLink
      ? new URL(authorLink.getAttribute("href") || "/", url).pathname : "";
    return {author_path: authorPath, title: titleNode?.textContent || "",
      body: bodyNode?.textContent || "",
      published_at: doc.querySelector('meta[property="article:published_time"]')?.getAttribute("content") || null};
  }, {url, noteId});
}

async function verifyPublic(page, noteId, title) {
  let captured = null;
  try {
    captured = await publicPopup(page, noteId, title);
  } catch {
    captured = null;
  }
  if (!captured) {
    try {
      captured = await publicDirect(page, noteId);
    } catch {
      captured = null;
    }
  }
  if (!captured || (!captured.author_path && !captured.title && !captured.body)) {
    return {passed: false, reason: "PUBLIC_PAGE_UNAVAILABLE", body_similarity: 0,
      author_match: false, title_match: false, body_match: false};
  }
  const authorId = /^\/user\/profile\/([a-f0-9]{24})\/?$/.exec(captured.author_path)?.[1] || "";
  return {...xhsMatchPublishedContent(
    {author: options.author, title: options.title, body: options.body},
    {author_id: authorId, title: captured.title, body: captured.body},
  ), published_at: captured.published_at || null};
}

let result;
let handoff = false;
let page;
let separatePage = false;
try {
  const name = "ContentPublisher:Xiaohongshu";
  const existing = (await listTaskSpaces()).find((space) => space.name === name);
  if (existing && existing.ownership !== "agent") throw new Error("BROWSER_CONTROL_REQUIRED");
  task = existing ? await useTaskSpace(name) : await createTaskSpace(name);
  const pages = await task.pages();
  const editors = [];
  for (const candidate of pages) {
    const url = await candidate.url();
    if (url.startsWith(CREATOR + EDITOR)) editors.push(candidate);
  }
  if (options.resumeDraft) {
    page = options.draftPage ? editors.find(candidate => candidate.label === options.draftPage)
      : editors.length === 1 ? editors[0] : undefined;
    if (!page) throw new Error("RESUME_DRAFT_NOT_OPEN");
  } else {
    separatePage = editors.length > 0;
    page = separatePage ? await task.newPage() : pages[0] ?? task.page("p1");
  }
  if (options.action === "probe") {
    const image = await editor(page, "image");
    const video = await editor(page, "video");
    if (image.identity.browser_account !== video.identity.browser_account) throw new Error("ACCOUNT_MISMATCH");
    result = { status: "READY_TO_TEST", ...image.identity, image: true, video: true };
  } else if (options.action === "submit") {
    result = await submit(page);
  } else if (options.action === "baseline") {
    const previous = await manager(page, options.title);
    if (previous.records.length || previous.matches.length) throw new Error("EXISTING_SAME_TITLE");
    result = { status: "BASELINE_READY", seen: previous.seen };
  } else if (options.action === "reconcile") {
    result = await reconcile(page);
  }
} catch (error) {
  const reason = /^[A-Z_]+$/.test(error.message) ? error.message : error.code || phase + "_UNCONFIRMED";
  const needsUser = ["ACCOUNT_LOGIN_REQUIRED", "PLATFORM_VERIFICATION_REQUIRED"].includes(reason);
  handoff = needsUser || /USER_CONTROL|TASK_SPACE_INACTIVE|NOT_ASSIGNED/.test(reason);
  const address = page ? await page.url().catch(() => "") : "";
  const isEditor = address.startsWith(CREATOR + EDITOR);
  if (options.action === "submit" && needsUser) {
    try {
      progress("USER_ACTION");
    } catch {
      // Browser handoff still matters if the worker can no longer write progress.
    }
  }
  if (task && needsUser) await task.handOff().catch(() => {});
  result = { status: options.action === "submit" && !clicked ? "BLOCKED_BEFORE_SUBMIT" : "UNKNOWN",
    reason, phase, editor_page: isEditor ? page.label : null };
} finally {
  if (task && !handoff) {
    const keepEditor = options.action === "submit" && result?.editor_page;
    if (separatePage && page && !keepEditor) await page.close().catch(() => {});
    if (!separatePage && !keepEditor) {
      const tabs = await task.tabs().catch(() => []);
      const otherEditor = tabs.some(tab => tab.label !== page?.label && tab.url.startsWith(CREATOR + EDITOR));
      if (otherEditor && page) await page.close().catch(() => {});
      else await task.finish({keep: []}).catch(() => {});
    }
  }
}
process.stderr.write("XHS_PUBLISH_RESULT=" + JSON.stringify(result) + "\n");
