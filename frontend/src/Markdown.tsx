import ReactMarkdown from "react-markdown";

/**
 * Question text is Markdown written by the model. react-markdown never renders
 * raw HTML. Images are dropped so a question cannot load anything from outside.
 * Headings start below the panel's own title.
 */
export function Markdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown disallowedElements={["img"]} components={{ h1: "h2", h2: "h2", h3: "h2", h4: "h3" }}>{text}</ReactMarkdown>
    </div>
  );
}
