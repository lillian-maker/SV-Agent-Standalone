const HEX_COLOR_RE = /#[0-9a-fA-F]{3,8}\b/;
const FN_COLOR_RE = /\b(?:rgba?|hsla?|oklch|oklab|lch|lab|color-mix)\s*\(/i;
const TW_DEFAULT_PALETTE_RE =
  /(?:^|[\s'"`:])(?:[a-z0-9-]+:)*(?:bg|text|border|ring|outline|fill|stroke|divide|from|via|to)-(?:red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|slate|gray|zinc|neutral|stone|black|white)(?:-\d+)?(?:\/\d+)?\b/;
const TW_ARBITRARY_RE = /(?:^|[\s'"`:])(?:[a-z0-9-]+:)*-?[a-z][a-z0-9-]*-\[[^\]]+\]/;
const TW_AMBIGUOUS_SIZE_SCALE_RE =
  /(?:^|[\s'"`:])(?:[a-z0-9-]+:)*(?:w|h|size|min-h|max-h)-(?:3xs|2xs|xs|sm|md|lg|xl|2xl|3xl|4xl|5xl|6xl|7xl)\b/;

const NAMED_COLORS = new Set([
  "aliceblue", "antiquewhite", "aqua", "aquamarine", "azure", "beige", "bisque", "black",
  "blanchedalmond", "blue", "blueviolet", "brown", "burlywood", "cadetblue", "chartreuse",
  "chocolate", "coral", "cornflowerblue", "cornsilk", "crimson", "cyan", "darkblue", "darkcyan",
  "darkgoldenrod", "darkgray", "darkgreen", "darkgrey", "darkkhaki", "darkmagenta", "darkolivegreen",
  "darkorange", "darkorchid", "darkred", "darksalmon", "darkseagreen", "darkslateblue",
  "darkslategray", "darkslategrey", "darkturquoise", "darkviolet", "deeppink", "deepskyblue",
  "dimgray", "dimgrey", "dodgerblue", "firebrick", "floralwhite", "forestgreen", "fuchsia",
  "gainsboro", "ghostwhite", "gold", "goldenrod", "gray", "green", "greenyellow", "grey",
  "honeydew", "hotpink", "indianred", "indigo", "ivory", "khaki", "lavender", "lavenderblush",
  "lawngreen", "lemonchiffon", "lightblue", "lightcoral", "lightcyan", "lightgoldenrodyellow",
  "lightgray", "lightgreen", "lightgrey", "lightpink", "lightsalmon", "lightseagreen",
  "lightskyblue", "lightslategray", "lightslategrey", "lightsteelblue", "lightyellow", "lime",
  "limegreen", "linen", "magenta", "maroon", "mediumaquamarine", "mediumblue", "mediumorchid",
  "mediumpurple", "mediumseagreen", "mediumslateblue", "mediumspringgreen", "mediumturquoise",
  "mediumvioletred", "midnightblue", "mintcream", "mistyrose", "moccasin", "navajowhite",
  "navy", "oldlace", "olive", "olivedrab", "orange", "orangered", "orchid", "palegoldenrod",
  "palegreen", "paleturquoise", "palevioletred", "papayawhip", "peachpuff", "peru", "pink",
  "plum", "powderblue", "purple", "rebeccapurple", "red", "rosybrown", "royalblue", "saddlebrown",
  "salmon", "sandybrown", "seagreen", "seashell", "sienna", "silver", "skyblue", "slateblue",
  "slategray", "slategrey", "snow", "springgreen", "steelblue", "tan", "teal", "thistle",
  "tomato", "turquoise", "violet", "wheat", "white", "whitesmoke", "yellow", "yellowgreen",
]);

const COLOR_PROP_NAMES = new Set([
  "color",
  "background",
  "backgroundColor",
  "borderColor",
  "outlineColor",
  "fill",
  "stroke",
  "stopColor",
  "bgColor",
  "textDecorationColor",
  "caretColor",
]);

const VISUAL_STYLE_PROPS = new Set([
  "color",
  "background",
  "backgroundColor",
  "border",
  "borderTop",
  "borderRight",
  "borderBottom",
  "borderLeft",
  "borderColor",
  "borderWidth",
  "borderRadius",
  "fontSize",
  "fontWeight",
  "lineHeight",
  "letterSpacing",
  "fontFamily",
  "boxShadow",
  "padding",
  "paddingTop",
  "paddingRight",
  "paddingBottom",
  "paddingLeft",
  "margin",
  "marginTop",
  "marginRight",
  "marginBottom",
  "marginLeft",
  "gap",
  "width",
  "height",
  "minWidth",
  "maxWidth",
  "minHeight",
  "maxHeight",
  "opacity",
  "zIndex",
  "transition",
  "transitionDuration",
  "animation",
  "animationDuration",
]);

function getStaticString(node) {
  if (!node) return null;
  if (node.type === "Literal" && typeof node.value === "string") return node.value;
  if (node.type === "TemplateLiteral" && node.expressions.length === 0) {
    return node.quasis.map((q) => q.value.cooked ?? q.value.raw ?? "").join("");
  }
  return null;
}

function getPropertyKeyName(prop) {
  if (!prop || !prop.key) return null;
  if (prop.key.type === "Identifier" && !prop.computed) return prop.key.name;
  if (prop.key.type === "Literal" && typeof prop.key.value === "string") return prop.key.value;
  return null;
}

function isUrlFragmentOnly(value) {
  // Ignore route hashes like "#main-content" or "#fact-123" that are not valid hex colors.
  return /^#[a-zA-Z0-9_-]+$/.test(value.trim()) && !/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/.test(value.trim());
}

function checkColorString(context, node, raw) {
  if (typeof raw !== "string" || !raw.trim()) return;
  if (isUrlFragmentOnly(raw)) return;

  const hexMatch = raw.match(HEX_COLOR_RE);
  if (hexMatch) {
    const token = hexMatch[0];
    // Allow 3/4/6/8 hex only (exclude things like #main or #12345).
    if (/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/.test(token)) {
      context.report({ node, messageId: "hexColor", data: { value: token } });
    }
  }
  if (FN_COLOR_RE.test(raw)) {
    const match = raw.match(FN_COLOR_RE);
    context.report({ node, messageId: "fnColor", data: { value: match[0] } });
  }
  const twPaletteMatch = raw.match(TW_DEFAULT_PALETTE_RE);
  if (twPaletteMatch) {
    context.report({ node, messageId: "twPalette", data: { value: twPaletteMatch[0].trim() } });
  }
  if (
    /\btext-on-surface-muted\b/.test(raw) &&
    (/\bbg-surface-soft\b/.test(raw) || /\bbg-primary-soft\b/.test(raw))
  ) {
    context.report({ node, messageId: "g15Contrast" });
  }
}

function isInClassContext(node) {
  let curr = node.parent;
  let depth = 0;
  while (curr && depth < 6) {
    if (curr.type === "JSXAttribute" && curr.name?.type === "JSXIdentifier" && curr.name.name === "className") {
      return true;
    }
    if (
      curr.type === "CallExpression" &&
      curr.callee?.type === "Identifier" &&
      (curr.callee.name === "cn" || curr.callee.name === "cva" || curr.callee.name === "clsx")
    ) {
      return true;
    }
    curr = curr.parent;
    depth += 1;
  }
  return false;
}

const noColorLiteralsRule = {
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow color literals, Tailwind default color palette classes, and G-15 failing contrast combinations outside tokens.css.",
    },
    schema: [],
    messages: {
      hexColor: "Hex color literal '{{value}}' is forbidden outside src/styles/tokens.css.",
      fnColor: "Functional color literal '{{value}}' is forbidden outside src/styles/tokens.css.",
      namedColor: "Named CSS color '{{value}}' is forbidden outside src/styles/tokens.css.",
      twPalette: "Tailwind default palette class '{{value}}' is forbidden; use approved design tokens.",
      g15Contrast:
        "WCAG AA violation (G-15): text-on-surface-muted (#64748B) must not be placed on bg-surface-soft (#F3F4F6) or bg-primary-soft (#EEF4FB).",
    },
  },
  create(context) {
    return {
      Literal(node) {
        if (typeof node.value !== "string") return;
        checkColorString(context, node, node.value);
        // Check named color directly when used in a color JSX attribute (e.g. fill="red").
        if (
          node.parent?.type === "JSXAttribute" &&
          node.parent.name?.type === "JSXIdentifier" &&
          COLOR_PROP_NAMES.has(node.parent.name.name) &&
          NAMED_COLORS.has(node.value.trim().toLowerCase())
        ) {
          context.report({ node, messageId: "namedColor", data: { value: node.value } });
        }
        // Check named color inside style/object color property.
        if (node.parent?.type === "Property" && node.parent.value === node) {
          const propName = getPropertyKeyName(node.parent);
          if (propName && COLOR_PROP_NAMES.has(propName) && NAMED_COLORS.has(node.value.trim().toLowerCase())) {
            context.report({ node, messageId: "namedColor", data: { value: node.value } });
          }
        }
      },
      TemplateElement(node) {
        checkColorString(context, node, node.value.raw ?? "");
      },
    };
  },
};

const noTailwindArbitraryValuesRule = {
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow Tailwind arbitrary value classes (e.g. w-[13px], text-[15px], bg-[#fff]). Use design tokens.",
    },
    schema: [],
    messages: {
      arbitrary: "Tailwind arbitrary class '{{value}}' is forbidden; use an approved design token.",
    },
  },
  create(context) {
    function inspect(node, raw) {
      if (typeof raw !== "string" || !raw.includes("[")) return;
      if (!isInClassContext(node)) return;
      const match = raw.match(TW_ARBITRARY_RE);
      if (match) {
        context.report({ node, messageId: "arbitrary", data: { value: match[0].trim() } });
      }
    }
    return {
      Literal(node) {
        if (typeof node.value === "string") inspect(node, node.value);
      },
      TemplateElement(node) {
        inspect(node, node.value.raw ?? "");
      },
    };
  },
};

const noInlineVisualStyleRule = {
  meta: {
    type: "problem",
    docs: {
      description: "Disallow inline style visual properties and literal numeric/string visual values.",
    },
    schema: [],
    messages: {
      visualStyleProp:
        "Inline style property '{{prop}}' is forbidden; use Tailwind token classes or CSS custom properties via ref.",
      literalStyleValue:
        "Inline style property '{{prop}}' with literal value is forbidden; use design tokens instead.",
    },
  },
  create(context) {
    return {
      JSXAttribute(node) {
        if (node.name?.type !== "JSXIdentifier" || node.name.name !== "style") return;
        if (!node.value || node.value.type !== "JSXExpressionContainer") return;
        const expr = node.value.expression;
        if (!expr || expr.type !== "ObjectExpression") {
          context.report({ node, messageId: "literalStyleValue", data: { prop: "style" } });
          return;
        }
        for (const prop of expr.properties) {
          if (prop.type !== "Property") continue;
          const name = getPropertyKeyName(prop);
          if (!name) continue;
          if (name.startsWith("--")) continue;
          if (VISUAL_STYLE_PROPS.has(name)) {
            context.report({ node: prop, messageId: "visualStyleProp", data: { prop: name } });
          } else if (prop.value.type === "Literal" || prop.value.type === "TemplateLiteral") {
            context.report({ node: prop, messageId: "literalStyleValue", data: { prop: name } });
          }
        }
      },
    };
  },
};

const noNativeFormControlsRule = {
  meta: {
    type: "problem",
    docs: {
      description: "Disallow native <select>, <input type='checkbox'>, and <input type='radio'> controls.",
    },
    schema: [],
    messages: {
      nativeSelect: "Native <select> is forbidden; use CustomSelect from src/components/ui/.",
      nativeCheckbox: "Native <input type='checkbox'> is forbidden; use CustomCheckbox from src/components/ui/.",
      nativeRadio: "Native <input type='radio'> is forbidden; use SegmentedControl or custom accessible control.",
    },
  },
  create(context) {
    return {
      JSXOpeningElement(node) {
        if (node.name?.type !== "JSXIdentifier") return;
        const tag = node.name.name.toLowerCase();
        if (tag === "select") {
          context.report({ node, messageId: "nativeSelect" });
          return;
        }
        if (tag === "input") {
          const typeAttr = node.attributes.find(
            (attr) => attr.type === "JSXAttribute" && attr.name?.type === "JSXIdentifier" && attr.name.name === "type",
          );
          if (!typeAttr || !typeAttr.value) return;
          let typeValue = null;
          if (typeAttr.value.type === "Literal" && typeof typeAttr.value.value === "string") {
            typeValue = typeAttr.value.value;
          } else if (typeAttr.value.type === "JSXExpressionContainer") {
            typeValue = getStaticString(typeAttr.value.expression);
          }
          if (!typeValue) return;
          const lower = typeValue.trim().toLowerCase();
          if (lower === "checkbox") {
            context.report({ node: typeAttr, messageId: "nativeCheckbox" });
          } else if (lower === "radio") {
            context.report({ node: typeAttr, messageId: "nativeRadio" });
          }
        }
      },
    };
  },
};

const noAmbiguousSizeScaleRule = {
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow ambiguous named size scales (xs..7xl) on w-/h-/size-/min-h-/max-h-; use numeric scales (e.g. size-4, h-4 w-4, h-5, h-6) or explicit semantic dimension tokens. max-w-/min-w- remain allowed for container widths.",
    },
    schema: [],
    messages: {
      ambiguousSize:
        "Ambiguous size scale class '{{value}}' is forbidden; use numeric scale (e.g. size-4, h-4 w-4, h-5, h-6) or a semantic dimension token. max-w-/min-w- remain allowed for container widths.",
    },
  },
  create(context) {
    function inspect(node, raw) {
      if (typeof raw !== "string" || !raw.includes("-")) return;
      if (!isInClassContext(node)) return;
      const match = raw.match(TW_AMBIGUOUS_SIZE_SCALE_RE);
      if (match) {
        context.report({ node, messageId: "ambiguousSize", data: { value: match[0].trim() } });
      }
    }
    return {
      Literal(node) {
        if (typeof node.value === "string") inspect(node, node.value);
      },
      TemplateElement(node) {
        inspect(node, node.value.raw ?? "");
      },
    };
  },
};

export const studioDesignPlugin = {
  meta: {
    name: "studio-design",
    version: "1.0.0",
  },
  rules: {
    "no-color-literals": noColorLiteralsRule,
    "no-tailwind-arbitrary-values": noTailwindArbitraryValuesRule,
    "no-inline-visual-style": noInlineVisualStyleRule,
    "no-native-form-controls": noNativeFormControlsRule,
    "no-ambiguous-size-scale": noAmbiguousSizeScaleRule,
  },
};

export default studioDesignPlugin;
