// Draws the A2UI messages of the canvas scene with Google's own renderer and chart catalog.
// This file only connects them to the page: see README.md, "The panel follows the conversation".
import "@a2ui/lit";
import { renderMarkdown } from "@a2ui/markdown-it";
import { MessageProcessor } from "@a2ui/web_core";
import { basicCatalog, setMarkdownRenderer } from "@a2ui/web_core/catalogs/basic/v1";
import DOMPurify from "dompurify";
import embed from "vega-embed";
import { expressionInterpreter } from "vega-interpreter";
import { A2uiVegaChartElement } from "./vendor/vegachart/components/vegaChart.ts";
import { vegachartV1Catalog } from "./vendor/vegachart/v1/index.ts";

// Meeting titles can be written by strangers, so no links or images from them.
setMarkdownRenderer(async (text, options) =>
  DOMPurify.sanitize(await renderMarkdown(text, options), { FORBID_TAGS: ["a", "img"] }));

const refuse = async () => { throw new Error("Charts can't load anything."); };
A2uiVegaChartElement.defaultEmbedFn = (el, spec, options) => {
  const style = getComputedStyle(el), green = style.getPropertyValue("--green").trim();
  spec.config = { ...spec.config, font: style.fontFamily, mark: { color: green, tooltip: true },
    legend: { ...spec.config?.legend, orient: spec.config?.legend?.orient ?? "bottom", columns: 3 }, // the panel is narrow
    range: { category: [green, "#2f6fde", "#e8a317", "#c2528b", "#7a5bd0", "#16a0a8", "#d9622b", "#8a8d91"] } };
  return embed(el, spec, { ...options, ast: true, expr: expressionInterpreter, // no eval
    loader: { load: refuse, sanitize: refuse, http: refuse, file: refuse } });
};

/** Returns an element showing the surface. onSay gets a button's message. */
export function renderSurface(messages, onSay) {
  const processor = new MessageProcessor([basicCatalog, vegachartV1Catalog]);
  processor.model.onAction.subscribe((a) => { if (a.userMessage) onSay(a.userMessage); });
  const view = document.createElement("a2ui-surface");
  processor.onSurfaceCreated((s) => { view.surface = s; });
  processor.processMessages(messages);
  return view;
}
