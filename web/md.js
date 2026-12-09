// 에이전트 답변(마크다운) → 안전한 DOM. 답변에는 외부 웹페이지·노션 내용이 섞이므로 marked로 HTML을 만든 뒤
// DOMPurify로 허용 목록만 남긴다: 스크립트·iframe·img·form·style·on* 속성은 모두 제거, 링크는 http(s)만.
// 사용자 입력은 이 함수를 거치지 않고 textContent로만 넣는다.
(function () {
  const ALLOWED_TAGS = ["p", "br", "strong", "em", "ul", "ol", "li", "a", "table", "thead", "tbody", "tr", "th", "td",
    "code", "pre", "blockquote", "h3", "h4", "hr"];
  const md = new marked.Marked({ gfm: true, breaks: true, async: false });
  md.use({
    renderer: {
      // h1·h2는 허용하지 않으므로 h3로 낮춘다 (말풍선 안 제목은 h3·h4만)
      heading({ tokens, depth }) {
        const level = depth <= 3 ? 3 : 4;
        return `<h${level}>${this.parser.parseInline(tokens)}</h${level}>\n`;
      },
      // 취소선(~)은 쓰지 않는다: 날짜 범위 '2027-01-18~2027-01-21 · 2027-02-12~2027-03-02'의 물결 두 개가
      // 취소선으로 묶이고, del 태그는 허용 목록에 없어 물결만 사라졌다. 물결을 글자 그대로 되돌린다.
      del({ tokens, raw }) {
        const mark = raw.startsWith("~~") ? "~~" : "~";
        return `${mark}${this.parser.parseInline(tokens)}${mark}`;
      },
    },
  });

  DOMPurify.addHook("afterSanitizeAttributes", (node) => {
    if (node.nodeName !== "A") return;
    const href = node.getAttribute("href") || "";
    if (/^https?:\/\//i.test(href)) {
      node.setAttribute("target", "_blank");
      node.setAttribute("rel", "noopener noreferrer");
    } else {
      node.removeAttribute("href"); // javascript:, data:, 상대 경로 등은 링크로 두지 않는다
    }
  });

  window.renderMarkdown = function (text) {
    const html = md.parse(String(text == null ? "" : text));
    const frag = DOMPurify.sanitize(html, {
      ALLOWED_TAGS, ALLOWED_ATTR: ["href"], ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false,
      ALLOWED_URI_REGEXP: /^https?:\/\//i, RETURN_DOM_FRAGMENT: true,
    });
    // 좁은 화면에서 표만 가로로 스크롤되게 감싼다
    frag.querySelectorAll("table").forEach((t) => {
      const wrap = document.createElement("div");
      wrap.className = "md-table";
      t.replaceWith(wrap);
      wrap.appendChild(t);
    });
    return frag;
  };
})();
