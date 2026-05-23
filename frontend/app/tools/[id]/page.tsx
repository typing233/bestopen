"use client";

import { use, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { authHeaders } from "@/lib/auth";

interface RequiredConfig {
  env_key: string;
  display_name: string;
  description?: string;
  get_url?: string;
  placeholder?: string;
  required?: boolean;
  free_tier?: boolean;
}

interface Tool {
  id: string;
  name: string;
  github_url: string;
  description: string | null;
  project_type: string | null;
  deploy_strategy: string | null;
  required_configs: RequiredConfig[] | null;
  suggested_commands: Record<string, string> | null;
  quickstart_md: string | null;
  status: string;
  usage_count: number;
  star_count: number | null;
}

const TYPE_LABELS: Record<string, string> = {
  web_ui: "Web UI",
  cli: "CLI 终端",
  python_lib: "Gradio Demo",
  desktop: "桌面应用",
};

export default function ToolDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: toolId } = use(params);
  const router = useRouter();
  const [tool, setTool] = useState<Tool | null>(null);
  const [configs, setConfigs] = useState<Record<string, string>>({});
  const [showPassword, setShowPassword] = useState<Record<string, boolean>>({});
  const [launching, setLaunching] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    fetch(`/api/tools/${toolId}`)
      .then(async (r) => {
        if (!r.ok) return;
        return r.json();
      })
      .then((data) => { if (data) setTool(data); })
      .catch(console.error);
  }, [toolId]);

  async function handleLaunch(e: React.FormEvent) {
    e.preventDefault();
    setLaunching(true);
    setError("");
    try {
      const res = await fetch("/api/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ tool_id: toolId, configs }),
      });
      if (!res.ok) {
        const isJson = res.headers.get("content-type")?.includes("application/json");
        const data = isJson ? await res.json() : null;
        if (res.status === 401) { router.push("/login"); return; }
        throw new Error(data?.detail || "启动失败");
      }
      const data = await res.json();
      router.push(`/session/${data.session_id}`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLaunching(false);
    }
  }

  if (!tool) {
    return <div className="flex items-center justify-center min-h-[50vh] text-gray-400">加载中...</div>;
  }

  const requiredConfigs = tool.required_configs || [];

  return (
    <div className="max-w-3xl mx-auto px-4 py-10">
      <div className="flex items-start justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold">{tool.name}</h1>
          <div className="flex items-center gap-3 mt-2">
            {tool.project_type && (
              <span className="bg-blue-900 text-blue-300 text-xs px-2 py-1 rounded">
                {TYPE_LABELS[tool.project_type] || tool.project_type}
              </span>
            )}
            {tool.star_count != null && (
              <span className="text-gray-400 text-sm">★ {tool.star_count.toLocaleString()}</span>
            )}
            <a
              href={tool.github_url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-blue-400 hover:text-blue-300 text-sm"
            >
              GitHub ↗
            </a>
          </div>
        </div>
        <span className={`text-xs px-2 py-1 rounded ${
          tool.status === "ready" ? "bg-green-900 text-green-300" : "bg-yellow-900 text-yellow-300"
        }`}>
          {tool.status === "ready" ? "可用" : tool.status}
        </span>
      </div>

      {tool.description && (
        <p className="text-gray-300 mb-6 leading-relaxed">{tool.description}</p>
      )}

      {tool.quickstart_md && (
        <div className="bg-gray-800 border border-gray-700 rounded-lg p-5 mb-6">
          <h3 className="text-sm font-semibold text-gray-200 mb-3">项目简介 & 使用指南</h3>
          <div className="prose prose-invert prose-sm max-w-none text-gray-300
            prose-headings:text-gray-100 prose-headings:font-semibold
            prose-h2:text-sm prose-h2:mt-4 prose-h2:mb-1
            prose-h3:text-xs prose-h3:mt-3 prose-h3:mb-1
            prose-p:my-1 prose-p:leading-relaxed
            prose-ul:my-1 prose-li:my-0.5
            prose-code:text-blue-300 prose-code:bg-gray-900 prose-code:px-1 prose-code:rounded
            prose-pre:bg-gray-900 prose-pre:text-xs">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{tool.quickstart_md}</ReactMarkdown>
          </div>
        </div>
      )}

      <form onSubmit={handleLaunch}>
        {requiredConfigs.length > 0 && (
          <div className="mb-6">
            <h3 className="font-semibold mb-3">启动前配置</h3>
            <p className="text-xs text-gray-400 mb-4">
              这些 Key 只在你的会话中使用，会话结束即销毁，平台不存储。
            </p>
            <div className="space-y-4">
              {requiredConfigs.map((cfg) => (
                <div key={cfg.env_key}>
                  <div className="flex items-center gap-2 mb-1">
                    <label className="text-sm font-medium text-gray-200">
                      {cfg.display_name}
                    </label>
                    {cfg.required ? (
                      <span className="text-xs text-red-400">必填</span>
                    ) : (
                      <span className="text-xs text-gray-500">选填</span>
                    )}
                    {cfg.free_tier && (
                      <span className="text-xs text-green-400">🎁 有免费额度</span>
                    )}
                  </div>
                  <div className="flex gap-2">
                    <input
                      type={showPassword[cfg.env_key] ? "text" : "password"}
                      placeholder={cfg.placeholder || `输入 ${cfg.display_name}`}
                      value={configs[cfg.env_key] || ""}
                      onChange={(e) => setConfigs((prev) => ({ ...prev, [cfg.env_key]: e.target.value }))}
                      className="flex-1 bg-gray-800 border border-gray-700 rounded px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((prev) => ({ ...prev, [cfg.env_key]: !prev[cfg.env_key] }))}
                      className="text-gray-400 hover:text-white px-2"
                    >
                      {showPassword[cfg.env_key] ? "隐藏" : "显示"}
                    </button>
                  </div>
                  {cfg.description && (
                    <p className="text-xs text-gray-500 mt-1">{cfg.description}</p>
                  )}
                  {cfg.get_url && (
                    <a
                      href={cfg.get_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-xs text-blue-400 hover:text-blue-300"
                    >
                      如何获取？↗
                    </a>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {error && (
          <p className="mb-4 text-sm text-red-400">{error}</p>
        )}

        <button
          type="submit"
          disabled={launching || tool.status !== "ready"}
          className="w-full bg-blue-600 hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed text-white py-3 rounded-lg font-medium transition-colors"
        >
          {launching ? "启动中..." : tool.status !== "ready" ? `工具状态: ${tool.status}` : "启动体验 →"}
        </button>
      </form>
    </div>
  );
}
