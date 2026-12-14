import Editor, { loader } from "@monaco-editor/react";
// Bundled rather than loaded from a CDN, with only the languages we support.
import * as monaco from "monaco-editor/editor/editor.api.js";
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";
import "monaco-editor/languages/definitions/cpp/register.js";
import "monaco-editor/languages/definitions/java/register.js";
import "monaco-editor/languages/definitions/python/register.js";
import { useTheme } from "./theme";
import type { Language } from "./types";

self.MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });

// Backgrounds match --panel in styles.css.
monaco.editor.defineTheme("room-light", {
  base: "vs", inherit: true,
  rules: [
    { token: "comment", foreground: "6b7590" }, { token: "keyword", foreground: "2447c5" },
    { token: "string", foreground: "1b7a45" }, { token: "number", foreground: "b23a22" },
  ],
  colors: { "editor.background": "#ffffff", "editor.lineHighlightBackground": "#f3f5fb", "editor.lineHighlightBorder": "#00000000", "editorLineNumber.foreground": "#9aa3ba" },
});
monaco.editor.defineTheme("room-dark", {
  base: "vs-dark", inherit: true,
  rules: [
    { token: "comment", foreground: "8590ad" }, { token: "keyword", foreground: "93abff" },
    { token: "string", foreground: "7fd6a0" }, { token: "number", foreground: "ffa48f" },
  ],
  colors: { "editor.background": "#181d2b", "editor.lineHighlightBackground": "#202637", "editor.lineHighlightBorder": "#00000000", "editorLineNumber.foreground": "#59637e" },
});
// Monaco measures characters once, so measure again when the web font arrives.
void document.fonts.load('14px "JetBrains Mono Variable"').then(() => monaco.editor.remeasureFonts());

interface Props { language: Language; value: string; onChange?: (code: string) => void }

export default function CodeEditor({ language, value, onChange }: Props) {
  const theme = useTheme();
  return (
    <Editor
      language={language}
      theme={`room-${theme}`}
      value={value}
      onChange={(code) => onChange?.(code ?? "")}
      options={{
        readOnly: !onChange, minimap: { enabled: false }, fontSize: 14, lineHeight: 22, scrollBeyondLastLine: false,
        fontFamily: '"JetBrains Mono Variable", Consolas, monospace', fontLigatures: false, lineNumbersMinChars: 3,
        automaticLayout: true, tabSize: 4, padding: { top: 12 }, overviewRulerLanes: 0, ariaLabel: "Code editor",
      }}
    />
  );
}
