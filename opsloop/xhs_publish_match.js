const XHS_PUBLISH_MATCH_RULE = "body_subject_edit_distance_90pct";
const XHS_ZERO_WIDTH = /[\u200b-\u200d\u2060\ufeff]/gu;
const XHS_TRAILING_HASHTAGS = /^(?:#[^\s#]+(?:\s+|$))+$/u;
const XHS_BODY_TRAILERS = [
  /^[ \t]*AI[ \t]*参与说明[ \t]*[:：]/imu,
  /^[ \t]*(?:#{1,6}[ \t]*)?(?:来源|参考来源|信息来源)[ \t]*(?:[:：].*)?$/imu,
];

function xhsMatchNormalizeText(value) {
  return String(value ?? "")
    .normalize("NFKC")
    .replace(XHS_ZERO_WIDTH, "")
    .replace(/\s+/gu, " ")
    .trim();
}

function xhsMatchBodySubject(value) {
  let text = String(value ?? "")
    .normalize("NFKC")
    .replace(XHS_ZERO_WIDTH, "")
    .replace(/\r\n?/g, "\n");
  let cutoff = text.length;
  for (const pattern of XHS_BODY_TRAILERS) {
    const match = pattern.exec(text);
    if (match && match.index < cutoff) cutoff = match.index;
  }
  const lines = text.slice(0, cutoff).split("\n");
  while (lines.length) {
    const last = lines.length - 1;
    const trimmed = lines[last].trim();
    if (!trimmed) {
      lines.pop();
      continue;
    }
    if (XHS_TRAILING_HASHTAGS.test(trimmed)) {
      lines.pop();
      continue;
    }
    break;
  }
  return xhsMatchNormalizeText(lines.join("\n")).toLowerCase();
}

function xhsMatchEditDistance(left, right) {
  let shorter = right;
  let longer = left;
  if (longer.length < shorter.length) [shorter, longer] = [longer, shorter];
  let previous = Array.from({length: shorter.length + 1}, (_, index) => index);
  let current = new Array(shorter.length + 1).fill(0);
  for (let i = 1; i <= longer.length; i += 1) {
    current[0] = i;
    for (let j = 1; j <= shorter.length; j += 1) {
      const substitution = previous[j - 1] + (longer[i - 1] === shorter[j - 1] ? 0 : 1);
      current[j] = Math.min(previous[j] + 1, current[j - 1] + 1, substitution);
    }
    [previous, current] = [current, previous];
  }
  return previous[shorter.length];
}

function xhsMatchBodySimilarity(expectedBody, actualBody) {
  const expectedText = xhsMatchBodySubject(expectedBody);
  const actualText = xhsMatchBodySubject(actualBody);
  const expected = Array.from(expectedText);
  const actual = Array.from(actualText);
  const longest = Math.max(expected.length, actual.length);
  if (!expected.length || !actual.length) {
    return {similarity: 0, passed: false, reason: "PUBLIC_BODY_EMPTY"};
  }
  if (expectedText === actualText) {
    return {similarity: 1, passed: true, reason: null};
  }
  if (longest > 10000) {
    return {similarity: 0, passed: false, reason: "PUBLIC_BODY_TOO_LONG"};
  }
  let start = 0;
  while (start < expected.length && start < actual.length && expected[start] === actual[start]) start += 1;
  let endExpected = expected.length;
  let endActual = actual.length;
  while (endExpected > start && endActual > start
    && expected[endExpected - 1] === actual[endActual - 1]) {
    endExpected -= 1;
    endActual -= 1;
  }
  const distance = xhsMatchEditDistance(expected.slice(start, endExpected), actual.slice(start, endActual));
  const similarity = Number((1 - distance / longest).toFixed(4));
  return {similarity, passed: distance * 10 <= longest, reason: null};
}

function xhsMatchPublishedContent(expected, actual) {
  const authorMatch = Boolean(expected?.author)
    && String(actual?.author_id ?? "") === String(expected.author);
  const titleMatch = xhsMatchNormalizeText(actual?.title) === xhsMatchNormalizeText(expected?.title);
  const body = xhsMatchBodySimilarity(expected?.body, actual?.body);
  const passed = authorMatch && titleMatch && body.passed;
  let reason = body.reason;
  if (!authorMatch) reason = "PUBLIC_AUTHOR_MISMATCH";
  else if (!titleMatch) reason = "PUBLIC_TITLE_MISMATCH";
  else if (!body.passed) reason = "PUBLIC_BODY_SIMILARITY_BELOW_90";
  return {
    passed,
    author_match: authorMatch,
    title_match: titleMatch,
    body_match: body.passed,
    body_similarity: body.similarity,
    match_rule: XHS_PUBLISH_MATCH_RULE,
    reason,
  };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {xhsMatchPublishedContent, xhsMatchBodySimilarity, xhsMatchBodySubject};
}
