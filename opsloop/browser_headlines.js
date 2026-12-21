// Runs inside the installed ego-browser Node.js environment.
const name = "ContentCollector:public-toutiao-headlines";
const spaces = await listTaskSpaces();
const existing = spaces.find((space) => space.name === name);
let task;
let result;
let preserve = false;
let phase = "navigation";

try {
  if (existing && existing.ownership !== "agent") {
    result = { error: "browser_control_required" };
  } else {
    task = await taskSpace(existing ? existing.id : name);
    const page = (await task.pages())[0] || task.page("p1");
    await page.goto("https://www.toutiao.com/", { timeout: 15000, waitUntil: "domcontentloaded" });
    phase = "content_wait";
    await page.waitForFunction(
      () => document.querySelector('[role="main"] .feed-five-wrapper a[href*="/article/"]'),
      undefined,
      { timeout: 5000 },
    );
    phase = "extract";
    result = await page.evaluate(() => {
      if (location.origin !== "https://www.toutiao.com" || location.pathname !== "/") {
        return { error: "unexpected_page" };
      }
      const visible = (element) => element.getClientRects().length > 0;
      const blocked = [...document.querySelectorAll('[role="dialog"], [class*="captcha"]')]
        .some((element) => visible(element) && /验证|登录|captcha/i.test(element.innerText));
      if (blocked) return { error: "browser_control_required" };

      const items = [];
      const seen = new Set();
      for (const anchor of document.querySelectorAll('[role="main"] .feed-five-wrapper a[aria-label][href]')) {
        const url = new URL(anchor.href);
        const title = (anchor.innerText || "").replace(/\s+/g, " ").trim();
        if (!visible(anchor) || !title || title.length > 600
            || url.origin !== "https://www.toutiao.com"
            || !/^\/article\/\d+\/?$/.test(url.pathname)) continue;
        const canonical = url.origin + url.pathname.replace(/\/$/, "");
        if (seen.has(canonical)) continue;
        seen.add(canonical);
        items.push({ title, url: canonical });
        if (items.length === 5) break;
      }
      return { schema_version: 1, page_url: location.origin + location.pathname, items };
    });
  }
} catch (error) {
  // A user takeover must remain under user control.
  preserve = /USER_CONTROL|TASK_SPACE_INACTIVE|NOT_ASSIGNED/i.test(String(error.code || ""));
  result = { error: preserve ? "browser_control_required" : "browser_read_failed", phase };
} finally {
  if (task && !preserve && (!result?.error || (result.error === "browser_read_failed" && phase === "navigation"))) {
    try {
      await task.finish({ keep: [] });
    } catch {
      result = { error: "browser_cleanup_required" };
    }
  }
}

console.log("CONTENT_COLLECTOR_RESULT=" + JSON.stringify(result));
