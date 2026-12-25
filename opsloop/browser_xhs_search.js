// Read the configured search through the normal Ego Lite page, retaining public metadata only.
const name = "ContentCollector:public-xhs-search";
const existing = (await listTaskSpaces()).find((space) => space.name === name);
let task;
let result;
let phase = "navigation";

try {
  if (existing && existing.ownership !== "agent") {
    result = {error: "browser_control_required"};
  } else {
    task = existing ? await useTaskSpace(name) : await createTaskSpace(name);
    const page = (await task.pages())[0] || task.page("p1");
    await page.goto(collectorOptions.url, {timeout: 12000, waitUntil: "domcontentloaded"});
    phase = "content_wait";
    await page.waitForFunction(() => {
      const visible = (node) => node.getClientRects().length && node.checkVisibility();
      return [...document.querySelectorAll(".note-item .title")].some(visible)
        || [...document.querySelectorAll('[role="dialog"], [class*="captcha"], [class*="login-container"]')]
          .some((node) => visible(node) && /登录|扫码|验证/.test(node.innerText || ""));
    }, undefined, {timeout: 7500});
    const gate = await page.evaluate(() =>
      [...document.querySelectorAll('[role="dialog"], [class*="captcha"], [class*="login-container"]')]
        .some((node) => node.getClientRects().length && node.checkVisibility()
          && /登录|扫码|验证/.test(node.innerText || "")));
    if (gate) {
      result = {error: "browser_control_required"};
    } else {
      phase = "extract";
      await page.hover(".filter");
      const selection = await page.evaluate((sort) => {
        const option = [...document.querySelectorAll(".filter .tags")]
          .find((node) => node.textContent.trim() === sort && node.checkVisibility());
        if (!option) return null;
        const first = document.querySelector(".note-item .title")?.getAttribute("href");
        const active = option.classList.contains("active");
        if (!active) option.click();
        return {first, active};
      }, collectorOptions.search_sort);
      if (!selection) throw new Error("search sort unavailable");
      await page.waitForFunction(({sort, first, active}) =>
        [...document.querySelectorAll(".filter .tags.active")].some((node) => node.textContent.trim() === sort)
        && Boolean(document.querySelector(".note-item .title"))
        && (active || document.querySelector(".note-item .title").getAttribute("href") !== first),
      {sort: collectorOptions.search_sort, ...selection}, {timeout: 5500});
      result = await page.evaluate(({url, search_limit}) => {
        const expected = new URL(url);
        const current = new URL(location.href);
        if (current.origin !== expected.origin || current.pathname !== expected.pathname
            || current.searchParams.get("keyword") !== expected.searchParams.get("keyword")) {
          return {error: "unexpected_page"};
        }
        const items = [];
        const seen = new Set();
        for (const note of document.querySelectorAll(".note-item")) {
          const link = note.querySelector('a[href^="/explore/"], a[href^="/search_result/"]');
          const id = /^\/(?:explore|search_result)\/([0-9a-f]{24})$/u.exec(link?.pathname || "")?.[1];
          const title = (note.querySelector(".title")?.innerText || "").trim();
          const source = (note.querySelector(".author .name")?.innerText || "").trim();
          if (!note.checkVisibility() || !id || !title || !source || seen.has(id)) continue;
          seen.add(id);
          items.push({id, title: title.slice(0, 600), source: source.slice(0, 600)});
          if (items.length === search_limit) break;
        }
        return items.length ? {schema_version: 1, page_url: url, items} : {error: "missing_article"};
      }, collectorOptions);
    }
  }
} catch (error) {
  result = {error: /USER_CONTROL|TASK_SPACE_INACTIVE|NOT_ASSIGNED/i.test(String(error.code || ""))
            ? "browser_control_required" : "browser_read_failed", phase};
} finally {
  if (task && !result?.error) {
    try {
      await task.finish({keep: []});
    } catch {
      result = {error: "browser_cleanup_required"};
    }
  }
}

console.log("CONTENT_COLLECTOR_RESULT=" + JSON.stringify(result));
