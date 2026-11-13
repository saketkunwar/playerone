/** Sanitized Markdown for agent and tool text (Req 14.7): markdown-it with `html: false`. */
import MarkdownIt from "markdown-it";

const md = new MarkdownIt({ html: false, linkify: false, typographer: false });
// No remote content: images, links and autolinks stay literal text, so nothing loads or navigates.
md.disable(["image", "link", "autolink", "reference"]);

/** Returns an HTML string in which every source `<` is escaped; only markdown-it's own tags appear. */
export function renderMarkdownHtml(source: string): string {
  return md.render(source);
}
