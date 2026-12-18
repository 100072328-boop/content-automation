// collectorOptions contains only a validated public profile URL and item limit.
const name = "ContentCollector:public-douyin-profile";
const existing = (await listTaskSpaces()).find((space) => space.name === name);
let task;
let result;
let preserve = false;

try {
  if (existing && existing.ownership !== "agent") {
    result = { error: "browser_control_required" };
  } else {
    task = await taskSpace(existing ? existing.id : name);
    const page = (await task.pages())[0] || task.page("p1");
    await page.goto(collectorOptions.url, { timeout: 15000 });
    await page.waitForSelector('[data-e2e="user-post-list"] a[href^="/video/"]',
      { state: "visible", timeout: 5000 });
    result = await page.evaluate(({ url, browser_limit }) => {
      if (location.origin + location.pathname !== url) return { error: "unexpected_page" };
      const visible = (node) => node && node.getClientRects().length > 0;
      const blocked = [...document.querySelectorAll('[role="dialog"], [class*="captcha"]')]
        .some((node) => visible(node) && /验证|登录|captcha/i.test(node.innerText));
      if (blocked) return { error: "browser_control_required" };

      const author = document.querySelector('[data-e2e="user-info"] h1');
      if (!visible(author) || !author.innerText.trim()) return { error: "missing_author" };
      const items = [];
      const seen = new Set();
      for (const anchor of document.querySelectorAll('[data-e2e="user-post-list"] a[href^="/video/"]')) {
        if (!visible(anchor) || anchor.querySelector('[aria-label="Tag: 置顶"]')) continue;
        const address = new URL(anchor.href);
        const description = (anchor.querySelector("p")?.innerText || "").trim();
        if (address.origin !== "https://www.douyin.com"
            || !/^\/video\/\d+$/.test(address.pathname) || !description) continue;
        const canonical = address.origin + address.pathname;
        if (seen.has(canonical)) continue;
        seen.add(canonical);
        items.push({ url: canonical, title: description.slice(0, 600),
          summary: description.slice(0, 4000), source: author.innerText.trim() });
        if (items.length === browser_limit) break;
      }
      return { schema_version: 1, page_url: url, platform_id: "douyin", items };
    }, collectorOptions);
  }
} catch (error) {
  preserve = /USER_CONTROL|TASK_SPACE_INACTIVE|NOT_ASSIGNED/i.test(String(error.code || ""));
  result = { error: preserve ? "browser_control_required" : "browser_read_failed" };
} finally {
  if (task && !preserve && !result?.error) {
    try {
      await task.finish({ keep: [] });
    } catch {
      result = { error: "browser_cleanup_required" };
    }
  }
}
console.log("CONTENT_COLLECTOR_RESULT=" + JSON.stringify(result));
