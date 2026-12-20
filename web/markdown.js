// Markdown for chat replies: markdown-it, with raw HTML off and no images, so a reply can't run code or
// load anything from another site. markdown-it itself refuses javascript: and similar links.
import MarkdownIt from "markdown-it";

const md = new MarkdownIt({ html: false, linkify: true, breaks: true }).disable("image");
md.linkify.set({ fuzzyLink: false }); // only full addresses and emails, not any word with a dot
md.renderer.rules.link_open = (tokens, i, options, env, self) => {
  tokens[i].attrSet("target", "_blank"); tokens[i].attrSet("rel", "noopener noreferrer");
  return self.renderToken(tokens, i, options);
};
export const markdown = (text) => md.render(text);
