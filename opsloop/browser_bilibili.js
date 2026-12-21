// Reads the public, newest-upload video list through the normal page UI.
const name = "ContentCollector:public-bilibili-profile";
const existing = (await listTaskSpaces()).find((space) => space.name === name);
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
    await page.goto(collectorOptions.url, { timeout: 15000, waitUntil: "domcontentloaded" });
    phase = "content_wait";
    await page.waitForSelector('.upload-video-card__main .bili-video-card__title a[href]',
      { state: "visible", timeout: 5000 });
    // This optional login prompt has a normal close control on the public list.
    phase = "dismiss";
    const optionalLogin = await page.evaluate(() =>
      !!document.querySelector('.bili-mini-close-icon')?.getClientRects().length);
    if (optionalLogin) await page.click('.bili-mini-close-icon',
      { label: "关闭可选登录提示" });
    if (optionalLogin) await page.waitForSelector('.bili-mini-close-icon',
      { state: "hidden", timeout: 3000 });
    phase = "extract";
    result = await page.evaluate(({ url, browser_limit }) => {
      const visible = (node) => node && node.getClientRects().length > 0;
      if (location.origin + location.pathname !== url) return { error: "unexpected_page" };
      if (visible(document.querySelector('.bili-mini-close-icon'))
          || [...document.querySelectorAll('[class*="captcha"], [role="dialog"]')]
            .some((node) => visible(node) && /验证|登录|captcha/i.test(node.innerText || ""))) {
        return { error: "browser_control_required" };
      }
      const author = document.querySelector('.nickname');
      if (!visible(author) || !author.innerText.trim()) return { error: "missing_author" };
      const items = [];
      const seen = new Set();
      for (const anchor of document.querySelectorAll('.upload-video-card__main .bili-video-card__title a[href]')) {
        if (!visible(anchor)) continue;
        const address = new URL(anchor.href);
        const title = anchor.innerText.trim();
        if (!title || title.length > 600 || address.origin !== "https://www.bilibili.com"
            || !/^\/video\/BV[A-Za-z0-9]+\/?$/.test(address.pathname)) continue;
        const canonical = address.origin + address.pathname.replace(/\/$/, "");
        if (seen.has(canonical)) continue;
        seen.add(canonical);
        const day = anchor.closest('.bili-video-card')?.querySelector('.bili-video-card__subtitle')?.innerText.trim();
        const date = /^(\d{4})年(\d{1,2})月(\d{1,2})日$/.exec(day || "");
        items.push({ url: canonical, title, source: author.innerText.trim(), summary: "",
          published_date: date ? `${date[1]}-${date[2].padStart(2, "0")}-${date[3].padStart(2, "0")}` : null });
        if (items.length === browser_limit) break;
      }
      return { schema_version: 1, page_url: url, platform_id: "bilibili", items };
    }, collectorOptions);
  }
} catch (error) {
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
