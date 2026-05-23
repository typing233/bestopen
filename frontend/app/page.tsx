"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import { useRouter } from "next/navigation";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { authHeaders } from "@/lib/auth";

interface GitHubRepo {
  full_name: string;
  name: string;
  url: string;
  description: string;
  stars: number;
  language: string;
  topics: string[];
  category?: string;
}

interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  status?: string;       // latest tool-call status ("正在搜索…")
  projects?: GitHubRepo[];
  streaming?: boolean;   // still receiving tokens
}

function stripRepoJsonTail(content: string) {
  return content
    .replace(/\s*```\s*(?:json)?\s*\{\s*"repos"\s*:[\s\S]*?(?:\}\s*```)?\s*$/i, "")
    .replace(/\s*\{\s*"repos"\s*:[\s\S]*$/i, "")
    .trimEnd();
}

const SUGGESTIONS = [
  { label: "论文翻译", example: "有没有能把论文翻译成中文 PDF 的工具？" },
  { label: "AI 写作", example: "推荐一个开源的 AI 辅助写作工具" },
  { label: "图片处理", example: "有好用的开源图片背景去除工具吗？" },
  { label: "代码审查", example: "有 AI 辅助代码审查的开源项目吗？" },
  { label: "数据可视化", example: "推荐一个 Python 数据可视化工具" },
  { label: "文件同步", example: "有什么开源的跨设备文件同步方案？" },
];

function isGithubUrl(s: string) {
  return /^https?:\/\/(www\.)?github\.com\/[^/]+\/[^/]+/.test(s.trim());
}

function StarBadge({ count }: { count: number }) {
  const label = count >= 1000 ? `${(count / 1000).toFixed(1)}k` : count.toLocaleString();
  return <span className="text-xs text-yellow-400 font-medium">★ {label}</span>;
}

/** Markdown rendered inside assistant bubbles */
function MdContent({ content }: { content: string }) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        // Headings
        h1: ({ children }) => <h1 className="text-base font-bold mt-3 mb-1 text-white">{children}</h1>,
        h2: ({ children }) => <h2 className="text-sm font-bold mt-3 mb-1 text-white">{children}</h2>,
        h3: ({ children }) => <h3 className="text-sm font-semibold mt-2 mb-1 text-gray-200">{children}</h3>,
        // Paragraph
        p: ({ children }) => <p className="mb-2 last:mb-0 leading-relaxed">{children}</p>,
        // Lists
        ul: ({ children }) => <ul className="list-disc list-inside space-y-0.5 mb-2 pl-1">{children}</ul>,
        ol: ({ children }) => <ol className="list-decimal list-inside space-y-0.5 mb-2 pl-1">{children}</ol>,
        li: ({ children }) => <li className="text-gray-200">{children}</li>,
        // Inline code
        code: ({ children, className }) => {
          const isBlock = className?.startsWith("language-");
          return isBlock ? (
            <code className="block bg-gray-900 text-green-400 text-xs rounded-lg p-3 my-2 overflow-x-auto font-mono whitespace-pre">{children}</code>
          ) : (
            <code className="bg-gray-700/60 text-blue-300 text-xs px-1 py-0.5 rounded font-mono">{children}</code>
          );
        },
        pre: ({ children }) => <>{children}</>,
        // Bold / italic
        strong: ({ children }) => <strong className="font-semibold text-white">{children}</strong>,
        em: ({ children }) => <em className="italic text-gray-300">{children}</em>,
        // Links
        a: ({ href, children }) => (
          <a href={href} target="_blank" rel="noopener noreferrer"
            className="text-blue-400 hover:text-blue-300 underline underline-offset-2 transition-colors">
            {children}
          </a>
        ),
        // Horizontal rule
        hr: () => <hr className="border-gray-700 my-3" />,
        // Tables (GFM)
        table: ({ children }) => (
          <div className="overflow-x-auto my-2">
            <table className="text-xs border-collapse w-full">{children}</table>
          </div>
        ),
        thead: ({ children }) => <thead className="bg-gray-700/50">{children}</thead>,
        th: ({ children }) => <th className="border border-gray-600 px-2 py-1 text-left font-semibold text-gray-200">{children}</th>,
        td: ({ children }) => <td className="border border-gray-700 px-2 py-1 text-gray-300">{children}</td>,
        // Blockquote
        blockquote: ({ children }) => (
          <blockquote className="border-l-2 border-gray-600 pl-3 my-2 text-gray-400 italic">{children}</blockquote>
        ),
      }}
    >
      {content}
    </ReactMarkdown>
  );
}

