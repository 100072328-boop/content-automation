// Read only the configured, public work through its normal rendered page.
const name = "ContentCollector:public-article";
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
    const selectors = {
      "wechat-official": "#activity-name",
      "wechat-channels": ".feed-desc-wrap",
      zhihu: ".Post-RichText",
      linkedin: "article .article-main__content",
      weibo: '[class*="_wbtext_"]',
      x: "article .whitespace-pre-wrap",
    };
    phase = "content_wait";
    await page.waitForSelector(selectors[collectorOptions.platform_id],
      { state: "visible", timeout: 8000 });
    phase = "dismiss";
    if (["zhihu", "linkedin"].includes(collectorOptions.platform_id)) {
      // Both verified public article pages offer a normal dismiss control.
      for (let count = 0; count < 2; count++) {
        const optional = await page.evaluate(() => [...document.querySelectorAll('button[aria-label="关闭"]')]
          .filter((node) => node.getClientRects().length && node.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})).length);
        if (!optional) break;
        await page.click('button[aria-label="关闭"] >> nth=0', { label: "关闭可选登录提示" });
        await page.waitForFunction((count) => [...document.querySelectorAll('button[aria-label="关闭"]')]
          .filter((node) => node.getClientRects().length && node.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})).length < count, optional, { timeout: 2000 });
      }
    }
    phase = "extract";
    result = await page.evaluate(({ url, platform_id }) => {
      const visible = (node) => node && node.getClientRects().length > 0
        && node.checkVisibility({checkOpacity:true,checkVisibilityCSS:true});
      const text = (node) => visible(node) ? (node.innerText || "").trim() : "";
      const channelsRedirect = platform_id === "wechat-channels"
        && location.origin === "https://channels.weixin.qq.com"
        && location.pathname === "/finder-preview/pages/sph"
        && new URLSearchParams(location.search).get("id") === new URL(url).pathname.split("/").pop();
      if (location.origin + location.pathname !== url && !channelsRedirect) return { error: "unexpected_page" };
      if ([...document.querySelectorAll('[role="dialog"], .Modal-wrapper, [class*="captcha"]')]
          .some((node) => visible(node) && /验证|登录|captcha|sign in/i.test(node.innerText || ""))) {
        return { error: "browser_control_required" };
      }
      const item = { url, title: "", source: "", summary: "", body: "",
        published_at: null, published_date: null };
      if (platform_id === "wechat-official") {
        item.title = text(document.querySelector("#activity-name"));
        item.source = text(document.querySelector("#js_name"));
        item.body = text(document.querySelector("#js_content"));
        const match = /^(\d{4})年(\d{1,2})月(\d{1,2})日\s+(\d{1,2}):(\d{2})$/.exec(
          text(document.querySelector("#publish_time")));
        if (match) item.published_at = `${match[1]}-${match[2].padStart(2, "0")}-${match[3].padStart(2, "0")}T${match[4].padStart(2, "0")}:${match[5]}:00+08:00`;
      } else if (platform_id === "wechat-channels") {
        item.summary = text(document.querySelector(".feed-desc-wrap"));
        item.title = item.summary.slice(0, 600);
        item.source = text(document.querySelector(".author-name"));
        const match = /^(\d{4})年(\d{1,2})月(\d{1,2})日$/.exec(
          text(document.querySelector(".feed-create-time-wrap")));
        if (match) item.published_date = `${match[1]}-${match[2].padStart(2, "0")}-${match[3].padStart(2, "0")}`;
      } else if (platform_id === "zhihu") {
        item.title = text(document.querySelector("h1"));
        item.source = [...document.querySelectorAll('.Post-Author a[href*="/people/"]')]
          .map(text).find(Boolean) || "";
        item.body = text(document.querySelector(".Post-RichText"));
        // A visible edit time does not establish the initial publication time.
      } else if (platform_id === "linkedin") {
        item.title = text(document.querySelector("h1.pulse-title"));
        item.source = text(document.querySelector(".publisher-author-card h3"));
        item.body = [...document.querySelectorAll("article .article-main__content")]
          .filter((node) => !node.parentElement.closest(".article-main__content"))
          .map(text).filter(Boolean).join("\n\n");
        const match = /(\d{4})年(\d{1,2})月(\d{1,2})日/.exec(
          text(document.querySelector(".publisher-author-card .base-main-card__metadata")));
        if (match) item.published_date = `${match[1]}-${match[2].padStart(2, "0")}-${match[3].padStart(2, "0")}`;
      } else if (platform_id === "weibo") {
        const account = new URL(url).pathname.split("/")[1];
        const content = [...document.querySelectorAll('[class*="_wbtext_"]')].find(visible);
        item.body = text(content);
        const author = [...document.querySelectorAll("a")].find((node) =>
          node.href === `https://weibo.com/u/${account}` && (text(node) || node.getAttribute("aria-label")));
        item.source = text(author) || author?.getAttribute("aria-label") || "";
        // Posts have no independent title. The first line supplies a display title.
        item.title = item.body.split("\n")[0].slice(0, 600);
      } else if (platform_id === "x") {
        const account = new URL(url).pathname.split("/")[1];
        const article = document.querySelector("article");
        const author = [...(article?.querySelectorAll("a") || [])]
          .find((node) => node.getAttribute("href") === `/${account}`
            && text(node) && !text(node).startsWith("@"));
        item.source = text(author);
        item.body = text(article?.querySelector(".whitespace-pre-wrap"));
        item.title = item.body.split("\n")[0].slice(0, 600);
      }
      if (!item.title || !item.source || !(item.body || item.summary)) return { error: "missing_article" };
      if (item.body.length > 100000) return { error: "article_too_large" };
      return { schema_version: 1, page_url: url, platform_id, items: [item] };
    }, collectorOptions);
  }
} catch (error) {
  preserve = /USER_CONTROL|TASK_SPACE_INACTIVE|NOT_ASSIGNED/i.test(String(error.code || ""));
  result = { error: preserve ? "browser_control_required" : "browser_read_failed", phase };
} finally {
  if (task && !preserve && !result?.error) {
    try {
      await task.finish({ keep: [] });
    } catch {
      result = { error: "browser_cleanup_required" };
    }
  }
}
process.stderr.write("CONTENT_COLLECTOR_RESULT=" + JSON.stringify(result) + "\n");
