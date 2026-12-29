const VISIBLE_TEXT_RE = /[A-Za-z\u4e00-\u9fff]/;
const CHECKED_ATTRS = new Set(["aria-label", "placeholder", "title", "alt"]);

function hasVisibleText(raw) {
  return typeof raw === "string" && VISIBLE_TEXT_RE.test(raw);
}

function staticStringFromExpression(expr) {
  if (!expr) return null;
  if (expr.type === "Literal" && typeof expr.value === "string") {
    return expr.value;
  }
  if (expr.type === "TemplateLiteral" && expr.expressions.length === 0) {
    return expr.quasis.map((q) => q.value.cooked ?? q.value.raw ?? "").join("");
  }
  return null;
}

const noLiteralJsxTextRule = {
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow hardcoded visible text in JSX elements and user-facing attributes; use i18n t() instead.",
    },
    schema: [],
    messages: {
      literalText:
        "Hardcoded visible text '{{snippet}}' is forbidden. Move it to src/i18n/ and render via t().",
    },
  },
  create(context) {
    return {
      JSXText(node) {
        const trimmed = node.value.trim();
        if (hasVisibleText(trimmed)) {
          context.report({
            node,
            messageId: "literalText",
            data: { snippet: trimmed.slice(0, 40) },
          });
        }
      },
      JSXExpressionContainer(node) {
        if (
          node.parent &&
          (node.parent.type === "JSXElement" || node.parent.type === "JSXFragment")
        ) {
          const text = staticStringFromExpression(node.expression);
          if (text !== null && hasVisibleText(text.trim())) {
            context.report({
              node,
              messageId: "literalText",
              data: { snippet: text.trim().slice(0, 40) },
            });
          }
        }
      },
      JSXAttribute(node) {
        if (node.name.type !== "JSXIdentifier" || !CHECKED_ATTRS.has(node.name.name)) {
          return;
        }
        if (!node.value) return;
        if (node.value.type === "Literal" && typeof node.value.value === "string") {
          const trimmed = node.value.value.trim();
          if (hasVisibleText(trimmed)) {
            context.report({
              node: node.value,
              messageId: "literalText",
              data: { snippet: trimmed.slice(0, 40) },
            });
          }
        } else if (node.value.type === "JSXExpressionContainer") {
          const text = staticStringFromExpression(node.value.expression);
          if (text !== null && hasVisibleText(text.trim())) {
            context.report({
              node: node.value,
              messageId: "literalText",
              data: { snippet: text.trim().slice(0, 40) },
            });
          }
        }
      },
    };
  },
};

export const studioI18nPlugin = {
  meta: {
    name: "studio-i18n",
    version: "1.0.0",
  },
  rules: {
    "no-literal-jsx-text": noLiteralJsxTextRule,
  },
};

export default studioI18nPlugin;