export default function Home() {
  const router = useRouter();
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessionId, setSessionId] = useState("");
  const [input, setInput] = useState("");
  const [isSearching, setIsSearching] = useState(false);
  const [building, setBuilding] = useState<string | null>(null);
  const [error, setError] = useState("");

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  const isUrl = isGithubUrl(input);
  const hasChatStarted = messages.length > 0;

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  // Patch a specific message field without full re-render of other messages
  const patchMsg = useCallback((id: string, patch: Partial<Message>) => {
    setMessages((prev) => prev.map((m) => (m.id === id ? { ...m, ...patch } : m)));
  }, []);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const text = input.trim();
    if (!text || isSearching) return;

    if (isUrl) {
      await buildRepo(text);
      return;
    }

    setInput("");
    setError("");

    const userMsgId = `u-${Date.now()}`;
    const asstMsgId = `a-${Date.now()}`;

    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: "user", content: text },
      { id: asstMsgId, role: "assistant", content: "", streaming: true },
    ]);
    setIsSearching(true);

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    try {
      const res = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, session_id: sessionId }),
        signal: ctrl.signal,
      });

      if (!res.ok) {
        const d = res.headers.get("content-type")?.includes("application/json")
          ? await res.json() : null;
        throw new Error(d?.detail || "搜索失败，请稍后再试");
      }

      const reader = res.body!.getReader();
      const decoder = new TextDecoder();
      let buf = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop()!;

        for (const line of lines) {
          if (!line.startsWith("data: ")) continue;
          let evt: { type: string; text?: string; projects?: GitHubRepo[]; session_id?: string };
          try {
            evt = JSON.parse(line.slice(6));
          } catch {
            continue;
          }

          if (evt.type === "token") {
            // Append streamed token to message content
            setMessages((prev) =>
              prev.map((m) =>
                m.id === asstMsgId
                  ? { ...m, content: stripRepoJsonTail(m.content + (evt.text ?? "")) }
                  : m
              )
            );
          } else if (evt.type === "message") {
            patchMsg(asstMsgId, {
              content: stripRepoJsonTail(evt.text ?? ""),
              status: undefined,
            });
          } else if (evt.type === "status") {
            patchMsg(asstMsgId, { status: evt.text });
          } else if (evt.type === "projects") {
            patchMsg(asstMsgId, { projects: evt.projects, status: undefined });
          } else if (evt.type === "done") {
            if (evt.session_id && !sessionId) setSessionId(evt.session_id);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === asstMsgId
                  ? {
                      ...m,
                      content: stripRepoJsonTail(m.content),
                      streaming: false,
                      status: undefined,
                    }
                  : m
              )
            );
          } else if (evt.type === "error") {
            throw new Error(evt.text || "未知错误");
          }
        }
      }
    } catch (err: any) {
      if (err.name === "AbortError") return;
      setError(err.message);
      patchMsg(asstMsgId, { streaming: false, status: undefined, content: "搜索出错，请重试。" });
    } finally {
      setIsSearching(false);
      abortRef.current = null;
      inputRef.current?.focus();
    }
  }

  async function buildRepo(githubUrl: string, category?: string) {
    setBuilding(githubUrl);
    setError("");
    try {
      const res = await fetch("/api/tools/build", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ github_url: githubUrl, category: category || null }),
      });
      if (!res.ok) {
        const d = res.headers.get("content-type")?.includes("application/json") ? await res.json() : null;
        if (res.status === 401) { router.push("/login"); return; }
        throw new Error(d?.detail || "提交失败");
      }
      const data = await res.json();
      router.push(`/build/${data.job_id}?tool_id=${data.tool_id}`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBuilding(null);
    }
  }

  function startNew() {
    abortRef.current?.abort();
    setMessages([]);
    setSessionId("");
    setError("");
    setInput("");
    setIsSearching(false);
    inputRef.current?.focus();
  }

  return (
    <div className="flex flex-col" style={{ height: "calc(100dvh - 61px)" }}>

      {/* ── Messages ── */}
      <div className="flex-1 overflow-y-auto">
        {!hasChatStarted ? (
          <div className="flex flex-col items-center px-4 pt-14 pb-6">
            <h1 className="text-4xl font-bold mb-3 text-center">你想要什么工具？</h1>
            <p className="text-gray-400 mb-10 text-center max-w-lg text-sm leading-relaxed">
              用自然语言描述需求，AI 智能搜索 GitHub 开源项目。<br />
              找到满意的项目后，一键构建即可在线体验。
            </p>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 max-w-2xl w-full">
              {SUGGESTIONS.map((s) => (
                <button key={s.label}
                  onClick={() => { setInput(s.example); inputRef.current?.focus(); }}
                  className="bg-gray-800 hover:bg-gray-700 border border-gray-700 rounded-xl p-4 text-left transition-colors"
                >
                  <div className="text-sm font-medium text-white mb-1">{s.label}</div>
                  <div className="text-xs text-gray-400 line-clamp-2">{s.example}</div>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="max-w-3xl mx-auto px-4 py-6 space-y-6">
            {messages.map((msg) => (
              <div key={msg.id} className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}>
                {msg.role === "user" ? (
                  <div className="bg-blue-600 text-white rounded-2xl rounded-tr-sm px-4 py-3 max-w-[75%] text-sm leading-relaxed">
                    {msg.content}
                  </div>
                ) : (
                  <div className="flex-1 min-w-0">
                    {/* Status indicator (tool calls) */}
                    {msg.streaming && msg.status && (
                      <div className="flex items-center gap-2 text-xs text-gray-500 mb-2">
                        <span className="flex gap-0.5">
                          {[0, 100, 200].map((d) => (
                            <span key={d} className="w-1.5 h-1.5 bg-gray-600 rounded-full animate-pulse"
                              style={{ animationDelay: `${d}ms` }} />
                          ))}
                        </span>
                        {msg.status}
                      </div>
                    )}

                    {/* Initial dots while nothing has streamed yet */}
                    {msg.streaming && !msg.content && !msg.status && (
                      <div className="flex items-center gap-2 py-2 text-gray-500 text-sm">
                        <span className="flex gap-1">
                          {[0, 150, 300].map((d) => (
                            <span key={d} className="w-2 h-2 bg-gray-600 rounded-full animate-bounce"
                              style={{ animationDelay: `${d}ms` }} />
                          ))}
                        </span>
                        AI 正在思考…
                      </div>
                    )}

                    {/* Markdown message body */}
                    {msg.content && (
                      <div className="text-sm text-gray-200 leading-relaxed mb-3">
                        <MdContent content={msg.content} />
                        {msg.streaming && (
                          <span className="inline-block w-0.5 h-4 bg-blue-400 ml-0.5 align-text-bottom animate-pulse" />
                        )}
                      </div>
                    )}

                    {/* Project cards */}
                    {msg.projects && msg.projects.length > 0 && (
                      <div className="space-y-3 mt-2">
                        {msg.projects.map((repo) => (
                          <div key={repo.full_name}
                            className="bg-gray-800/80 border border-gray-700 rounded-xl p-4 flex items-start gap-4 hover:border-gray-600 transition-colors">
                            <div className="flex-1 min-w-0">
                              <div className="flex flex-wrap items-center gap-2 mb-1">
                                <a href={repo.url} target="_blank" rel="noopener noreferrer"
                                  className="font-medium text-white hover:text-blue-400 transition-colors text-sm">
                                  {repo.full_name}
                                </a>
                                <StarBadge count={repo.stars} />
                                {repo.language && repo.language !== "unknown" && (
                                  <span className="text-xs bg-gray-700 text-gray-300 px-2 py-0.5 rounded-full">
                                    {repo.language}
                                  </span>
                                )}
                                {repo.category && (
                                  <span className="text-xs bg-blue-900/50 text-blue-300 px-2 py-0.5 rounded-full border border-blue-700/50">
                                    {repo.category}
                                  </span>
                                )}
                              </div>
                              {repo.description && (
                                <p className="text-xs text-gray-400 line-clamp-2">{repo.description}</p>
                              )}
                              {repo.topics.length > 0 && (
                                <div className="flex flex-wrap gap-1 mt-2">
                                  {repo.topics.map((t) => (
                                    <span key={t} className="text-xs bg-gray-700/50 text-gray-500 px-1.5 py-0.5 rounded">
                                      {t}
                                    </span>
                                  ))}
                                </div>
                              )}
                            </div>
                            <button
                              onClick={() => buildRepo(repo.url, repo.category)}
                              disabled={building === repo.url}
                              className="flex-shrink-0 bg-blue-600 hover:bg-blue-500 disabled:opacity-50 text-white text-xs font-medium px-4 py-2 rounded-lg transition-colors whitespace-nowrap">
                              {building === repo.url ? "提交中…" : "一键构建"}
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
            <div ref={messagesEndRef} />
          </div>
        )}
      </div>

      {/* ── Error ── */}
      {error && (
        <div className="bg-red-900/30 border-t border-red-800 px-4 py-2">
          <p className="text-red-400 text-sm text-center">{error}</p>
        </div>
      )}

      {/* ── Input ── */}
      <div className="border-t border-gray-800 bg-gray-950 px-4 py-3">
        <form onSubmit={handleSubmit} className="max-w-3xl mx-auto flex gap-2">
          <input
            ref={inputRef}
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={isSearching}
            placeholder={
              isUrl ? "检测到 GitHub 链接，点击「构建」直接部署"
                : hasChatStarted ? "继续追问，如「只看 Python 项目」或「有命令行版本吗」…"
                : "描述你需要的工具，或直接粘贴 GitHub URL"
            }
            className={`flex-1 border rounded-xl px-4 py-3 text-sm text-white placeholder-gray-500 focus:outline-none transition-colors disabled:opacity-50 ${
              isUrl ? "bg-blue-900/20 border-blue-600 focus:border-blue-400"
                    : "bg-gray-800 border-gray-700 focus:border-blue-500"
            }`}
          />
          <button type="submit"
            disabled={isSearching || !input.trim()}
            className={`disabled:opacity-50 text-white px-5 py-3 rounded-xl text-sm font-medium transition-colors whitespace-nowrap ${
              isUrl ? "bg-green-600 hover:bg-green-700" : "bg-blue-600 hover:bg-blue-700"
            }`}>
            {isSearching ? "搜索中…" : isUrl ? "构建" : "发送"}
          </button>
        </form>
        <div className="max-w-3xl mx-auto mt-2 flex items-center justify-between px-1">
          {hasChatStarted
            ? <p className="text-xs text-gray-600">可继续追问来缩小范围 · 找到满意项目后点「一键构建」</p>
            : <p className="text-xs text-gray-600">由 Hermes AI 驱动 · 支持中英文提问</p>
          }
          {hasChatStarted && (
            <button onClick={startNew} className="text-xs text-gray-600 hover:text-gray-400 transition-colors">
              新对话
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
